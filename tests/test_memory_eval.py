"""Memory-recall contrast: seeding, adapter wiring, and the `agent3 memory-eval` command."""

from __future__ import annotations

import json
from pathlib import Path

from langchain_core.messages import AIMessage

from agent3.bench.evals import Agent3EvalAdapter
from agent3.cli import bench as cli_bench
from agent3.tools import memory


def _make_tasks(root: Path) -> Path:
    tasks = root / "tasks"
    t1 = tasks / "t1"
    (t1 / "files").mkdir(parents=True)
    (t1 / "task.json").write_text(json.dumps({"prompt": "p", "domain": "memory"}), encoding="utf-8")
    (t1 / "files" / "in.txt").write_text("x", encoding="utf-8")
    (t1 / "check.py").write_text(
        "import json, sys\nfrom pathlib import Path\n"
        "ws = Path(sys.argv[1])\n"
        "ok = (ws / 'answer.txt').is_file()\n"
        "print(json.dumps({'n_passed': int(ok), 'n_criteria': 1, 'all_pass': ok}))\n",
        encoding="utf-8",
    )
    seed = tasks / "_seed"
    seed.mkdir()
    (seed / "rule.md").write_text("rule one", encoding="utf-8")
    return tasks


def test_seed_path_retains_each_file(monkeypatch, tmp_path: Path) -> None:
    seen: list[tuple[str, str]] = []

    def _retain(content, bank_id=None, url=None, context=None):  # noqa: ANN001, ARG001
        seen.append((bank_id, content))
        return "retained: ok=True items=1"

    monkeypatch.setattr(memory, "retain_text", _retain)
    seed = tmp_path / "_seed"
    seed.mkdir()
    (seed / "a.md").write_text("alpha", encoding="utf-8")
    (seed / "b.md").write_text("beta", encoding="utf-8")
    (seed / "empty.md").write_text("  ", encoding="utf-8")

    lines = memory.seed_path(seed, bank_id="b1")
    assert seen == [("b1", "alpha"), ("b1", "beta")]
    assert lines == ["a.md: retained: ok=True items=1", "b.md: retained: ok=True items=1"]


def test_adapter_records_memory_context_and_tool_calls(monkeypatch, tmp_path: Path) -> None:
    tasks = _make_tasks(tmp_path)
    ad = Agent3EvalAdapter(tmp_path / "root", tasks, memory_bank="bank1", memory_autosave=True)
    assert ad.substrate.memory_bank == "bank1" and ad.substrate.memory_autosave is True

    def _run(ws, prompt, timeout=300, **kw):  # noqa: ANN001, ANN202, ARG001
        (Path(ws) / "answer.txt").write_text("ok", encoding="utf-8")
        ad.substrate.last_memory_context = "- 财年从 4 月开始"
        ad.substrate.last_usage = {"prompt_tokens": 7, "completion_tokens": 3, "total_tokens": 10}
        return [
            AIMessage(
                content="",
                tool_calls=[{"name": "memory_recall", "args": {"query": "q"}, "id": "1"}],
            ),
            AIMessage(content="done"),
        ]

    monkeypatch.setattr(ad.substrate, "run_agent", _run)
    run_dir = ad.execute("t1", None, "r1")
    meta = json.loads((run_dir / "meta.json").read_text(encoding="utf-8"))
    assert meta["memory_bank"] == "bank1"
    assert "财年" in meta["memory_context"]
    assert meta["memory_recall_calls"] == 1 and meta["memory_save_calls"] == 0


def test_memory_seed_without_bank_is_a_noop(monkeypatch, tmp_path: Path, capsys) -> None:
    called: list[str] = []
    monkeypatch.setattr(cli_bench, "_seed_bank", cli_bench._seed_bank)
    monkeypatch.setattr(memory, "seed_path", lambda *a, **kw: called.append("x") or [])
    cli_bench._seed_bank(str(tmp_path), None)
    assert called == []
    assert "ignored" in capsys.readouterr().out


def test_memory_eval_command_reports_both_arms(monkeypatch, tmp_path: Path) -> None:
    tasks = _make_tasks(tmp_path)
    seeds: list[tuple[str, str | None]] = []
    monkeypatch.setattr(
        memory,
        "seed_path",
        lambda p, bank_id=None, **kw: (
            seeds.append((str(p), bank_id)) or ["rule.md: retained: ok=True items=1"]
        ),
    )
    monkeypatch.setattr("agent3.core.llm.make_chat_model", lambda *a, **kw: object())

    seen_banks: list[str | None] = []

    def _fake_execute(self, task_id, harness_dir, run_id, timeout=None):  # noqa: ANN001, ARG002
        seen_banks.append(self.memory_bank)
        run_dir = self.root / "executions" / run_id
        ws = run_dir / "workspace"
        ws.mkdir(parents=True, exist_ok=True)
        if self.memory_bank:
            (ws / "answer.txt").write_text("ok", encoding="utf-8")
        usage = {"prompt_tokens": 100 if self.memory_bank else 50, "completion_tokens": 5}
        for k, v in usage.items():
            self.total_usage[k] += v
        (run_dir / "meta.json").write_text(
            json.dumps(
                {
                    "usage": usage,
                    "wall_s": 1.0,
                    "memory_recall_calls": 1 if self.memory_bank else 0,
                    "memory_context": "- rule" if self.memory_bank else None,
                }
            ),
            encoding="utf-8",
        )
        return run_dir

    monkeypatch.setattr(Agent3EvalAdapter, "execute", _fake_execute)
    out = tmp_path / "out"
    rc = cli_bench.cmd_memory_eval(
        [
            "--tasks-dir",
            str(tasks),
            "--output",
            str(out),
            "--bank",
            "banktest",
        ]
    )
    assert rc == 0
    assert seen_banks == [None, "banktest"]
    assert seeds and seeds[0][1] == "banktest"
    report = json.loads((out / "memory-eval.json").read_text(encoding="utf-8"))
    assert report["arms"]["base"]["n_pass"] == 0
    assert report["arms"]["memory"]["n_pass"] == 1
    assert report["delta"]["n_pass"] == 1
    assert report["delta"]["prompt_tokens"] == 50
    assert report["arms"]["memory"]["rows"][0]["memory_recall_calls"] == 1


def test_eval_adapter_is_hermetic_by_default(tmp_path: Path) -> None:
    """Eval rollouts must not reach the web / A2A peers / MCP; file + memory tools only."""
    tasks = _make_tasks(tmp_path)
    ad = Agent3EvalAdapter(tmp_path / "root", tasks, memory_bank="bank1")
    sub = ad.substrate
    for flag in ("web", "browser", "vision", "tts", "imagegen", "a2a_client", "mcp_servers"):
        assert getattr(sub, flag) is False, flag
    assert sub.memory_bank == "bank1"

    full = Agent3EvalAdapter(tmp_path / "root2", tasks, hermetic=False)
    assert full.substrate.web is True and full.substrate.a2a_client is True


def test_execute_records_rollout_error(monkeypatch, tmp_path: Path) -> None:
    tasks = _make_tasks(tmp_path)
    ad = Agent3EvalAdapter(tmp_path / "root", tasks)

    def _boom(*a, **kw):  # noqa: ANN001, ANN002, ANN003
        raise RuntimeError("recursion limit")

    monkeypatch.setattr(ad.substrate, "run_agent", _boom)
    run_dir = ad.execute("t1", None, "err1")
    meta = json.loads((run_dir / "meta.json").read_text(encoding="utf-8"))
    assert meta["error"] == "RuntimeError: recursion limit"
    assert ad.score(run_dir, "t1")["all_pass"] is False
