"""agent³ CLI — stage 0: `agent3 demo` runs the zero-cost end-to-end pipeline."""

from __future__ import annotations

import argparse
import json
import shutil
import sys
import time
from pathlib import Path

from harness2.core.schedule import mode_token, run_domain

from . import BRAND, SLUG, __version__
from .bench import Agent3LedgerAdapter
from .proposer import DeterministicProposer


def _make_approver(auto_yes: bool):
    """Approver callback for the security layer: --yes approves all, TTY prompts, else deny."""
    if auto_yes:
        return lambda tool, args, reason: True

    def _ask(tool: str, args: dict, reason: str) -> bool:
        if not sys.stdin.isatty():
            return False
        try:
            ans = input(f"[agent3 security] allow {tool} {str(args)[:200]} ? ({reason}) [y/N] ")
        except EOFError:
            return False
        return ans.strip().lower() in ("y", "yes")

    return _ask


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
    parser.add_argument("--memory-bank", default=None, help="Hindsight bank id (adds memory recall/save tools)")
    parser.add_argument("--security", choices=("off", "standard", "strict"), default="off")
    parser.add_argument("--yes", action="store_true", help="auto-approve actions that need approval")
    args = parser.parse_args(argv)

    from harness2.core.spec import ChannelSpec

    from .llm import default_model, make_chat_model
    from .proposer_llm import LlmProposer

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


def _cmd_eval(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog=f"{SLUG} eval",
        description="Stage-2 eval v1: base-harness rollouts on the small auto-graded task set.",
    )
    parser.add_argument("--tasks-dir", type=Path, default=Path(__file__).resolve().parents[2] / "evals" / "tasks")
    parser.add_argument("--output", type=Path, default=Path("runs/agent3-eval-base"))
    parser.add_argument("--model", default=None)
    parser.add_argument("--task", action="append", default=None, help="task id (repeatable); default all")
    parser.add_argument("--temperature", type=float, default=0.2)
    parser.add_argument("--memory-bank", default=None, help="Hindsight bank id (adds memory recall/save tools)")
    parser.add_argument("--security", choices=("off", "standard", "strict"), default="off")
    parser.add_argument("--yes", action="store_true", help="auto-approve actions that need approval")
    args = parser.parse_args(argv)

    from .evals import Agent3EvalAdapter
    from .llm import default_model, make_chat_model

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
    (root / "eval.json").write_text(json.dumps(summary, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"{BRAND} v{__version__} — eval base ({model})")
    print(f"  pass: {n_pass}/{len(tasks)}  tokens: {adapter.total_usage}")
    print(f"  report: {root / 'eval.json'}")
    return 0


def _cmd_memory(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog=f"{SLUG} memory", description="Query/save Hindsight long-term memory.")
    parser.add_argument("action", choices=("recall", "save", "reflect"))
    parser.add_argument("text")
    parser.add_argument("--bank", default=None)
    parser.add_argument("--url", default=None)
    args = parser.parse_args(argv)
    from . import memory

    if args.action == "recall":
        print(memory.recall_text(args.text, bank_id=args.bank, url=args.url))
    elif args.action == "save":
        print(memory.retain_text(args.text, bank_id=args.bank, url=args.url))
    else:
        print(memory.reflect_text(args.text, bank_id=args.bank, url=args.url))
    return 0


def _cmd_ask(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog=f"{SLUG} ask",
        description="One-shot agent run: deepagents + optional harness tree + Hindsight memory.",
    )
    parser.add_argument("prompt")
    parser.add_argument("--output", type=Path, default=Path("runs/ask"))
    parser.add_argument("--workspace", type=Path, default=None)
    parser.add_argument("--harness", type=Path, default=None, help="harness tree to copy into the workspace")
    parser.add_argument("--model", default=None)
    parser.add_argument("--memory-bank", default=None)
    parser.add_argument("--no-prefetch", action="store_true", help="do not inject recalled memories into the prompt")
    parser.add_argument("--save-memory", action="store_true", help="retain a summary of this run to memory")
    parser.add_argument("--security", choices=("off", "standard", "strict"), default="standard")
    parser.add_argument("--yes", action="store_true", help="auto-approve actions that need approval")
    parser.add_argument("--temperature", type=float, default=0.2)
    args = parser.parse_args(argv)

    from .evals import BASE_PROMPT
    from .llm import cost_cny, default_model, make_chat_model
    from .substrate import DeepAgentsSubstrate, render_trajectory

    model = args.model or default_model()
    run_dir = args.output.expanduser().resolve() / time.strftime("%Y%m%d-%H%M%S")
    ws = args.workspace.expanduser().resolve() if args.workspace else run_dir / "workspace"
    ws.mkdir(parents=True, exist_ok=True)
    if args.harness:
        shutil.copytree(args.harness, ws, dirs_exist_ok=True)
    elif not (ws / "systemprompt.md").exists():
        (ws / "systemprompt.md").write_text(BASE_PROMPT, encoding="utf-8")

    sub = DeepAgentsSubstrate(
        model=make_chat_model(model, temperature=args.temperature),
        memory_bank=args.memory_bank,
        memory_prefetch=not args.no_prefetch,
        memory_autosave=args.save_memory,
        security=args.security,
        approver=_make_approver(args.yes),
    )
    t0 = time.time()
    messages = sub.run_agent(ws, args.prompt)
    answer = str(messages[-1].content) if messages else ""
    (run_dir / "trajectory.md").write_text(render_trajectory(messages), encoding="utf-8")
    (run_dir / "answer.txt").write_text(answer, encoding="utf-8")
    usage = dict(sub.last_usage)
    meta = {
        "model": model,
        "prompt": args.prompt,
        "memory_bank": args.memory_bank,
        "memory_prefetch": not args.no_prefetch,
        "memory_autosave": args.save_memory,
        "security": args.security,
        "security_events": list(getattr(sub.last_policy, "events", []) or []),
        "usage": usage,
        "cost_cny": cost_cny(model, usage.get("prompt_tokens", 0), usage.get("completion_tokens", 0)),
        "wall_s": round(time.time() - t0, 1),
        "workspace": str(ws),
    }
    (run_dir / "meta.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(answer)
    print(
        f"\n[{SLUG}] model={model} tokens={usage.get('total_tokens')} (~¥{meta['cost_cny']})"
        f" wall={meta['wall_s']}s run={run_dir}"
    )
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog=SLUG, description=f"{BRAND} — Harness² × deepagents")
    parser.add_argument("--version", action="version", version=f"{SLUG} {__version__}")
    sub = parser.add_subparsers(dest="command")
    sub.add_parser("demo", help="zero-cost stage-0 pipeline")
    sub.add_parser("run", help="stage-1 real-model harness optimization")
    sub.add_parser("eval", help="stage-2 eval v1: base rollouts on the auto-graded task set")
    sub.add_parser("memory", help="query/save Hindsight long-term memory")
    sub.add_parser("ask", help="one-shot agent run (deepagents + harness + memory)")
    ns, rest = parser.parse_known_args(argv)
    if ns.command == "demo":
        return _cmd_demo(rest)
    if ns.command == "run":
        return _cmd_run(rest)
    if ns.command == "eval":
        return _cmd_eval(rest)
    if ns.command == "memory":
        return _cmd_memory(rest)
    if ns.command == "ask":
        return _cmd_ask(rest)
    parser.print_help()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
