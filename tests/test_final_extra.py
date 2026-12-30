"""Final coverage batch: bench, evals adapter, substrate, web, tui, cli chat."""

from __future__ import annotations

import json
import threading
from pathlib import Path
from types import SimpleNamespace

import pytest
from langchain_core.messages import AIMessage

from agent3.bench import bench, evals
from agent3.channels import tui as tui_mod
from agent3.channels import web as web_mod
from agent3.core import substrate as sub_mod

# ---- bench --------------------------------------------------------------------


def test_ledger_adapter_validate_execute_and_score(tmp_path: Path) -> None:
    ad = bench.Agent3LedgerAdapter(tmp_path)
    with pytest.raises(ValueError, match="requires scripts/summarize.py"):
        ad.validate_tree({})
    ad.validate_tree({"scripts/summarize.py": "x"})

    called: list = []

    def fake_run(ws, prompt, timeout=120, **kw):  # noqa: ANN001, ARG001, ARG003
        called.append((Path(ws), prompt))
        return [AIMessage(content="Total: 0.00")]

    ad.substrate.run_agent = fake_run  # type: ignore[method-assign]
    ad.substrate.last_usage = {"prompt_tokens": 5, "completion_tokens": 6, "total_tokens": 11}
    run_id = "ledger/s1/run1"
    run_dir = ad.root / "executions" / run_id
    (run_dir / "workspace" / "stale").mkdir(parents=True)  # triggers existing-ws cleanup

    out = ad.execute("ledger-1", None, run_id)
    assert out == run_dir and called and not (run_dir / "workspace" / "stale").exists()
    assert ad.total_usage["total_tokens"] == 11
    assert ad.delivered(out) is True and ad.deliverable_text(out) == "Total: 0.00"
    assert (
        ad.trajectory(out, obs_trunc=5) == (out / "trajectory.md").read_text(encoding="utf-8")[:5]
    )

    # score with unparseable Total → 0 passed; missing answer → None
    (run_dir / "answer.txt").write_text("Total: abc\n", encoding="utf-8")
    sc = ad.score(out, "ledger-1")
    assert sc == {"n_passed": 0, "n_criteria": 1, "all_pass": False}
    (run_dir / "answer.txt").unlink()
    assert ad.score(out, "ledger-1") is None


# ---- evals --------------------------------------------------------------------


def test_eval_adapter_score_errors_and_deliverable_oserror(tmp_path: Path, monkeypatch) -> None:
    tasks = tmp_path / "tasks"
    t = tasks / "t1"
    t.mkdir(parents=True)
    (t / "task.json").write_text(json.dumps({"prompt": "p"}), encoding="utf-8")
    (t / "check.py").write_text("print('{\"n_passed\": 1}')\n", encoding="utf-8")
    ad = evals.Agent3EvalAdapter(tmp_path / "root", tasks)

    run_dir = tmp_path / "run"
    (run_dir / "workspace").mkdir(parents=True)
    (run_dir / "workspace" / "answer.txt").write_text("a", encoding="utf-8")
    sc = ad.score(run_dir, "t1")
    assert sc == {"n_passed": 1, "n_criteria": 1, "all_pass": True}

    (run_dir / "workspace" / "boom.txt").write_text("x", encoding="utf-8")
    real_read = Path.read_text

    def flaky_read(self, *a, **k):  # noqa: ANN001, ANN003, ANN002, ANN202
        if self.name == "boom.txt":
            raise OSError("unreadable")
        return real_read(self, *a, **k)

    monkeypatch.setattr(Path, "read_text", flaky_read)
    files = ad.deliverable_files(run_dir)
    assert "answer.txt" in files and "boom.txt" not in files
    monkeypatch.setattr(Path, "read_text", real_read)

    # check.py that prints only garbage JSON lines → None
    (t / "check.py").write_text(
        "print('{bad json')\nprint('{}')\nprint('nojson')\n", encoding="utf-8"
    )
    assert ad.score(run_dir, "t1") == {"n_passed": 0, "n_criteria": 1, "all_pass": False}
    (t / "check.py").write_text("print('{bad json')\n", encoding="utf-8")
    assert ad.score(run_dir, "t1") is None
    # subprocess failure → None
    monkeypatch.setattr(
        evals.subprocess, "run", lambda *a, **k: (_ for _ in ()).throw(OSError("no sh"))
    )
    assert ad.score(run_dir, "t1") is None


# ---- substrate ----------------------------------------------------------------


def test_substrate_misc_branches(tmp_path: Path, monkeypatch) -> None:
    # shell_env adds vendored harness2 to PYTHONPATH when present
    # repo root is parents[3] of src/agent3/core/substrate.py (was stale parents[2] after subpackaging)
    fake_file = tmp_path / "repo" / "src" / "agent3" / "core" / "substrate.py"
    fake_file.parent.mkdir(parents=True)
    repo = fake_file.parents[3]
    (repo / "third_party" / "harness2").mkdir(parents=True)
    monkeypatch.setattr(sub_mod, "__file__", str(fake_file))
    env = sub_mod.shell_env()
    assert env["PYTHONPATH"] == str(repo / "third_party" / "harness2")

    # build_agent_with_prompt passes optional kwargs and default backend is constructed
    captured: dict = {}

    import deepagents
    from deepagents.backends.local_shell import LocalShellBackend  # real class

    monkeypatch.setattr(
        deepagents, "create_deep_agent", lambda **kw: captured.update(kw) or "AGENT"
    )

    out = sub_mod.build_agent_with_prompt(
        tmp_path,
        "sys",
        skills=["s"],
        tools=["t"],
        middleware=["m"],
    )
    assert out == "AGENT" and isinstance(captured["backend"], LocalShellBackend)
    assert (
        captured["skills"] == ["s"]
        and captured["tools"] == ["t"]
        and captured["middleware"] == ["m"]
    )

    # prompt includes the sessions / image / a2a notes when those tools are present
    from langchain_core.tools import tool

    @tool
    def session_search(query: str) -> str:
        """x"""
        return query

    @tool
    def generate_image(prompt: str) -> str:
        """x"""
        return prompt

    @tool
    def a2a_call(agent: str, message: str) -> str:
        """x"""
        return message

    prompt = sub_mod.build_system_prompt(tmp_path, tools=[session_search, generate_image, a2a_call])
    assert "session_search" in prompt or sub_mod.SESSIONS_NOTE.strip()[:10] in prompt
    assert sub_mod.A2A_CLIENT_NOTE in prompt or "a2a" in prompt.lower()

    # materialise copies into a distinct staging dir, skips __pycache__, and returns fingerprint
    tree = tmp_path / "tree"
    (tree / "__pycache__").mkdir(parents=True)
    (tree / "__pycache__" / "x.pyc").write_text("x", encoding="utf-8")
    (tree / "systemprompt.md").write_text("p", encoding="utf-8")
    sub = sub_mod.DeepAgentsSubstrate(model=object(), security="off")
    staging = tmp_path / "staging"
    inst = sub.materialise(tree, ctx={"staging_dir": str(staging), "extra": "1"})
    assert inst.staging_dir == staging and (staging / "systemprompt.md").is_file()
    assert not (staging / "__pycache__").exists() and inst.extras["extra"] == "1"
    inst_same = sub.materialise(tree)
    assert inst_same.staging_dir == tree
    sub.preflight()  # deepagents import check


# ---- web ----------------------------------------------------------------------


def test_web_edges(tmp_path: Path, monkeypatch) -> None:
    ap = web_mod.WebApprover(timeout=0.05)
    assert ap.snapshot() is None and ap.resolve(True) is False  # nothing pending

    proc = web_mod.make_web_processor(approver=ap, output_dir=tmp_path)
    app = web_mod.WebApp(proc, approver=ap, model="m", security="standard")
    from agent3.infra import ledger

    ledger.record(
        tmp_path,
        {
            "session": "web:x",
            "turn": 1,
            "prompt_tokens": 1,
            "completion_tokens": 2,
            "cost_cny": 0.1,
            "tool_calls": 0,
            "model": "m",
            "errors": 0,
            "error": 0,
        },
    )
    info = app.info()
    assert info["sessions"] and info["sessions"][0]["session"] == "web:x"

    import httpx

    httpd = web_mod.ThreadingHTTPServer(("127.0.0.1", 0), web_mod.make_handler(app, "tok"))
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{httpd.server_address[1]}"
    try:
        assert httpx.get(base + "/api/info", timeout=5).status_code == 401
        h = {"X-Agent3-Token": "tok"}
        assert httpx.get(base + "/api/sessions", headers=h, timeout=5).json()["sessions"]
        assert httpx.get(base + "/nope", headers=h, timeout=5).status_code == 404
        assert httpx.post(base + "/nope", headers=h, json={}, timeout=5).status_code == 404
        assert httpx.post(base + "/api/nope", timeout=5).status_code == 401
        r = httpx.post(base + "/api/approve", headers=h, content=b"not-json", timeout=5)
        assert r.status_code == 200 and r.json() == {"ok": False}
    finally:
        httpd.shutdown()
        httpd.server_close()


def test_serve_web_ready_callback_and_env_token(monkeypatch, capsys, tmp_path: Path) -> None:
    monkeypatch.setenv("AGENT3_WEB_TOKEN", "envtok")
    captured: dict = {}

    def ready(httpd):  # noqa: ANN001
        captured["port"] = httpd.server_address[1]
        threading.Timer(0.15, httpd.shutdown).start()

    web_mod.serve_web(output_dir=tmp_path, model="m", port=0, ready_callback=ready)
    assert captured["port"] > 0
    assert "token required" in capsys.readouterr().out


# ---- tui ----------------------------------------------------------------------


def test_tui_approver_and_unmounted_edges(tmp_path: Path) -> None:
    # call_from_thread failure is swallowed; timeout returns False
    ap = tui_mod.TuiApprover(timeout=0.05)

    class BadApp:
        def call_from_thread(self, fn, arg):  # noqa: ANN001, ANN002
            raise RuntimeError("not running")

    ap._app = BadApp()  # noqa: SLF001
    assert ap.ask("execute", {"command": "ls"}, "r") is False

    # unmounted app: _write/_update_status swallow query errors, submit handles no-ops/commands
    proc = SimpleNamespace(model="m", output_dir=tmp_path, engine=None)
    app = tui_mod.Agent3TUI(
        proc,
        session_key="tui:k",
        model="m",
        security="standard",
        approver=tui_mod.TuiApprover(timeout=0.05),
    )
    app._write("system", "hello")  # noqa: SLF001
    app._update_status("x")  # noqa: SLF001
    app.submit("")
    app.submit("/new")  # clears log even unmounted
    assert any("屏幕已清空" in line for line in app.log_lines)
    app.action_clear_log()
    app.action_show_help()
    app.busy = True
    app.submit("hello")  # busy → notice, no crash
    assert any("上一轮还在运行" in line for line in app.log_lines)


def test_run_tui_guard_and_wiring(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr(tui_mod, "App", object)
    with pytest.raises(RuntimeError, match="textual is not installed"):
        tui_mod.run_tui(output_dir=tmp_path)

    seen: dict = {}

    class FakeApp:
        def __init__(self, proc, **kw):  # noqa: ANN001, ANN003
            seen["app_kw"] = kw

        def run(self):  # noqa: ANN201
            seen["ran"] = True

    monkeypatch.setattr(tui_mod, "App", object)  # keep sentinel check but patch Agent3TUI instead
    monkeypatch.setattr(tui_mod, "Agent3TUI", FakeApp)

    # App is object → raises before building; temporarily restore a fake non-object App
    class FakeTextualApp:
        pass

    monkeypatch.setattr(tui_mod, "App", FakeTextualApp)
    real_make = tui_mod.make_tui_processor
    monkeypatch.setattr(
        tui_mod,
        "make_tui_processor",
        lambda **kw: SimpleNamespace(model=kw.get("model") or "m", output_dir=kw.get("output_dir")),
    )
    tui_mod.run_tui(session_key="tui:s", model="m", output_dir=tmp_path)
    assert seen["ran"] is True and seen["app_kw"]["session_key"] == "tui:s"
    assert tui_mod.make_tui_processor is not real_make


# ---- cli chat -----------------------------------------------------------------


def test_cli_chat_branches(tmp_path: Path, monkeypatch, capsys) -> None:
    from agent3 import cli
    from agent3.core import llm as llm_mod
    from agent3.tools import memory as mem_mod

    harness = tmp_path / "harness"
    harness.mkdir()
    (harness / "systemprompt.md").write_text("H", encoding="utf-8")
    (harness / "skill.md").write_text("S", encoding="utf-8")

    class FakePolicy:
        events = [
            {
                "decision": "ask",
                "tool": "execute",
                "args": {"command": "ls"},
                "reason": "test reason",
            }
        ]

    class FakeAgent:
        def invoke(self, payload, cfg=None):  # noqa: ANN001, ANN003, ARG002
            return {
                "messages": payload["messages"]
                + [
                    AIMessage(
                        content="answer",
                        usage_metadata={"input_tokens": 1, "output_tokens": 2, "total_tokens": 3},
                    )
                ]
            }

    class FakeSub:
        last_usage = {"total_tokens": 3, "prompt_tokens": 1, "completion_tokens": 2}
        last_policy = FakePolicy()

        def __init__(self, **kw):  # noqa: ANN003
            self.kw = kw

        def build(self, ws, memory_context=None):  # noqa: ANN001, ANN202
            self.built_with = memory_context
            return FakeAgent()

    monkeypatch.setattr(llm_mod, "make_chat_model", lambda model, temperature=0.2: "model-obj")
    monkeypatch.setattr(sub_mod, "DeepAgentsSubstrate", FakeSub)

    def recall(query, bank_id=None, max_tokens=None):  # noqa: ANN001, ANN202
        if max_tokens is not None:
            raise RuntimeError("recall down")
        return "MEMORY-RESULT"

    monkeypatch.setattr(mem_mod, "recall_text", recall)

    inputs = iter(["", "/security", "/memory hello", "hi", "/cost", "/exit"])
    monkeypatch.setattr("builtins.input", lambda prompt="": next(inputs))
    rc = cli.main(
        [
            "chat",
            "--output",
            str(tmp_path / "out"),
            "--harness",
            str(harness),
            "--memory-bank",
            "bank",
            "--model",
            "m",
            "--security",
            "system",
            "--session",
            "s1",
        ]
    )
    out = capsys.readouterr().out
    assert rc == 0
    assert "ask" in out and "test reason" in out  # /security events listing
    assert "MEMORY-RESULT" in out  # /memory command
    assert "tokens=3" in out
    ws = tmp_path / "out" / "s1" / "workspace"
    assert (ws / "skill.md").read_text(encoding="utf-8") == "S"
