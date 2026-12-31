"""Every eval task has a working grader: rejects empty workspace, accepts reference."""

from __future__ import annotations

import importlib.util
import json

from agent3.infra import config

EVALS = config.REPO_ROOT / "evals"


def _verify_module():
    spec = importlib.util.spec_from_file_location("verify_tasks", EVALS / "verify_tasks.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_eval_task_set_is_verified() -> None:
    vt = _verify_module()
    tasks = sorted(p for p in (EVALS / "tasks").iterdir() if (p / "task.json").is_file())
    assert len(tasks) == 41, f"expected 41 eval tasks, got {len(tasks)}"
    domains = set()
    hard = 0
    hidden = 0
    for td in tasks:
        meta = json.loads((td / "task.json").read_text(encoding="utf-8"))
        domains.add(meta["domain"])
        hard += int(meta.get("tier") == "hard")
        hidden += int(meta.get("tier") == "hidden")
        assert (td / "reference").is_dir(), f"{td.name}: missing reference/"
        s0, s1 = vt.verify_task(td)
        assert not s0["all_pass"], f"{td.name}: empty workspace passes"
        assert s1["all_pass"], f"{td.name}: reference does not pass"
    # coverage across capability domains
    assert {"code", "ledger", "data", "logs", "text", "planning", "security", "ops"} <= domains
    assert hard == 6, f"expected 6 hard-tier tasks, got {hard}"
    assert hidden == 5, f"expected 5 hidden-test tasks, got {hidden}"
