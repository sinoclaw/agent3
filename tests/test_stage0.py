"""Stage-0 wiring tests: base harness fails, refined harness passes (zero API cost)."""

from __future__ import annotations

from decimal import Decimal
from pathlib import Path

from agent3.bench import Agent3LedgerAdapter, expected_total


def test_expected_total(tmp_path):
    adapter = Agent3LedgerAdapter(tmp_path)
    assert expected_total(adapter.task_files("ledger-1") / "ledger.csv") == Decimal("85.15")
    assert expected_total(adapter.task_files("ledger-2") / "ledger.csv") == Decimal("20.25")
    assert expected_total(adapter.task_files("ledger-3") / "ledger.csv") == Decimal("34.00")


def test_base_fails_and_refined_passes(tmp_path):
    adapter = Agent3LedgerAdapter(tmp_path)

    # base tree: script drops credits -> wrong total
    run = adapter.execute("ledger-1", None, "base-run")
    assert adapter.score(run, "ledger-1")["all_pass"] is False
    assert adapter.delivered(run) is True
    traj = adapter.trajectory(run, obs_trunc=10_000)
    assert "[ACTION] execute" in traj and "[OBSERVATION]" in traj

    # refined tree: drop the positive-only filter -> correct total
    refined = tmp_path / "refined"
    (refined / "scripts").mkdir(parents=True)
    for name in (
        "systemprompt.md",
        "guardrails.md",
        "LongTermMEMORY.md",
        "tool_descriptions/tool_guidance.md",
    ):
        src = adapter.base_harness() / name
        dst = refined / name
        dst.parent.mkdir(parents=True, exist_ok=True)
        dst.write_text(src.read_text(encoding="utf-8"), encoding="utf-8")
    script = (adapter.base_harness() / "scripts/summarize.py").read_text(encoding="utf-8")
    (refined / "scripts/summarize.py").write_text(
        script.replace(" if amount > 0", ""), encoding="utf-8"
    )

    run2 = adapter.execute("ledger-1", refined, "refined-run")
    assert adapter.score(run2, "ledger-1")["all_pass"] is True
