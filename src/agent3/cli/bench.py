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


def _score_loop(adapter: Agent3LedgerAdapter, runs_root: Path) -> dict:
    """Score what the loop already produced: base run vs the run it chose, per task+mode."""
    rows: list[dict] = []
    for path in sorted(Path(runs_root).glob("*/*/summary.json")):
        try:
            summary = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        tid = summary.get("task_id")
        if not tid:
            continue
        base = None
        for entry in summary.get("base") or []:
            run_dir = entry.get("run_dir")
            if run_dir and Path(run_dir).is_dir():
                base = adapter.score(Path(run_dir), tid)
                break
        for mode, sel in (summary.get("selections") or {}).items():
            run_dir = sel.get("chosen_run_dir")
            got = adapter.score(Path(run_dir), tid) if run_dir else None
            rows.append(
                {
                    "task": tid,
                    "mode": mode,
                    "chosen_label": sel.get("chosen_label"),
                    "chosen_is_base": bool(sel.get("chosen_is_base")),
                    "base": base,
                    "refined": got,
                }
            )
    ok = [r for r in rows if r["base"] is not None and r["refined"] is not None]
    return {
        "rows": rows,
        "base_pass": sum(1 for r in ok if r["base"]["all_pass"]),
        "refined_pass": sum(1 for r in ok if r["refined"]["all_pass"]),
        "n": len(ok),
    }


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
    result["editor_calls"] = len(proposer._calls)
    result["score"] = _score_loop(adapter, adapter.spec.runs_root)
    report = root / "demo.json"
    report.write_text(json.dumps(result, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    score = result["score"]
    print(f"{BRAND} v{__version__} — stage-0 demo")
    print(f"  tasks: {result['done']} done, {result['failed']} failed")
    print(f"  executions: {adapter.execution_count}, editor calls: {len(proposer._calls)}")
    print(
        f"  score: base {score['base_pass']}/{score['n']} → refined {score['refined_pass']}/{score['n']}"
    )
    for row in score["rows"]:
        print(
            f"    {row['task']} [{row['mode']}] base={row['base']['all_pass'] if row['base'] else '—'}"
            f" → {row['chosen_label']}={row['refined']['all_pass'] if row['refined'] else '—'}"
        )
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
    channel = ChannelSpec("openai", model)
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
        "--memory-seed",
        action="append",
        default=None,
        help="file/dir to retain into --memory-bank before the rollouts (repeatable)",
    )
    parser.add_argument(
        "--memory-autosave",
        action="store_true",
        help="save each answer back into --memory-bank (cross-run learning)",
    )
    parser.add_argument(
        "--security", choices=("off", "standard", "strict", "system"), default="standard"
    )
    parser.add_argument(
        "--yes", action="store_true", help="auto-approve actions that need approval"
    )
    parser.add_argument(
        "--full-tools",
        action="store_true",
        help="expose the whole tool surface (web/browser/A2A/...) instead of file+memory only",
    )
    parser.add_argument(
        "--tier", default=None, help="only tasks whose task.json tier matches (e.g. hidden)"
    )
    parser.add_argument(
        "--harness",
        type=Path,
        default=None,
        help="run with this refined harness tree instead of the base harness",
    )
    parser.add_argument(
        "--recursion-limit", type=int, default=64, help="graph step budget per rollout"
    )
    parser.add_argument("--tag", default="base", help="label for this arm (run ids + output)")
    args = parser.parse_args(argv)

    from ..bench.evals import Agent3EvalAdapter
    from ..core.llm import default_model, make_chat_model

    model = args.model or default_model()
    root = args.output.expanduser().resolve()
    for seed_path in args.memory_seed or []:
        _seed_bank(seed_path, args.memory_bank)
    adapter = Agent3EvalAdapter(
        root,
        args.tasks_dir,
        model=make_chat_model(model, temperature=args.temperature),
        memory_bank=args.memory_bank,
        memory_autosave=args.memory_autosave,
        security=args.security,
        approver=_make_approver(args.yes),
        hermetic=not args.full_tools,
        recursion_limit=args.recursion_limit,
    )
    tasks = args.task or adapter.tasks()
    if args.tier:
        tasks = [t for t in tasks if adapter.tier_of(t) == args.tier]
    tag = args.tag or "base"
    rows = []
    for tid in tasks:
        run_id = f"eval-{tag}/{tid}/{tag}1"
        run_dir = adapter.execute(tid, args.harness, run_id)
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
                "llm_calls": meta.get("llm_calls", 0),
                "tool_calls": meta.get("tool_call_spans", 0),
                "prompt_tokens": meta.get("prompt_tokens", 0),
                "completion_tokens": meta.get("completion_tokens", 0),
                "cost_cny": meta.get("cost_cny", 0.0),
                "wall_s": meta.get("wall_s"),
                "stopped_at_budget": bool(meta.get("error")),
                "memory_recall_calls": meta.get("memory_recall_calls", 0),
            }
        )
        print(
            f"  [eval] {tid}: {sc} calls={meta.get('llm_calls', 0)}"
            f" ¥{meta.get('cost_cny', 0.0):.4f}"
            f"{' (budget)' if meta.get('error') else ''}"
        )
    n_pass = sum(1 for r in rows if r["all_pass"])
    summary = {
        "model": model,
        "tag": tag,
        "harness": str(args.harness) if args.harness else None,
        "recursion_limit": args.recursion_limit,
        "tasks": tasks,
        "memory_bank": args.memory_bank,
        "n_pass": n_pass,
        "n_tasks": len(tasks),
        "executor_tokens": adapter.total_usage,
        "totals": {
            "llm_calls": sum(r["llm_calls"] for r in rows),
            "tool_calls": sum(r["tool_calls"] for r in rows),
            "cost_cny": round(sum(r["cost_cny"] for r in rows), 4),
            "wall_s": round(sum(r["wall_s"] or 0.0 for r in rows), 1),
        },
        "rows": rows,
    }
    (root / "eval.json").write_text(
        json.dumps(summary, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    t = summary["totals"]
    print(f"{BRAND} v{__version__} — eval {tag} ({model})")
    print(
        f"  pass: {n_pass}/{len(tasks)}  calls: {t['llm_calls']}  ¥{t['cost_cny']:.4f}"
        f"  tokens: {adapter.total_usage}"
    )
    print(f"  report: {root / 'eval.json'}")
    return 0


def _seed_bank(seed_path: str, bank: str | None) -> None:
    """Retain ``seed_path`` into ``bank`` (no-op without --memory-bank, with a loud note)."""
    if not bank:
        print(f"  [memory] --memory-seed {seed_path} ignored: --memory-bank is not set")
        return
    from ..tools.memory import seed_path as _seed

    for line in _seed(seed_path, bank_id=bank):
        print(f"  [memory] seeded {bank}: {line}")


def cmd_memory_eval(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog=f"{SLUG} memory-eval",
        description=(
            "Memory-recall contrast: same tasks with and without a seeded Hindsight bank "
            "(spends API tokens)."
        ),
    )
    parser.add_argument(
        "--tasks-dir", type=Path, default=config.REPO_ROOT / "evals" / "tasks-memory"
    )
    parser.add_argument(
        "--seed",
        type=Path,
        default=None,
        help="file/dir retained into the bank (default: <tasks-dir>/_seed)",
    )
    parser.add_argument("--bank", default=None, help="bank id (default: agent3-memeval)")
    parser.add_argument("--output", type=Path, default=Path("runs/agent3-memory-eval"))
    parser.add_argument("--model", default=None)
    parser.add_argument(
        "--task", action="append", default=None, help="task id (repeatable); default all"
    )
    parser.add_argument("--temperature", type=float, default=0.2)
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
    bank = args.bank or "agent3-memeval"
    seed = args.seed or (args.tasks_dir / "_seed")
    _seed_bank(str(seed), bank)

    arms: dict[str, dict] = {}
    for arm, arm_bank in (("base", None), ("memory", bank)):
        adapter = Agent3EvalAdapter(
            root / arm,
            args.tasks_dir,
            model=make_chat_model(model, temperature=args.temperature),
            memory_bank=arm_bank,
            security=args.security,
            approver=_make_approver(args.yes),
            hermetic=True,
        )
        tasks = args.task or adapter.tasks()
        rows = []
        for tid in tasks:
            run_dir = adapter.execute(tid, None, f"memory-eval/{arm}/{tid}")
            sc = adapter.score(run_dir, tid) or {}
            meta = json.loads((run_dir / "meta.json").read_text(encoding="utf-8"))
            rows.append(
                {
                    "task": tid,
                    "n_passed": sc.get("n_passed", 0),
                    "n_criteria": sc.get("n_criteria", 0),
                    "all_pass": bool(sc.get("all_pass", False)),
                    "usage": meta.get("usage", {}),
                    "wall_s": meta.get("wall_s"),
                    "memory_recall_calls": meta.get("memory_recall_calls", 0),
                    "memory_context": meta.get("memory_context"),
                }
            )
            print(f"  [memory-eval] {arm}/{tid}: {sc}")
        arms[arm] = {
            "memory_bank": arm_bank,
            "tasks": tasks,
            "n_pass": sum(1 for r in rows if r["all_pass"]),
            "n_tasks": len(rows),
            "tokens": adapter.total_usage,
            "rows": rows,
        }

    summary = {
        "model": model,
        "tasks_dir": str(args.tasks_dir),
        "bank": bank,
        "seed": str(seed),
        "arms": arms,
        "delta": {
            "n_pass": arms["memory"]["n_pass"] - arms["base"]["n_pass"],
            "prompt_tokens": arms["memory"]["tokens"]["prompt_tokens"]
            - arms["base"]["tokens"]["prompt_tokens"],
        },
    }
    (root / "memory-eval.json").write_text(
        json.dumps(summary, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    print(f"{BRAND} v{__version__} — memory-recall contrast ({model})")
    print(f"  base:   {arms['base']['n_pass']}/{arms['base']['n_tasks']} pass")
    print(f"  memory: {arms['memory']['n_pass']}/{arms['memory']['n_tasks']} pass (bank {bank})")
    print(f"  delta:  +{summary['delta']['n_pass']} pass")
    print(f"  report: {root / 'memory-eval.json'}")
    return 0
