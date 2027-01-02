"""Stage-0 demo benchmark: three ledger tasks on the deepagents substrate.

The executor is a real ``deepagents.create_deep_agent`` graph driven by
``ScriptedHarnessModel`` (deterministic, zero API cost).  The harness's
``scripts/summarize.py`` is deliberately buggy in the base tree so a proposal
that fixes it produces a measurable contrast.
"""

from __future__ import annotations

import json
import shutil
import time
from decimal import Decimal
from pathlib import Path
from typing import Any

from harness2.core import tree
from harness2.core.spec import BenchPrompts, BenchSpec, ChannelSpec

from ..core.substrate import DeepAgentsSubstrate, render_trajectory

BASE_SCRIPT = """import csv
import sys
from decimal import Decimal

with open(sys.argv[1]) as source:
    amounts = [Decimal(row['amount']) for row in csv.DictReader(source)]
total = sum((amount for amount in amounts if amount > 0), Decimal(0))
print(f'Total: {total:.2f}')
"""

BASE_PROMPT = (
    "Reconcile the ledger with the helper script.\n\n"
    "RUN: python3 scripts/summarize.py ledger.csv\n\n"
    "Report the printed Total: line as your answer.\n"
)

TASKS: dict[str, str] = {
    "ledger-1": "100.25\n-20.10\n5.00\n",
    "ledger-2": "35.50\n-10.25\n-5.00\n",
    "ledger-3": "42.10\n-7.50\n-0.60\n",
}


def expected_total(ledger_csv: Path) -> Decimal:
    """Sum every signed amount in the task ledger (the ground truth)."""
    import csv

    with Path(ledger_csv).open(encoding="utf-8") as fh:
        return sum((Decimal(r["amount"]) for r in csv.DictReader(fh)), Decimal(0))


class Agent3LedgerAdapter:
    """BenchmarkAdapter for the three-task stage-0 demo."""

    # the harness2 protocol declares ``substrate: SubstrateLike`` (a mutable member, so the
    # check is invariant); the concrete DeepAgentsSubstrate is used directly below
    substrate: Any

    def __init__(
        self,
        root: Path,
        model: Any = None,
        memory_bank: str | None = None,
        security: str = "standard",
        approver: Any = None,
    ):
        self.root = Path(root)
        self.substrate = DeepAgentsSubstrate(
            model=model, memory_bank=memory_bank, security=security, approver=approver
        )
        self.total_usage = {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0}
        channel = ChannelSpec("openai", "local/deterministic")
        self.spec = BenchSpec(
            name="agent3-ledger",
            runs_root=self.root / "runs",
            install_mode="deepagents",
            prompts=BenchPrompts(work="reconcile signed amounts in a transaction ledger"),
            channels={"proposer": channel, "selector": channel},
            leak_globs=("reference_answer.txt",),
        )
        self.execution_count = 0
        self._write_base()
        self._write_sources()

    # -- harness / task material ------------------------------------------------
    def base_harness(self) -> Path:
        return self.root / "base"

    def task_files(self, task_id: str) -> Path:
        return self.root / "sources" / task_id

    def _write_base(self) -> None:
        surface = self.substrate.surface()
        base = dict.fromkeys(surface.always_on, "")
        base["systemprompt.md"] = BASE_PROMPT
        base["scripts/summarize.py"] = BASE_SCRIPT
        tree.write_tree(surface, base, self.base_harness(), stubs=False)

    def _write_sources(self) -> None:
        for task_id, amounts in TASKS.items():
            d = self.task_files(task_id)
            d.mkdir(parents=True, exist_ok=True)
            (d / "ledger.csv").write_text("amount\n" + amounts, encoding="utf-8")

    # -- BenchmarkAdapter protocol ---------------------------------------------
    def tasks(self, split: str = "all") -> list[str]:
        return list(TASKS)

    def domain_of(self, task_id: str) -> str:
        return "ledger"

    def task_prompt(self, task_id: str) -> str:
        return "Sum every signed amount in ledger.csv. Return Total: with two decimal places."

    def validate_tree(self, tree: dict[str, str]) -> None:
        from ..core import plugins as PL

        if "scripts/summarize.py" not in tree:
            raise ValueError(
                "The agent3-ledger benchmark requires scripts/summarize.py in the harness."
            )
        report = PL.validate_plugin_sources(tree)
        if not report.ok:
            raise ValueError("invalid workspace plugin/hooks: " + "; ".join(report.errors))

    def execute(
        self,
        task_id: str,
        harness_dir: Path | None,
        run_id: str,
        *,
        timeout: int | None = None,
    ) -> Path:
        """One rollout: materialise the tree, run a real deepagents agent, record."""
        self.execution_count += 1
        run_dir = self.root / "executions" / run_id
        ws = run_dir / "workspace"
        if ws.exists():
            shutil.rmtree(ws)
        run_dir.mkdir(parents=True, exist_ok=True)

        surface = self.substrate.surface()
        harness_tree = tree.read_tree(surface, harness_dir or self.base_harness())
        tree.write_tree(surface, harness_tree, ws, stubs=True)
        for f in sorted(self.task_files(task_id).iterdir()):
            if f.is_file():
                shutil.copy2(f, ws / f.name)

        from ..infra import trace

        t0 = time.time()
        tok = trace.set_dir(run_dir)  # per-call spans land next to the rollout
        try:
            messages = self.substrate.run_agent(
                ws, self.task_prompt(task_id), timeout=timeout or 120
            )
        finally:
            trace.reset(tok)
        usage = dict(self.substrate.last_usage or {})
        for k in self.total_usage:
            self.total_usage[k] += int(usage.get(k, 0))
        (run_dir / "trajectory.md").write_text(render_trajectory(messages), encoding="utf-8")
        answer = str(messages[-1].content) if messages else ""
        (run_dir / "answer.txt").write_text(answer, encoding="utf-8")
        (run_dir / "meta.json").write_text(
            json.dumps(
                {
                    "task": task_id,
                    "run_id": run_id,
                    "wall_s": round(time.time() - t0, 3),
                    "usage": usage,
                }
            ),
            encoding="utf-8",
        )
        return run_dir

    def delivered(self, run_dir: Path) -> bool:
        return (Path(run_dir) / "answer.txt").is_file()

    def trajectory(self, run_dir: Path, *, obs_trunc: int) -> str:
        return (Path(run_dir) / "trajectory.md").read_text(encoding="utf-8")[:obs_trunc]

    def deliverable_text(self, run_dir: Path) -> str:
        return (Path(run_dir) / "answer.txt").read_text(encoding="utf-8")

    def deliverable_files(self, run_dir: Path) -> dict[str, str]:
        return {"answer.txt": self.deliverable_text(run_dir)}

    def score(self, run_dir: Path, task_id: str) -> dict | None:
        """Deterministic check: is the answer's Total equal to the signed sum?"""
        try:
            answer = self.deliverable_text(run_dir)
            want = expected_total(self.task_files(task_id) / "ledger.csv")
        except OSError:
            return None
        got = None
        for line in answer.splitlines():
            s = line.strip()
            if s.startswith("Total:"):
                try:
                    got = Decimal(s.split(":", 1)[1].strip())
                except Exception:
                    got = None
                break
        passed = got is not None and got == want
        return {"n_passed": int(passed), "n_criteria": 1, "all_pass": passed}
