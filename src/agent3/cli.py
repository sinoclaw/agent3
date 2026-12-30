"""agent³ CLI — stage 0: `agent3 demo` runs the zero-cost end-to-end pipeline."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from harness2.core.schedule import mode_token, run_domain

from . import BRAND, SLUG, __version__
from .bench import Agent3LedgerAdapter
from .proposer import DeterministicProposer


def _cmd_demo(argv: list[str] | None = None) -> int:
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


def _cmd_run(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog=f"{SLUG} run",
        description="Stage-1: real-model harness optimization (spends API tokens).",
    )
    parser.add_argument("--output", type=Path, default=Path("runs/agent3-stage1"))
    parser.add_argument("--model", default=None, help="chat model id (default: AGENT3_MODEL or deepseek-flash)")
    parser.add_argument("--task", action="append", default=None, help="task id (repeatable); default all")
    parser.add_argument("--k", type=int, default=1)
    parser.add_argument("--mode", choices=("parallel", "sequential", "both"), default="parallel")
    parser.add_argument("--temperature", type=float, default=0.2)
    args = parser.parse_args(argv)

    from harness2.core.spec import ChannelSpec

    from .llm import default_model, make_chat_model
    from .proposer_llm import LlmProposer

    model = args.model or default_model()
    root = args.output.expanduser().resolve()
    chat = make_chat_model(model, temperature=args.temperature)
    adapter = Agent3LedgerAdapter(root, model=chat)
    channel = ChannelSpec("claude_cli", model)
    proposer = LlmProposer(
        channel, temperature=args.temperature, audit_dir=root / "proposer_audit"
    )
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
    (root / "stage1.json").write_text(json.dumps(summary, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"{BRAND} v{__version__} — stage-1 run ({model})")
    print(f"  tasks: {result['done']} done, {result['failed']} failed; executions: {adapter.execution_count}")
    print(f"  executor tokens: {adapter.total_usage}")
    print(f"  proposer tokens: {summary['proposer_tokens']} (~¥{proposer.cost_cny})")
    print(f"  report: {root / 'stage1.json'}")
    return int(result["failed"] > 0)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog=SLUG, description=f"{BRAND} — Harness² × deepagents")
    parser.add_argument("--version", action="version", version=f"{SLUG} {__version__}")
    sub = parser.add_subparsers(dest="command")
    sub.add_parser("demo", help="zero-cost stage-0 pipeline")
    sub.add_parser("run", help="stage-1 real-model harness optimization")
    ns, rest = parser.parse_known_args(argv)
    if ns.command == "demo":
        return _cmd_demo(rest)
    if ns.command == "run":
        return _cmd_run(rest)
    parser.print_help()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
