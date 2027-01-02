"""TurnEngine extra branches: workspaces, factories, failure persistence, hooks, history restore."""

from __future__ import annotations

import json
import time
from pathlib import Path

from langchain_core.messages import AIMessage, HumanMessage

from agent3.core import turn_engine as te
from agent3.infra import store


def test_workspace_variants(tmp_path: Path) -> None:
    fixed = tmp_path / "fixed"
    e = te.TurnEngine(model="m", output_dir=tmp_path / "out", workspace=fixed)
    ws = e.workspace_for("k")
    assert ws == fixed and (ws / "systemprompt.md").is_file()

    harness = tmp_path / "harness"
    harness.mkdir()
    (harness / "systemprompt.md").write_text("HARNESS PROMPT", encoding="utf-8")
    (harness / "skills").mkdir()
    (harness / "skills" / "s.md").write_text("skill", encoding="utf-8")
    e2 = te.TurnEngine(model="m", output_dir=tmp_path / "out2", harness=harness)
    ws2 = e2.workspace_for("k")
    assert (ws2 / "systemprompt.md").read_text(encoding="utf-8") == "HARNESS PROMPT"
    assert (ws2 / "skills" / "s.md").is_file()

    self_dir = tmp_path / "self"
    self_dir.mkdir()
    (self_dir / "systemprompt.md").write_text("SELF PROMPT", encoding="utf-8")
    (self_dir / "extra").mkdir()
    (self_dir / "extra" / "a.md").write_text("A", encoding="utf-8")
    e3 = te.TurnEngine(model="m", output_dir=tmp_path / "out3", self_dir=self_dir)
    ws3 = e3.workspace_for("k")
    assert (ws3 / "systemprompt.md").read_text(encoding="utf-8") == "SELF PROMPT"
    # second call on existing workspace backfills only missing files, keeps edits
    (ws3 / "systemprompt.md").write_text("EDITED", encoding="utf-8")
    (ws3 / "extra").mkdir(exist_ok=True)
    (ws3 / "extra" / "a.md").write_text("KEEP", encoding="utf-8")
    (self_dir / "extra" / "b.md").write_text("B", encoding="utf-8")
    e3.workspace_for("k")
    assert (ws3 / "systemprompt.md").read_text(encoding="utf-8") == "EDITED"
    assert (ws3 / "extra" / "a.md").read_text(encoding="utf-8") == "KEEP"
    assert (ws3 / "extra" / "b.md").read_text(encoding="utf-8") == "B"


def test_substrate_and_fallback_builders(tmp_path: Path, monkeypatch) -> None:
    made: list = []

    class FakeSub:
        def __init__(self, **kw):
            made.append(kw)

        def build(self, ws, memory_context=None, extra_tools=None):
            return ("agent", memory_context, extra_tools)

    monkeypatch.setattr(te, "DeepAgentsSubstrate", FakeSub)
    monkeypatch.setattr(te, "make_chat_model", lambda m, **kw: f"model:{m}")

    e = te.TurnEngine(
        model="primary",
        fallback_model="backup",
        output_dir=tmp_path,
        security="standard",
        memory_bank="bank",
        memory_autosave=True,
        allow_paths=[tmp_path],
    )
    sub = e.substrate_for("k")
    assert e.substrate_for("k") is sub and len(made) == 1
    assert made[0]["model"] == "model:primary" and made[0]["memory_autosave"] is True
    assert made[0]["allow_paths"] == [tmp_path]

    fb = e._fallback_agent_for("k", tmp_path, "hi")
    assert fb[0] == "agent" and made[1]["model"] == "model:backup"

    # explicit factories win
    e2 = te.TurnEngine(
        model="m",
        output_dir=tmp_path,
        substrate_factory=lambda k: "SUB",
        fallback_substrate_factory=lambda k: FakeSub(model="fb"),
        extra_tools_factory=lambda k: None,
    )
    assert e2.substrate_for("k") == "SUB"
    assert e2._extra_tools("k") is None
    assert e2._fallback_agent_for("k", tmp_path, "hi")[0] == "agent"


def test_record_failure_persistence_edge(tmp_path: Path, monkeypatch) -> None:
    e = te.TurnEngine(model="m", output_dir=tmp_path)

    def boom(*a, **k):
        raise OSError("disk full")

    monkeypatch.setattr(store, "append_messages", boom)
    out = e._record_failure(
        "k",
        tmp_path,
        "hello",
        [
            HumanMessage(content="old"),
            AIMessage(content="old-a"),
            {"role": "user", "content": "hello"},
        ],
        RuntimeError("kaboom"),
        0.0,
    )
    assert "RuntimeError: kaboom" in out
    assert [m.type for m in e.histories["k"][:-1]] == ["human", "ai", "human"]
    manifest = tmp_path / "sessions" / __import__("hashlib").sha1(b"k").hexdigest()[:12]
    assert (manifest / "transcript.jsonl").is_file()


def test_run_turn_memory_restore_and_hook_block(tmp_path: Path, monkeypatch) -> None:
    # memory recall on first build + recall failure tolerated
    events: dict = {}

    class FakeAgent:
        def __init__(self) -> None:
            self.payloads: list = []

        def invoke(self, payload, cfg=None):
            self.payloads.append(payload)
            return {"messages": payload["messages"] + [AIMessage(content="answer")]}

    class FakeSub:
        def __init__(self, **kw):
            events["sub_kw"] = kw

        def build(self, ws, memory_context=None, extra_tools=None):
            events["memory_context"] = memory_context
            return FakeAgent()

    monkeypatch.setattr(te, "DeepAgentsSubstrate", FakeSub)
    monkeypatch.setattr(te, "make_chat_model", lambda m, **kw: "model")
    import agent3.tools.memory as mem

    monkeypatch.setattr(mem, "recall_text", lambda q, bank_id=None, max_tokens=768: "PAST MEMORY")
    e = te.TurnEngine(model="m", output_dir=tmp_path / "o1", memory_bank="bank")
    assert e.run_turn("k", "hello") == "answer"
    assert events["memory_context"] == "PAST MEMORY"

    monkeypatch.setattr(
        mem, "recall_text", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("x"))
    )
    e2 = te.TurnEngine(model="m", output_dir=tmp_path / "o2", memory_bank="bank")
    assert e2.run_turn("k", "hello") == "answer" and events["memory_context"] is None

    # restored history from disk (new engine, same output dir)
    e3 = te.TurnEngine(model="m", output_dir=tmp_path / "o1")
    sdir = e3.session_dir("k")
    store.append_messages(sdir, [HumanMessage(content="q1"), AIMessage(content="a1")])
    ran: dict = {}

    class SpySub(FakeSub):
        def build(self, ws, memory_context=None, extra_tools=None):
            agent = FakeAgent()
            ran["agent"] = agent
            return agent

    monkeypatch.setattr(te, "DeepAgentsSubstrate", SpySub)
    out = e3.run_turn("k", "q2")
    assert out == "answer" and e3._turns["k"] == 2
    assert [
        m["content"] if isinstance(m, dict) else m.content
        for m in ran["agent"].payloads[0]["messages"]
    ][:2] == ["q1", "a1"]

    # UserPromptSubmit hook block
    ws = e3.session_dir("k2") / "workspace"
    ws.mkdir(parents=True)
    (ws / "systemprompt.md").write_text("p", encoding="utf-8")
    (ws / "hooks.json").write_text(
        json.dumps(
            {
                "hooks": {
                    "UserPromptSubmit": [
                        {
                            "hooks": [
                                {"type": "command", "command": "echo blocked-by-hook >&2; exit 2"}
                            ]
                        }
                    ]
                }
            }
        ),
        encoding="utf-8",
    )
    assert e3.run_turn("k2", "hi") == "Blocked by hook (UserPromptSubmit): blocked-by-hook"


def test_autosave_retains_turn_summary(tmp_path: Path, monkeypatch) -> None:
    import threading

    class FakeAgent:
        def invoke(self, payload, cfg=None):
            return {"messages": payload["messages"] + [AIMessage(content="answer")]}

    class FakeSub:
        def __init__(self, **kw):
            pass

        def build(self, ws, memory_context=None, extra_tools=None):
            return FakeAgent()

    monkeypatch.setattr(te, "DeepAgentsSubstrate", FakeSub)
    monkeypatch.setattr(te, "make_chat_model", lambda m, **kw: "model")
    import agent3.tools.memory as mem

    monkeypatch.setattr(mem, "recall_text", lambda *a, **k: "MEM")
    saved: list = []
    done = threading.Event()

    def fake_retain(content, bank_id=None, context=None, url=None):
        saved.append((content, bank_id, context))
        done.set()
        return "retained: ok=True"

    monkeypatch.setattr(mem, "retain_text", fake_retain)
    e = te.TurnEngine(
        model="m", output_dir=tmp_path / "o", memory_bank="bank", memory_autosave=True
    )
    assert e.run_turn("k", "hello") == "answer"
    assert done.wait(2)
    content, bank, ctx = saved[0]
    assert "Task: hello" in content and "Answer: answer" in content
    assert bank == "bank" and ctx and "session=" in ctx
    # the background thread still reports to the session's obs log
    from agent3.infra import obs

    events: list = []
    for _ in range(40):
        events = obs.read_events(e.session_dir("k"))
        if any(ev.get("kind") == "memory_autosave" for ev in events):
            break
        time.sleep(0.05)
    assert any(ev.get("kind") == "memory_autosave" and ev.get("ok") is True for ev in events), (
        events
    )

    # disabled autosave must not retain
    saved.clear()
    done.clear()
    e2 = te.TurnEngine(
        model="m", output_dir=tmp_path / "o2", memory_bank="bank", memory_autosave=False
    )
    assert e2.run_turn("k", "hello2") == "answer"
    assert not done.wait(0.2) and saved == []


def test_hindsight_mirror_is_backgrounded(tmp_path: Path, monkeypatch) -> None:
    """A slow/cold Hindsight must not sit on the reply path; the outcome is an obs event."""
    import threading

    from agent3.infra import hindsight_sessions as hs
    from agent3.infra import obs

    monkeypatch.setenv("AGENT3_HINDSIGHT_SESSIONS", "1")
    gate = threading.Event()
    calls: list[int] = []

    def slow_append(session_dir, turn, *a, **k):
        calls.append(turn)
        gate.wait(5)
        return True

    monkeypatch.setattr(hs, "append_turn", slow_append)
    e = te.TurnEngine(model="m", output_dir=tmp_path / "o", memory_bank="bank")
    sd = e.session_dir("k")
    sd.mkdir(parents=True, exist_ok=True)
    token = obs.set_session_dir(sd)
    try:
        started = time.monotonic()
        e._mirror_hindsight_turn(sd, 1, "u", "a")
        assert time.monotonic() - started < 0.5  # queued, not waited on
    finally:
        obs.reset(token)
    gate.set()
    assert hs.flush(timeout=5) is True
    assert calls == [1]
    events = obs.read_events(sd)
    assert any(ev.get("kind") == "session_mirror" and ev.get("ok") is True for ev in events), events

    # switched off: nothing reaches the mirror worker
    monkeypatch.setenv("AGENT3_HINDSIGHT_SESSIONS", "0")
    e._mirror_hindsight_turn(sd, 2, "u2", "a2")
    assert hs.flush(timeout=5) is True
    assert calls == [1]


def test_workspace_follows_upstream_unless_edited(tmp_path: Path) -> None:
    self_dir = tmp_path / "self"
    (self_dir / "skills" / "demo").mkdir(parents=True)
    (self_dir / "systemprompt.md").write_text("PROMPT v1", encoding="utf-8")
    (self_dir / "skills" / "demo" / "SKILL.md").write_text("skill v1", encoding="utf-8")
    eng = te.TurnEngine(model="m", output_dir=tmp_path / "out", self_dir=self_dir)
    ws = eng.workspace_for("s:1")
    seed = json.loads((ws / ".agent3" / "seed.json").read_text(encoding="utf-8"))
    assert "systemprompt.md" in seed["files"]

    # an unmodified copy follows the new self; an agent-edited file is left alone
    (self_dir / "systemprompt.md").write_text("PROMPT v2", encoding="utf-8")
    (self_dir / "skills" / "demo" / "SKILL.md").write_text("skill v2", encoding="utf-8")
    (ws / "skills" / "demo" / "SKILL.md").write_text("agent edit", encoding="utf-8")
    eng.workspace_for("s:1")
    assert (ws / "systemprompt.md").read_text(encoding="utf-8") == "PROMPT v2"
    assert (ws / "skills" / "demo" / "SKILL.md").read_text(encoding="utf-8") == "agent edit"

    # a later upstream edit still does not clobber that edit
    (self_dir / "skills" / "demo" / "SKILL.md").write_text("skill v3", encoding="utf-8")
    eng.workspace_for("s:1")
    assert (ws / "skills" / "demo" / "SKILL.md").read_text(encoding="utf-8") == "agent edit"


def test_default_workspace_seeds_repo_root_bundled_skills(tmp_path: Path) -> None:
    eng = te.TurnEngine(model="m", output_dir=tmp_path / "out", security="off")
    ws = eng.workspace_for("s:1")
    assert (ws / "skills" / "self-modify" / "SKILL.md").is_file()
    assert (ws / "skills" / "cognition-planning" / "SKILL.md").is_file()


def test_legacy_workspace_is_adopted_with_backup(tmp_path: Path) -> None:
    self_dir = tmp_path / "self"
    self_dir.mkdir()
    (self_dir / "systemprompt.md").write_text("PROMPT NEW", encoding="utf-8")
    eng = te.TurnEngine(model="m", output_dir=tmp_path / "out", self_dir=self_dir)
    (self_dir / "skills" / "s").mkdir(parents=True)
    (self_dir / "skills" / "s" / "SKILL.md").write_text("skill new", encoding="utf-8")
    ws = eng.session_dir("old") / "workspace"
    ws.mkdir(parents=True)
    (ws / "systemprompt.md").write_text("PROMPT OLD", encoding="utf-8")
    (ws / "skills" / "s").mkdir(parents=True)
    (ws / "skills" / "s" / "SKILL.md").write_text("skill old", encoding="utf-8")
    assert eng.workspace_for("old") == ws
    # every stale file of a legacy workspace is adopted in the same pass, not just the first
    assert (ws / "systemprompt.md").read_text(encoding="utf-8") == "PROMPT NEW"
    assert (ws / "skills" / "s" / "SKILL.md").read_text(encoding="utf-8") == "skill new"
    backup = ws / ".agent3" / "seed_backup"
    assert (backup / "systemprompt.md").read_text(encoding="utf-8") == "PROMPT OLD"
    assert (backup / "skills" / "s" / "SKILL.md").read_text(encoding="utf-8") == "skill old"
    # and an edit after adoption is preserved on the next access
    (ws / "systemprompt.md").write_text("AGENT EDIT", encoding="utf-8")
    (self_dir / "systemprompt.md").write_text("PROMPT NEWER", encoding="utf-8")
    eng.workspace_for("old")
    assert (ws / "systemprompt.md").read_text(encoding="utf-8") == "AGENT EDIT"


def test_venv_bin_env_override_and_allow_paths(tmp_path: Path, monkeypatch) -> None:
    from agent3.infra import config as C

    monkeypatch.delenv("AGENT3_VENV", raising=False)
    monkeypatch.setenv("AGENT3_PYTHON", str(tmp_path / "pbin" / "python"))
    assert C.venv_bin() == tmp_path / "pbin"

    venv = tmp_path / "custom-venv"
    (venv / "bin").mkdir(parents=True)
    monkeypatch.setenv("AGENT3_VENV", str(venv))
    assert C.venv_bin() == venv / "bin"

    monkeypatch.delenv("AGENT3_VENV", raising=False)
    monkeypatch.delenv("AGENT3_PYTHON", raising=False)
    e = te.TurnEngine(model="m", output_dir=tmp_path / "out")
    assert C.venv_bin() in e.allow_paths
