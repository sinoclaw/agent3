"""Agent3EvalAdapter: materials, execute, delivery, score (real check.py subprocess)."""

from __future__ import annotations

import json
from pathlib import Path

from langchain_core.messages import AIMessage

from agent3.bench.evals import Agent3EvalAdapter


def _make_tasks(root: Path) -> Path:
    tasks = root / "tasks"
    t1 = tasks / "t1"
    (t1 / "files").mkdir(parents=True)
    (t1 / "task.json").write_text(
        json.dumps({"prompt": "write hello", "domain": "math"}), encoding="utf-8"
    )
    (t1 / "files" / "input.txt").write_text("12", encoding="utf-8")
    (t1 / "check.py").write_text(
        "import json, sys\nfrom pathlib import Path\nws = Path(sys.argv[1])\n"
        "txt = (ws / 'answer.txt').read_text() if (ws / 'answer.txt').is_file() else ''\n"
        "ok = txt.strip() == '42'\n"
        "print(json.dumps({'n_passed': 1 if ok else 0, 'n_criteria': 1, 'all_pass': ok}))\n",
        encoding="utf-8",
    )
    t2 = tasks / "t2"
    t2.mkdir()
    (t2 / "task.json").write_text(json.dumps({"prompt": "no domain"}), encoding="utf-8")
    t3 = tasks / "t3"
    t3.mkdir()
    (t3 / "task.json").write_text(json.dumps({"prompt": "weird check"}), encoding="utf-8")
    (t3 / "check.py").write_text(
        "print('not json')\nprint('{\"n_passed\": 1}')\n", encoding="utf-8"
    )
    (tasks / "ignored").mkdir()  # no task.json → not a task
    return tasks


def test_adapter_metadata_and_base(tmp_path: Path) -> None:
    tasks = _make_tasks(tmp_path)
    ad = Agent3EvalAdapter(tmp_path / "root", tasks)
    assert ad.tasks() == ["t1", "t2", "t3"]
    assert ad.domain_of("t1") == "math" and ad.domain_of("t2") == "misc"
    assert ad.task_prompt("t1") == "write hello"
    assert ad.task_files("t1") == tasks / "t1" / "files"
    assert ad.base_harness().is_dir() and (ad.base_harness() / "systemprompt.md").read_text(
        encoding="utf-8"
    ).startswith("You are an agent")
    assert ad.validate_tree({}) is None
    assert ad.spec.name == "agent3-eval"


def test_adapter_execute_score_and_deliverables(tmp_path: Path) -> None:
    tasks = _make_tasks(tmp_path)
    ad = Agent3EvalAdapter(tmp_path / "root", tasks)

    def _run42(ws, prompt, timeout=300, **kw):
        (Path(ws) / "answer.txt").write_text("42", encoding="utf-8")
        return [AIMessage(content="42")]

    ad.substrate.run_agent = _run42  # type: ignore[method-assign]
    ad.substrate.last_usage = {"prompt_tokens": 3, "completion_tokens": 1, "total_tokens": 4}
    run_dir = ad.execute("t1", None, "eval-base/t1/base1")
    assert ad.execution_count == 1
    assert (run_dir / "answer.txt").read_text(encoding="utf-8") == "42"
    assert (run_dir / "workspace" / "input.txt").read_text(encoding="utf-8") == "12"
    assert (run_dir / "trajectory.md").is_file()
    meta = json.loads((run_dir / "meta.json").read_text(encoding="utf-8"))
    assert (
        meta["task"] == "t1"
        and meta["run_id"] == "eval-base/t1/base1"
        and meta["usage"]["total_tokens"] == 4
    )
    # provenance: a rollout names the harness tree it staged and the code that produced it
    assert len(meta["harness_sha256"]) == 32
    assert "commit" in meta and "dirty" in meta and meta["ts"] > 0
    other = Agent3EvalAdapter(tmp_path / "root2", tasks)
    other.substrate.run_agent = _run42  # type: ignore[method-assign]
    other.substrate.last_usage = {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2}
    keep = tmp_path / "base-keep"
    (tmp_path / "base-keep" / "skills" / "x").mkdir(parents=True)
    keep.joinpath("systemprompt.md").write_text("OTHER PROMPT", encoding="utf-8")
    alt = Agent3EvalAdapter(tmp_path / "root3", tasks, base_harness_dir=keep)
    alt.substrate.run_agent = _run42  # type: ignore[method-assign]
    alt.substrate.last_usage = {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2}
    meta2 = json.loads(
        (alt.execute("t1", None, "r/t1/x1") / "meta.json").read_text(encoding="utf-8")
    )
    assert meta2["harness_sha256"] != meta["harness_sha256"]  # different harness tree digest
    assert ad.total_usage["total_tokens"] == 4
    assert ad.delivered(run_dir) is True
    assert (
        ad.trajectory(run_dir, obs_trunc=50)
        == (run_dir / "trajectory.md").read_text(encoding="utf-8")[:50]
    )
    assert ad.deliverable_text(run_dir) == "42"
    files = ad.deliverable_files(run_dir)
    assert files["answer.txt"] == "42"
    # staged but untouched files (task material, harness tree) are not deliverables
    assert "input.txt" not in files and "systemprompt.md" not in files

    sc = ad.score(run_dir, "t1")
    assert sc == {"n_passed": 1, "n_criteria": 1, "all_pass": True}
    assert ad.score(run_dir, "t2") is None  # no check.py
    sc3 = ad.score(run_dir, "t3")
    assert sc3 and sc3["n_criteria"] == 1 and sc3["n_passed"] == 1 and sc3["all_pass"] is True

    # re-execute clears the old workspace
    (run_dir / "workspace" / "stale.txt").write_text("x", encoding="utf-8")

    def _run0(ws, prompt, timeout=300, **kw):
        (Path(ws) / "answer.txt").write_text("0", encoding="utf-8")
        (Path(ws) / "input.txt").write_text("13", encoding="utf-8")  # an edited input
        return [AIMessage(content="0")]

    ad.substrate.run_agent = _run0  # type: ignore[method-assign]
    again = ad.execute("t1", None, "eval-base/t1/base1")
    assert not (again / "workspace" / "stale.txt").exists()
    assert ad.score(again, "t1")["all_pass"] is False
    assert ad.deliverable_text(again) == "0"
    # a staged input the rollout changed IS part of what it produced
    assert ad.deliverable_files(again)["input.txt"] == "13"


def test_adapter_delivered_and_text_fallback(tmp_path: Path) -> None:
    tasks = _make_tasks(tmp_path)
    ad = Agent3EvalAdapter(tmp_path / "root", tasks)
    rd = tmp_path / "rd"
    rd.mkdir()
    (rd / "answer.txt").write_text("top", encoding="utf-8")
    assert ad.delivered(rd) is True and ad.deliverable_text(rd) == "top"
    empty = tmp_path / "empty-run"
    empty.mkdir()
    assert ad.delivered(empty) is False


def test_adapter_records_budget_error_and_cost_columns(tmp_path: Path) -> None:
    tasks = _make_tasks(tmp_path)
    ad = Agent3EvalAdapter(tmp_path / "root", tasks)

    def _truncated(ws, prompt, timeout=300, **kw):
        ad.substrate.last_error = "GraphRecursionError: Recursion limit of 64 reached"
        return [AIMessage(content="partial answer")]

    ad.substrate.run_agent = _truncated  # type: ignore[method-assign]
    run_dir = ad.execute("t1", None, "eval-base/t1/base1")
    meta = json.loads((run_dir / "meta.json").read_text(encoding="utf-8"))
    assert meta["error"].startswith("GraphRecursionError")
    assert meta["harness"] is None
    # the partial trajectory survives the budget stop instead of an empty file
    assert "partial answer" in (run_dir / "trajectory.md").read_text(encoding="utf-8")
    for key in ("prompt_tokens", "completion_tokens", "cost_cny", "llm_calls", "tool_call_spans"):
        assert key in meta


def test_adapter_tier_of_reads_task_json(tmp_path: Path) -> None:
    tasks = _make_tasks(tmp_path)
    hidden = tasks / "t_hidden"
    hidden.mkdir()
    (hidden / "task.json").write_text(
        json.dumps({"prompt": "p", "tier": "hidden"}), encoding="utf-8"
    )
    ad = Agent3EvalAdapter(tmp_path / "root", tasks)
    assert ad.tier_of("t_hidden") == "hidden"
    assert ad.tier_of("t1") == "easy"


def test_hermetic_tools_turn_off_every_network_family() -> None:
    from agent3.bench.evals import HERMETIC_TOOLS

    for key in (
        "web",
        "browser",
        "vision",
        "tts",
        "stt",
        "video",
        "imagegen",
        "a2a_client",
        "mcp_servers",
        "cognition",
        "worldgraph",
        "workflow",
    ):
        assert HERMETIC_TOOLS[key] is False, key


def test_reflection_context_does_not_repeat_candidate_trajectories(tmp_path: Path) -> None:
    """The experience session already has every candidate trajectory in rollouts/; the pool
    must not serve the same text a second time under pool/<label>/rollout.md."""
    import shutil

    from harness2.core import context as hctx

    tasks = _make_tasks(tmp_path)
    ad = Agent3EvalAdapter(tmp_path / "root", tasks)
    base = ad.base_harness()
    cand = tmp_path / "cand"
    shutil.copytree(base, cand)
    (cand / "systemprompt.md").write_text("edited harness", encoding="utf-8")

    tree = hctx.build(tmp_path / "ctx", ad, "t1", (), harness_dir=base, pool=[("inv1", cand, None)])
    assert not (tmp_path / "ctx" / "pool" / "inv1" / "rollout.md").exists()
    assert (tmp_path / "ctx" / "pool" / "inv1" / "harness.diff").is_file()
    assert tree.pool == ["inv1"] and tree.pool_rollouts is False
    assert "their trajectories are in context/rollouts/" in tree.layout


def test_base_harness_can_be_seeded_from_a_real_tree(tmp_path: Path) -> None:
    """--base-harness: the baseline is a copy of the given tree (so promote merges, not conflicts)."""
    from agent3.core import promote as pr
    from agent3.core.surface import DEEPAGENTS_SURFACE as SURFACE

    tasks = _make_tasks(tmp_path)
    seed = tmp_path / "seed"
    (seed / "skills" / "demo").mkdir(parents=True)
    prompt = "You are agent³, the real production prompt.\n\n## Section\nBody line.\n"
    (seed / "systemprompt.md").write_text(prompt, encoding="utf-8")
    (seed / "skills" / "demo" / "SKILL.md").write_text("# demo\n", encoding="utf-8")

    ad = Agent3EvalAdapter(tmp_path / "root", tasks, base_harness_dir=seed)
    assert (ad.base_harness() / "systemprompt.md").read_text(encoding="utf-8") == prompt
    assert (ad.base_harness() / "skills" / "demo" / "SKILL.md").is_file()

    # an optimization that appends a rule to the real prompt promotes as a plain replace
    chosen = tmp_path / "chosen"
    chosen.mkdir()
    (chosen / "systemprompt.md").write_text(prompt + "\nExtra rule.\n", encoding="utf-8")
    (chosen / "skills" / "demo").mkdir(parents=True)
    (chosen / "skills" / "demo" / "SKILL.md").write_text("# demo\n", encoding="utf-8")
    plan = pr.build_plan(SURFACE, ad.base_harness(), chosen, seed)
    assert not plan.conflicts
    entry = next(f for f in plan.files if f.rel == "systemprompt.md")
    assert entry.action == "replace" and "Extra rule." in (entry.content or "")


def test_base_harness_without_a_systemprompt_is_rejected(tmp_path: Path) -> None:
    tasks = _make_tasks(tmp_path)
    (tmp_path / "empty").mkdir()
    try:
        Agent3EvalAdapter(tmp_path / "root", tasks, base_harness_dir=tmp_path / "empty")
    except ValueError as exc:
        assert "no systemprompt.md" in str(exc)
    else:  # pragma: no cover
        raise AssertionError("expected ValueError")
