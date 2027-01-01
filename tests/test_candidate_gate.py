"""Selection-stage rejection of candidates whose harness could never be promoted.

Before this, ``agent3 optimize`` only reported a failing promote gate after the run;
every candidate (and the selector session that graded them) was paid for anyway.
"""

from __future__ import annotations

from pathlib import Path

from harness2.core import schedule
from harness2.demo import DemoAdapter, DemoProposer


class _GateAdapter(DemoAdapter):
    """DemoAdapter plus a candidate_gate hook that refuses the labels it is told to."""

    reject: tuple[str, ...] = ()

    def candidate_gate(self, harness_dir: Path) -> dict | None:
        label = Path(harness_dir).name
        if label in self.reject:
            return {"ok": False, "errors": [f"conflict: systemprompt.md ({label})"]}
        return {"ok": True, "errors": []}


class _CountingSelector(DemoProposer):
    def __init__(self, spec, *a, **k):
        super().__init__(spec, *a, **k)
        self.selection_calls = 0

    def call(self, mission, context_dir, label, **kwargs):
        if str(label).startswith("select."):
            self.selection_calls += 1
        return super().call(mission, context_dir, label, **kwargs)


def _run(tmp_path: Path, reject: tuple[str, ...], k: int = 2):
    adapter = _GateAdapter(tmp_path)
    adapter.reject = reject
    prop = DemoProposer(adapter.spec.channels["proposer"])
    selector = _CountingSelector(adapter.spec.channels["selector"])
    task = adapter.tasks()[0]
    result = schedule.run_task(
        task,
        k,
        adapter=adapter,
        prop=prop,
        selector_prop=selector,
        runs_root=adapter.spec.runs_root,
        modes=("agg",),
    )
    summary = result if isinstance(result, dict) else result.to_dict()
    return adapter, selector, summary


def test_gate_hook_drops_candidates_before_selection(tmp_path: Path) -> None:
    _adapter, selector, summary = _run(tmp_path, reject=("agg1", "agg2"))
    sel = summary["selections"]["agg"]
    assert sel["gate_rejected"] == {
        "agg1": ["conflict: systemprompt.md (agg1)"],
        "agg2": ["conflict: systemprompt.md (agg2)"],
    }
    assert any("candidate_gate" in e for e in summary["errors"])
    assert not sel["ok"] and "candidate_gate" in sel["error"]
    # the selector model was never asked to pick among rejected candidates
    assert selector.selection_calls == 0


def test_gate_passes_candidates_through_when_none_rejected(tmp_path: Path) -> None:
    _adapter, selector, summary = _run(tmp_path, reject=())
    sel = summary["selections"]["agg"]
    assert "gate_rejected" not in sel
    assert sel["ok"]
    assert sel["chosen_label"] in {"agg1", "agg2"}
    assert selector.selection_calls == 1


def test_gate_exception_keeps_the_candidate(tmp_path: Path) -> None:
    class _Broken(_GateAdapter):
        def candidate_gate(self, harness_dir: Path) -> dict | None:
            raise RuntimeError("gate blew up")

    adapter = _Broken(tmp_path)
    prop = DemoProposer(adapter.spec.channels["proposer"])
    task = adapter.tasks()[0]
    result = schedule.run_task(
        task,
        2,
        adapter=adapter,
        prop=prop,
        selector_prop=prop,
        runs_root=adapter.spec.runs_root,
        modes=("agg",),
    )
    summary = result if isinstance(result, dict) else result.to_dict()
    sel = summary["selections"]["agg"]
    assert sel["ok"] and sel["chosen_label"] in {"agg1", "agg2"}
    assert "gate_rejected" not in sel


def test_adapter_without_hook_is_unaffected() -> None:
    kept, rejected = schedule._apply_candidate_gate(
        object(), {"agg1": object()}, Path("/tmp/does-not-exist")
    )
    assert list(kept) == ["agg1"] and rejected == {}


def test_eval_adapter_gate_is_off_without_a_base_harness(tmp_path: Path) -> None:
    """Without ``--base-harness`` there is nothing to promote into → no gate verdict."""
    from agent3.bench.evals import Agent3EvalAdapter

    adapter = Agent3EvalAdapter(tmp_path, tmp_path / "tasks")
    assert adapter.candidate_gate(tmp_path / "base") is None


def test_eval_adapter_gate_reports_promote_verdict(tmp_path: Path) -> None:
    from agent3.bench.evals import Agent3EvalAdapter
    from agent3.infra import config

    adapter = Agent3EvalAdapter(
        tmp_path, tmp_path / "tasks", base_harness_dir=config.DEFAULT_SELF_DIR
    )
    chosen = tmp_path / "chosen"
    (chosen).mkdir()
    verdict = adapter.candidate_gate(adapter.base_harness())
    assert verdict is not None and verdict["ok"] is True
