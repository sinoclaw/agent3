"""`agent3 demo|run|eval` — the Harness² benchmark pipeline commands."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from harness2.core.schedule import mode_token, run_domain

from .. import BRAND, SLUG, __version__
from ..bench.bench import Agent3LedgerAdapter
from ..bench.proposer import DeterministicProposer
from ..infra import config
from .common import make_approver as _make_approver


def cmd_demo(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog=f"{SLUG} demo",
        description="Run the zero-cost stage-0 pipeline: deterministic proposer + scripted deepagents model.",
    )
    parser.add_argument("--output", type=Path, default=Path("runs/agent3-demo"))
    parser.add_argument("--k", type=int, default=1)
    parser.add_argument("--mode", choices=("parallel", "sequential", "both"), default="both")
    args = parser.parse_args(argv)
    if args.k < 1:
        parser.error("--k must be positive")

    root = args.output.expanduser().resolve()
    adapter = Agent3LedgerAdapter(root)
    proposer = DeterministicProposer(adapter.spec.channels["proposer"])
    modes = ("agg", "seq") if args.mode == "both" else (mode_token(args.mode),)

    result = run_domain(
        "ledger",
        adapter.tasks(),
        args.k,
        adapter=adapter,
        prop=proposer,
        runs_root=adapter.spec.runs_root,
        library_root=root / "library" / f"k{args.k}",
        modes=modes,
    )
    result["execution_count"] = adapter.execution_count
    result["editor_calls"] = len(proposer._calls)  # noqa: SLF001
    report = root / "demo.json"
    report.write_text(json.dumps(result, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    print(f"{BRAND} v{__version__} — stage-0 demo")
    print(f"  tasks: {result['done']} done, {result['failed']} failed")
    print(f"  executions: {adapter.execution_count}, editor calls: {len(proposer._calls)}")  # noqa: SLF001
    print(f"  report: {report}")
    return int(result["failed"] > 0)


def cmd_run(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog=f"{SLUG} run",
        description="Stage-1: real-model harness optimization (spends API tokens).",
    )
    parser.add_argument("--output", type=Path, default=Path("runs/agent3-stage1"))
    parser.add_argument(
        "--model", default=None, help="chat model id (default: AGENT3_MODEL or deepseek-flash)"
    )
    parser.add_argument(
        "--task", action="append", default=None, help="task id (repeatable); default all"
    )
    parser.add_argument("--k", type=int, default=1)
    parser.add_argument("--mode", choices=("parallel", "sequential", "both"), default="parallel")
    parser.add_argument("--temperature", type=float, default=0.2)
    parser.add_argument(
        "--memory-bank", default=None, help="Hindsight bank id (adds memory recall/save tools)"
    )
    parser.add_argument(
        "--security", choices=("off", "standard", "strict", "system"), default="standard"
    )
    parser.add_argument(
        "--yes", action="store_true", help="auto-approve actions that need approval"
    )
    args = parser.parse_args(argv)

    from harness2.core.spec import ChannelSpec

    from ..bench.proposer_llm import LlmProposer
    from ..core.llm import default_model, make_chat_model

    model = args.model or default_model()
    root = args.output.expanduser().resolve()
    chat = make_chat_model(model, temperature=args.temperature)
    adapter = Agent3LedgerAdapter(
        root,
        model=chat,
        memory_bank=args.memory_bank,
        security=args.security,
        approver=_make_approver(args.yes),
    )
    channel = ChannelSpec("claude_cli", model)
    proposer = LlmProposer(channel, temperature=args.temperature, audit_dir=root / "proposer_audit")
    tasks = args.task or adapter.tasks()
    modes = ("agg", "seq") if args.mode == "both" else (mode_token(args.mode),)

    result = run_domain(
        "ledger",
        tasks,
        args.k,
        adapter=adapter,
        prop=proposer,
        runs_root=adapter.spec.runs_root,
        library_root=root / "library" / f"k{args.k}",
        modes=modes,
    )
    summary = {
        "model": model,
        "tasks": tasks,
        "k": args.k,
        "mode": args.mode,
        "done": result["done"],
        "failed": result["failed"],
        "executions": adapter.execution_count,
        "executor_tokens": adapter.total_usage,
        "proposer_tokens": {
            "prompt_tokens": proposer.prompt_tokens,
            "completion_tokens": proposer.completion_tokens,
        },
        "proposer_cost_cny": proposer.cost_cny,
    }
    (root / "stage1.json").write_text(
        json.dumps(summary, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    print(f"{BRAND} v{__version__} — stage-1 run ({model})")
    print(
        f"  tasks: {result['done']} done, {result['failed']} failed; executions: {adapter.execution_count}"
    )
    print(f"  executor tokens: {adapter.total_usage}")
    print(f"  proposer tokens: {summary['proposer_tokens']} (~¥{proposer.cost_cny})")
    print(f"  report: {root / 'stage1.json'}")
    return int(result["failed"] > 0)


def cmd_eval(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog=f"{SLUG} eval",
        description="Stage-2 eval v1: base-harness rollouts on the small auto-graded task set.",
    )
    parser.add_argument("--tasks-dir", type=Path, default=config.REPO_ROOT / "evals" / "tasks")
    parser.add_argument("--output", type=Path, default=Path("runs/agent3-eval-base"))
    parser.add_argument("--model", default=None)
    parser.add_argument(
        "--task", action="append", default=None, help="task id (repeatable); default all"
    )
    parser.add_argument("--temperature", type=float, default=0.2)
    parser.add_argument(
        "--memory-bank", default=None, help="Hindsight bank id (adds memory recall/save tools)"
    )
    parser.add_argument(
        "--security", choices=("off", "standard", "strict", "system"), default="standard"
    )
    parser.add_argument(
        "--yes", action="store_true", help="auto-approve actions that need approval"
    )
    args = parser.parse_args(argv)

    from ..bench.evals import Agent3EvalAdapter
    from ..core.llm import default_model, make_chat_model

    model = args.model or default_model()
    root = args.output.expanduser().resolve()
    adapter = Agent3EvalAdapter(
        root,
        args.tasks_dir,
        model=make_chat_model(model, temperature=args.temperature),
        memory_bank=args.memory_bank,
        security=args.security,
        approver=_make_approver(args.yes),
    )
    tasks = args.task or adapter.tasks()
    rows = []
    for tid in tasks:
        run_id = f"eval-base/{tid}/base1"
        run_dir = adapter.execute(tid, None, run_id)
        sc = adapter.score(run_dir, tid) or {}
        meta = json.loads((run_dir / "meta.json").read_text(encoding="utf-8"))
        rows.append(
            {
                "task": tid,
                "domain": adapter.domain_of(tid),
                "n_passed": sc.get("n_passed", 0),
                "n_criteria": sc.get("n_criteria", 0),
                "all_pass": bool(sc.get("all_pass", False)),
                "usage": meta.get("usage", {}),
                "wall_s": meta.get("wall_s"),
            }
        )
        print(f"  [eval] {tid}: {sc}")
    n_pass = sum(1 for r in rows if r["all_pass"])
    summary = {
        "model": model,
        "tasks": tasks,
        "n_pass": n_pass,
        "n_tasks": len(tasks),
        "executor_tokens": adapter.total_usage,
        "rows": rows,
    }
    (root / "eval.json").write_text(
        json.dumps(summary, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    print(f"{BRAND} v{__version__} — eval base ({model})")
    print(f"  pass: {n_pass}/{len(tasks)}  tokens: {adapter.total_usage}")
    print(f"  report: {root / 'eval.json'}")
    return 0
