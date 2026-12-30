"""Eval adapter tests: task discovery, grading, deliverables (no model)."""

from __future__ import annotations

import json
from pathlib import Path

from agent3.bench.evals import Agent3EvalAdapter


def _tasks(root: Path) -> Path:
    t = root / "tasks" / "ledger-sum"
    (t / "files").mkdir(parents=True)
    (t / "files" / "ledger.csv").write_text("a,b\n1,2\n", encoding="utf-8")
    (t / "task.json").write_text(
        json.dumps({"prompt": "sum the ledger", "domain": "ledger"}), encoding="utf-8"
    )
    (t / "check.py").write_text(
        "import json,sys\nfrom pathlib import Path\n"
        "ok = (Path(sys.argv[1]) / 'answer.txt').is_file()\n"
        "print(json.dumps({'n_passed': int(ok), 'n_criteria': 1}))\n",
        encoding="utf-8",
    )
    return root / "tasks"


def test_task_discovery_and_metadata(tmp_path: Path) -> None:
    tasks_dir = _tasks(tmp_path)
    adapter = Agent3EvalAdapter(tmp_path / "out", tasks_dir)
    assert adapter.tasks() == ["ledger-sum"]
    assert adapter.domain_of("ledger-sum") == "ledger"
    assert adapter.task_prompt("ledger-sum") == "sum the ledger"
    assert adapter.task_files("ledger-sum").is_dir()
    assert (adapter.base_harness() / "systemprompt.md").is_file()


def test_score_and_deliverables(tmp_path: Path) -> None:
    tasks_dir = _tasks(tmp_path)
    adapter = Agent3EvalAdapter(tmp_path / "out", tasks_dir)
    run_dir = tmp_path / "run1"
    ws = run_dir / "workspace"
    ws.mkdir(parents=True)
    (ws / "answer.txt").write_text("3", encoding="utf-8")
    (ws / "extra.py").write_text("print(1)\n", encoding="utf-8")

    assert adapter.delivered(run_dir) is True
    assert adapter.deliverable_text(run_dir) == "3"
    files = adapter.deliverable_files(run_dir)
    assert "answer.txt" in files and "extra.py" in files

    sc = adapter.score(run_dir, "ledger-sum")
    assert sc and sc["n_passed"] == 1 and sc["all_pass"] is True

    empty = tmp_path / "empty_run"
    (empty / "workspace").mkdir(parents=True)
    sc2 = adapter.score(empty, "ledger-sum")
    assert sc2 and sc2["n_passed"] == 0 and sc2["all_pass"] is False


def test_score_missing_check_returns_none(tmp_path: Path) -> None:
    tasks_dir = _tasks(tmp_path)
    adapter = Agent3EvalAdapter(tmp_path / "out", tasks_dir)
    assert adapter.score(tmp_path / "nowhere", "no-such-task") is None
