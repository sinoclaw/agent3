"""The promote gate runs while the proposer can still fix the tree, and k=1 no longer
adopts a candidate that costs more than the base rollout it would replace.

Both were found by the 2027-01-02 optimize pilot on self/: a candidate whose prompt lost
``## Your own source code`` was only refused *after* its rollout, and a candidate that
used 12 llm calls where the base used 8 was adopted (same score) merely because k=1 has
no selector session to compare them.
"""

from __future__ import annotations

from pathlib import Path
from unittest.mock import patch

import pytest
from harness2.core import recursion, schedule
from harness2.core import tree as htree
from harness2.core.proposer import Proposer
from harness2.demo import DemoAdapter, DemoProposer

from agent3.bench.evals import Agent3EvalAdapter
from agent3.infra import config


def _self_tree(surface) -> dict[str, str]:
    return htree.read_tree(surface, config.DEFAULT_SELF_DIR)


def test_validate_tree_rejects_a_tree_the_promote_gate_refuses(tmp_path: Path) -> None:
    adapter = Agent3EvalAdapter(
        tmp_path, tmp_path / "tasks", base_harness_dir=config.DEFAULT_SELF_DIR
    )
    surface = adapter.substrate.surface()
    base = _self_tree(surface)
    broken = dict(base)
    prompt = base["systemprompt.md"]
    head, _sep, _tail = prompt.partition("## Your own source code")
    broken["systemprompt.md"] = head  # a task-shaped rewrite that drops the sections
    with pytest.raises(ValueError, match=r"cannot be promoted into self/"):
        adapter.validate_tree(broken)


def test_validate_tree_accepts_the_base_tree_and_an_added_skill(tmp_path: Path) -> None:
    adapter = Agent3EvalAdapter(
        tmp_path, tmp_path / "tasks", base_harness_dir=config.DEFAULT_SELF_DIR
    )
    surface = adapter.substrate.surface()
    base = _self_tree(surface)
    assert adapter.validate_tree(base) is None
    added = dict(base)
    added["skills/spec-conformance/SKILL.md"] = (
        "---\nname: spec-conformance\ndescription: implement a spec'd stub module\n---\n\n"
        "# Spec conformance\n\nRead the spec, implement, verify.\n"
    )
    assert adapter.validate_tree(added) is None


def test_validate_tree_is_off_without_a_base_harness(tmp_path: Path) -> None:
    """``--eval-base`` runs have nothing to promote into → no promote gate at validation."""
    adapter = Agent3EvalAdapter(tmp_path, tmp_path / "tasks")
    adapter.validate_tree({"systemprompt.md": "anything at all"})


class _EffAdapter(DemoAdapter):
    """DemoAdapter with the optional harness2 ``efficiency`` hook, keyed by rollout label."""

    calls: dict[str, int] = {}
    costs: dict[str, float] = {}

    def efficiency(self, run_dir: Path) -> dict | None:
        label = Path(run_dir).name
        if label not in self.calls:
            return None
        return {"llm_calls": self.calls[label], "cost_cny": self.costs.get(label, 0.0)}


def _k1(tmp_path: Path, calls: dict[str, int], costs: dict[str, float] | None = None):
    adapter = _EffAdapter(tmp_path)
    adapter.calls = dict(calls)
    adapter.costs = dict(costs or {})
    prop = DemoProposer(adapter.spec.channels["proposer"])
    result = schedule.run_task(
        "ledger-1",
        1,
        adapter=adapter,
        prop=prop,
        selector_prop=prop,
        runs_root=adapter.spec.runs_root,
        modes=("agg",),
    )
    return result if isinstance(result, dict) else result.to_dict()


def test_k1_keeps_base_when_the_candidate_costs_more_calls(tmp_path: Path) -> None:
    summary = _k1(tmp_path, calls={"base1": 8, "agg1": 12})
    sel = summary["selections"]["agg"]
    assert sel["ok"] and sel["chosen_is_base"] and sel["chosen_label"] == "base1"
    assert "12 llm calls vs base 8" in sel["why"]
    assert sel["chosen_tree_is_base"] is True
    assert Path(sel["chosen_run_dir"]).name == "base1"


def test_k1_keeps_base_when_the_cost_is_higher_for_the_same_calls(tmp_path: Path) -> None:
    summary = _k1(tmp_path, calls={"base1": 8, "agg1": 8}, costs={"base1": 0.01, "agg1": 0.04})
    sel = summary["selections"]["agg"]
    assert sel["chosen_is_base"] and "¥0.0400" in sel["why"]


def test_k1_adopts_a_cheaper_candidate(tmp_path: Path) -> None:
    summary = _k1(tmp_path, calls={"base1": 8, "agg1": 5})
    sel = summary["selections"]["agg"]
    assert sel["ok"] and not sel["chosen_is_base"] and sel["chosen_label"] == "agg1"


def test_k1_without_an_efficiency_hook_keeps_old_behaviour(tmp_path: Path) -> None:
    """Adapters that cannot report cost are untouched: the single final is delivered."""
    adapter = DemoAdapter(tmp_path)
    prop = DemoProposer(adapter.spec.channels["proposer"])
    result = schedule.run_task(
        "ledger-1",
        1,
        adapter=adapter,
        prop=prop,
        selector_prop=prop,
        runs_root=adapter.spec.runs_root,
        modes=("agg",),
    )
    summary = result if isinstance(result, dict) else result.to_dict()
    sel = summary["selections"]["agg"]
    assert sel["ok"] and sel["chosen_label"] == "agg1" and not sel["chosen_is_base"]


class _StrictAdapter(DemoAdapter):
    """DemoAdapter whose validate_tree carries a promote-gate rule, as agent3's does."""

    def validate_tree(self, harness) -> None:
        super().validate_tree(harness)
        if "## Keep me" not in harness.get("systemprompt.md", ""):
            raise ValueError(
                "cannot be promoted into self/: systemprompt.md is missing section '## Keep me'"
            )


def test_validate_tree_error_reaches_the_proposer_as_retry_feedback(tmp_path: Path) -> None:
    adapter = _StrictAdapter(tmp_path)
    missions: list[str] = []

    def session(cwd, mission, system, wall):
        harness = Path(cwd) / "context/harness"
        missions.append(mission)
        script = harness / "scripts/summarize.py"
        script.write_text(script.read_text().replace(" if amount > 0", ""), encoding="utf-8")
        prompt = harness / "systemprompt.md"
        if "PREVIOUS ATTEMPT WAS REJECTED" not in mission:
            prompt.write_text("a task-shaped rewrite that dropped the required section\n")
        else:
            prompt.write_text("Reconcile the ledger.\n\n## Keep me\nkeep this section\n")
        return "<notes>Keep signed amounts.</notes>", 0.0, ""

    work = tmp_path / "retry"
    prop = Proposer(adapter.spec.channels["proposer"], audit_dir=work / "audit")
    with patch.object(prop, "_opencode", side_effect=session):
        stage = recursion._run_stage(
            label="agg1",
            dim="INV",
            job="Repair the script",
            adapter=adapter,
            prop=prop,
            ctx_dir=work / "context",
            task_id="ledger-1",
            rollouts=[],
            fallback=htree.read_tree(adapter.substrate.surface(), adapter.base_harness()),
            harness_dir=adapter.base_harness(),
            library_dir=None,
        )
    assert stage.fell_back is False and stage.attempts == 2
    assert "cannot be promoted into self/" in missions[1]
    assert "## Keep me" in stage.tree["systemprompt.md"]
    assert " if amount > 0" not in stage.tree["scripts/summarize.py"]
