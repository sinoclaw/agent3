"""Deterministic proposer for stage 0 (no model service, zero cost)."""

from __future__ import annotations

import csv
from decimal import Decimal
from pathlib import Path

from harness2.core.proposer import Proposer, Reply


class DeterministicProposer(Proposer):
    """Scripted edits, selection and experience notes — mirrors Harness²'s DemoProposer."""

    def call(self, mission, context_dir, label, **kwargs) -> Reply:  # noqa: ANN001, ARG002
        context = Path(context_dir)
        workspace = None

        if label.startswith("select."):
            with (context / "source" / "ledger.csv").open(encoding="utf-8") as source:
                expected = sum(
                    (Decimal(row["amount"]) for row in csv.DictReader(source)), Decimal(0)
                )
            candidates = sorted((context / "candidates").glob("*.md"))
            chosen = next(
                (p.stem for p in candidates if f"Total: {expected:.2f}" in p.read_text()),
                candidates[0].stem if candidates else "",
            )
            text = (
                f"<why>The signed total matches the source ledger. expected={expected:.2f}</why>\n"
                f"```choice\n{chosen}\n```"
            )
        elif label.startswith("experience."):
            changed = (context / "harness/scripts/summarize.py").read_text() != (
                context / "base_harness/scripts/summarize.py"
            ).read_text()
            text = (
                "<edits>\ncomponent: scripts/summarize.py\ncandidates: inv1\n"
                "change: dropped the positive-only filter from the amount sum\n"
                "observed: the probe total included the credits the base run omitted\n"
                f"verdict: {'helped' if changed else 'no observed effect'}\n</edits>\n\n"
            ) + (
                "<experience>\ncue: When a ledger includes credits and debits\n"
                "lesson: Include both signs when summing in scripts/summarize.py.\n"
                "evidence: The scripts/summarize.py row -- removing the positive-only filter "
                "changed the probe total to include the credits omitted by the base trajectory.\n"
                "confidence: high for this observed arithmetic contrast\n</experience>"
                if changed
                else "NO_ENTRY"
            )
        else:
            workspace = context / "harness"
            script = workspace / "scripts/summarize.py"
            script.write_text(
                script.read_text().replace(" if amount > 0", ""), encoding="utf-8"
            )
            text = "<notes>Keep signed amounts: the base total omitted credits in the source ledger.</notes>"

        reply = Reply(label=label, text=text, ok=True, attempts=1, workspace=workspace)
        self._calls.append(reply)
        return reply
