"""`agent3 demo|run|eval` — the Harness² benchmark pipeline commands."""

from __future__ import annotations

import argparse
import json
import math
import tempfile
from pathlib import Path

from harness2.core.schedule import mode_token, run_domain

from .. import BRAND, SLUG, __version__
from ..bench.bench import Agent3LedgerAdapter
from ..bench.proposer import DeterministicProposer
from ..infra import config, ledger
from .common import make_approver as _make_approver


def _dirty_note(manifest: dict) -> str:
    """One line saying the checkout had uncommitted changes when the report was written."""
    if not manifest or not manifest.get("dirty"):
        return ""
    return (
        "  ! code checkout was dirty (uncommitted changes): this report is not reproducible"
        " from the commit alone"
    )


def _repeat_abort_reason(run: dict) -> str:
    """Return a reason when every candidate in a sweep failed its promote gate."""
    rows = run.get("rows") or []
    gates = [
        row.get("promote_gate")
        for row in rows
        if isinstance(row.get("promote_gate"), dict)
    ]
    if not gates:
        return ""
    failed = [gate for gate in gates if not gate.get("ok")]
    if len(failed) != len(gates):
        return ""
    errors = sorted(
        {str(err) for gate in failed for err in (gate.get("errors") or []) if str(err)}
    )
    detail = "; ".join(errors)[:300] or "no promote_gate details"
    return f"all {len(gates)} candidate(s) failed promote_gate: {detail}"


def _promote_preview(
    surface: object, base_dir: Path | None, chosen_dir: Path, target: Path
) -> dict | None:
    """Dry-run the real `agent3 harness promote` of a chosen tree into ``target``.

    Reports the plan (per-file action + conflicts) and the prompt-check result on the
    *staged* tree, so an optimize run ends saying whether its winner can actually be
    promoted — the loop used to stop at a score, and the gate only spoke up later.
    """
    from ..core import promote as promote_mod
    from ..core import prompt_check

    if base_dir is None or not (base_dir.is_dir() and chosen_dir.is_dir() and target.is_dir()):
        return None
    plan = promote_mod.build_plan(surface, base_dir, chosen_dir, target)  # type: ignore[arg-type]
    actions = {f.rel: f.action for f in plan.files if f.action in promote_mod.WRITE_ACTIONS}
    out: dict = {
        "target": str(target),
        "actions": actions,
        "conflicts": [f.rel for f in plan.conflicts],
    }
    if plan.conflicts:
        out["ok"] = False
        out["errors"] = [f"conflict: {f.rel}" for f in plan.conflicts][:5]
        return out
    with tempfile.TemporaryDirectory(prefix="agent3-promote-") as tmp:
        staging = Path(tmp) / "staged"
        promote_mod.stage(plan, staging)
        rep = prompt_check.check_paths([staging])
    out["ok"] = rep.ok
    out["errors"] = list(rep.errors)[:5]
    return out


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
        selector_prop=proposer,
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
            "cache_read_tokens": _proposer_cache_read(proposer),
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
        "--base-harness",
        type=Path,
        default=None,
        help=(
            "seed the baseline tree from this harness dir (e.g. self/) instead of the 4-line "
            "eval prompt — edits then start from what the agent really runs"
        ),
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
        base_harness_dir=args.base_harness,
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
        "manifest": ledger.run_manifest(
            model=model,
            harness=str(args.harness) if args.harness else None,
            base_harness=str(args.base_harness) if args.base_harness else None,
            tasks_dir=str(args.tasks_dir),
            security=args.security,
        ),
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
    note = _dirty_note(summary["manifest"])
    if note:
        print(note)
    print(f"  report: {root / 'eval.json'}")
    return 0


def _selection_records(runs_root: Path) -> list[tuple[str, Path, list[str], dict]]:
    """(task, work dir, base run dirs, selection record) for every mode a run wrote."""
    out: list[tuple[str, Path, list[str], dict]] = []
    for path in sorted(Path(runs_root).glob("*/*/summary.json")):
        try:
            summary = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        tid = summary.get("task_id")
        if not tid:
            continue
        bases = [str(e["run_dir"]) for e in summary.get("base") or [] if e.get("run_dir")]
        out.extend(
            (str(tid), path.parent, bases, sel)
            for sel in (summary.get("selections") or {}).values()
            if isinstance(sel, dict) and sel.get("task_id")
        )
    return out


def _exec_figures(run_dir: str | Path | None) -> dict:
    """Efficiency columns of one rollout, read from the adapter's meta.json."""
    if not run_dir or not (Path(run_dir) / "meta.json").is_file():
        return {}
    try:
        meta = json.loads((Path(run_dir) / "meta.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return {
        "llm_calls": meta.get("llm_calls", 0),
        "tool_calls": meta.get("tool_call_spans", 0),
        "prompt_tokens": meta.get("prompt_tokens", 0),
        "cache_read_tokens": meta.get("cache_read_tokens", 0),
        "cost_cny": meta.get("cost_cny", 0.0),
        "wall_s": meta.get("wall_s"),
        "budget_stop": bool(meta.get("error")),
    }


def _proposer_cache_read(proposer: object) -> int:
    """Cached input tokens of a proposer (0 for the plain/fake ones that do not report them)."""
    return int(getattr(proposer, "cache_read_tokens", 0) or 0)


def _pct_of(part: int | float, whole: int | float) -> str:
    """Share of cache-read input tokens, e.g. ``62%`` (``n/a`` when nothing was measured)."""
    if not whole:
        return "n/a"
    return f"{100.0 * float(part or 0) / float(whole):.0f}%"


def _sum_execution_tokens(executions_root: Path) -> dict[str, int]:
    """Executor tokens over every rollout, summed from the per-call spans in ``meta.json``.

    ``substrate.last_usage`` is derived from the message list, which compaction can trim, so it
    under-counts a long rollout; the spans are what was actually sent and billed.  The same
    source feeds ``meta.json``'s ``cost_cny``, so the printed cache-hit share stays a real ratio.
    """
    out = {"prompt_tokens": 0, "completion_tokens": 0, "cache_read_tokens": 0, "total_tokens": 0}
    for meta in sorted(Path(executions_root).glob("**/meta.json")):
        try:
            doc = json.loads(meta.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        for key in ("prompt_tokens", "completion_tokens", "cache_read_tokens"):
            out[key] += int(doc.get(key) or 0)
    out["total_tokens"] = out["prompt_tokens"] + out["completion_tokens"]
    return out


def _sum_execution_cache_read(executions_root: Path) -> int:
    """Cached input tokens over every rollout's meta.json."""
    total = 0
    for meta in sorted(Path(executions_root).glob("**/meta.json")):
        try:
            total += int(json.loads(meta.read_text(encoding="utf-8")).get("cache_read_tokens") or 0)
        except (OSError, ValueError, TypeError):
            continue
    return total


def _sum_execution_cost(executions_root: Path) -> float:
    """Total executor spend over every rollout the run wrote."""
    total = 0.0
    for meta in sorted(Path(executions_root).glob("**/meta.json")):
        try:
            total += float(json.loads(meta.read_text(encoding="utf-8")).get("cost_cny") or 0.0)
        except (OSError, ValueError):
            continue
    return round(total, 4)


def _optimize_once(
    args: argparse.Namespace, *, model: str, proposer_model: str, root: Path
) -> dict:
    """One full optimize sweep into ``root``; prints its report and returns the summary."""
    from harness2.core import judge, report
    from harness2.core import tree as htree
    from harness2.core.spec import ChannelSpec

    from ..bench.evals import Agent3EvalAdapter
    from ..bench.proposer_llm import LlmProposer
    from ..core.llm import make_chat_model

    adapter = Agent3EvalAdapter(
        root,
        args.tasks_dir,
        model=make_chat_model(model, temperature=args.temperature),
        memory_bank=args.memory_bank,
        memory_autosave=args.memory_autosave,
        security=args.security,
        approver=_make_approver(args.yes),
        hermetic=True,
        recursion_limit=args.recursion_limit,
        base_harness_dir=args.base_harness,
    )
    tasks = args.task or adapter.tasks()
    if args.tier:
        tasks = [t for t in tasks if adapter.tier_of(t) == args.tier]
    if args.max_tasks:
        tasks = tasks[: args.max_tasks]
    proposer = LlmProposer(
        ChannelSpec("openai", proposer_model),
        temperature=args.temperature,
        recursion_limit=args.proposer_recursion_limit,
        audit_dir=root / "proposer_audit",
    )
    modes = ("agg", "seq") if args.mode == "both" else (mode_token(args.mode),)

    result = run_domain(
        args.tier or "eval",
        tasks,
        args.k,
        adapter=adapter,
        prop=proposer,
        # the selector channel is the same in-process model: a bare harness2 Proposer would
        # have no runner and fail on the post-adoption `experience.*` session
        selector_prop=proposer,
        runs_root=adapter.spec.runs_root,
        library_root=root / "library" / f"k{args.k}",
        modes=modes,
    )

    records = _selection_records(adapter.spec.runs_root)
    scored = judge.judge_selections(adapter, [sel for *_rest, sel in records])
    graded = {(s.task_id, s.mode, s.label): s for s in scored}
    surface = adapter.substrate.surface()
    base_tree = htree.read_tree(surface, adapter.base_harness())
    rows = []
    for tid, work_dir, bases, sel in records:
        mode = str(sel.get("mode") or "")
        label = str(sel.get("chosen_label") or "")
        s = graded.get((tid, mode, label))
        base_dir = bases[0] if bases else None
        hdir = work_dir / "harnesses" / label
        chosen_tree = bool(label) and hdir.is_dir()
        changed = (
            htree.diff_summary(surface, base_tree, htree.read_tree(surface, hdir))
            if chosen_tree
            else {}
        )
        promote_gate = (
            _promote_preview(
                surface,
                adapter.base_harness(),
                hdir,
                config.REPO_ROOT / "self",
            )
            if chosen_tree
            else None
        )
        rows.append(
            {
                "task": tid,
                "mode": mode,
                "chosen_label": label,
                "chosen_is_base": bool(sel.get("chosen_is_base")),
                "why": str(sel.get("why") or "")[:400],
                "base": {
                    "score": adapter.score(Path(base_dir), tid) if base_dir else None,
                    **_exec_figures(base_dir),
                },
                "chosen": {
                    "score": (
                        {
                            "n_passed": s.n_passed,
                            "n_criteria": s.n_criteria,
                            "all_pass": s.all_pass,
                        }
                        if s is not None and s.graded
                        else None
                    ),
                    **_exec_figures(sel.get("chosen_run_dir")),
                },
                "harness_change": {
                    "added": changed.get("added", []),
                    "removed": changed.get("removed", []),
                    "modified": changed.get("modified", []),
                    "always_on_char_delta": changed.get("always_on_char_delta", 0),
                }
                if changed
                else None,
                "promote_gate": promote_gate,
            }
        )

    score_rows = report.summarise(scored)
    gate_failed = [
        row for row in rows if (row.get("promote_gate") or {}).get("ok") is False
    ]
    scores = []
    for row in rows:
        for side in ("base", "chosen"):
            score = (row.get(side) or {}).get("score")
            if score is not None:
                scores.append(bool(score.get("all_pass")))
    summary = {
        "model": model,
        "proposer_model": proposer_model,
        "tasks": tasks,
        "tier": args.tier,
        "k": args.k,
        "modes": list(modes),
        "done": result["done"],
        "failed": result["failed"],
        "executions": adapter.execution_count,
        "executor_tokens": _sum_execution_tokens(root / "executions"),
        "executor_cost_cny": _sum_execution_cost(root / "executions"),
        "executor_cache_read": _sum_execution_cache_read(root / "executions"),
        "proposer_tokens": {
            "prompt_tokens": proposer.prompt_tokens,
            "completion_tokens": proposer.completion_tokens,
            "cache_read_tokens": _proposer_cache_read(proposer),
        },
        "proposer_cost_cny": proposer.cost_cny,
        "total_cost_cny": round(
            round(_sum_execution_cost(root / "executions"), 4) + proposer.cost_cny, 4
        ),
        "proposer_sessions": proposer.session_log,
        "manifest": ledger.run_manifest(
            model=model,
            proposer_model=proposer_model,
            tasks_dir=str(args.tasks_dir),
            base_harness=str(args.base_harness) if args.base_harness else None,
            tier=args.tier,
            k=args.k,
            security=args.security,
        ),
        "report": [s.__dict__ for s in score_rows],
        "rows": rows,
        "promotable": not gate_failed,
        "gate_failures": len(gate_failed),
        "score_saturated": bool(scores) and all(scores),
    }
    (root / "optimize.json").write_text(
        json.dumps(summary, indent=2, ensure_ascii=False, default=str) + "\n", encoding="utf-8"
    )
    spend = round(summary["executor_cost_cny"] + proposer.cost_cny, 4)
    print(f"{BRAND} v{__version__} — stage-3 optimize ({model}, proposer {proposer_model})")
    print(
        f"  tasks: {summary['done']} done, {summary['failed']} failed; "
        f"executions: {adapter.execution_count}"
    )
    if score_rows:
        print(report.render(score_rows, bench=adapter.spec.name))
    if summary["score_saturated"]:
        print(
            "  ! score axis saturated (base and chosen all pass): only efficiency metrics"
            " separate them; repeated llm_calls need enough samples to resolve variance"
        )
    for row in rows:
        b, c = row["base"]["score"], row["chosen"]["score"]
        print(
            f"  {row['task']} [{row['mode']}] base={_fmt(b)} calls={row['base'].get('llm_calls')}"
            f" → {row['chosen_label']}={_fmt(c)} calls={row['chosen'].get('llm_calls')}"
            f"{' (kept base)' if row['chosen_is_base'] else ''}"
        )
        gate = row.get("promote_gate")
        if gate and not gate.get("ok"):
            print(
                f"    ! {row['chosen_label']} fails the promote gate: "
                f"{'; '.join(gate.get('errors') or [])[:300]}"
            )
    print(
        f"  spend: executor ¥{summary['executor_cost_cny']:.4f}"
        f" + proposer ¥{proposer.cost_cny:.4f} = ¥{spend:.4f}"
        f" (cache-hit input: executor {_pct_of(summary['executor_cache_read'], summary['executor_tokens'].get('prompt_tokens', 0))}"
        f", proposer {_pct_of(_proposer_cache_read(proposer), proposer.prompt_tokens)})"
    )
    if proposer.session_log:
        calls = [s["llm_calls"] for s in proposer.session_log]
        biggest = max(proposer.session_log, key=lambda s: s["cost_cny"])
        print(
            f"  proposer sessions: {len(calls)} · llm calls {sum(calls)} (max {max(calls)})"
            f" · costliest ¥{biggest['cost_cny']:.4f} in {biggest['llm_calls']} calls"
            f" — {biggest['head']}"
        )
    note = _dirty_note(summary["manifest"])
    if note:
        print(note)
    print(f"  report: {root / 'optimize.json'}")
    return summary


def _mean_sd(values: list[float]) -> tuple[float, float]:
    """Mean and population standard deviation (0.0 for an empty/single sample)."""
    if not values:
        return 0.0, 0.0
    mean = sum(values) / len(values)
    var = sum((v - mean) ** 2 for v in values) / len(values)
    return mean, var**0.5


def _sign_test_p(wins: int, losses: int) -> float:
    """Two-sided exact sign-test p-value over the decisive runs (ties already dropped)."""
    n = wins + losses
    if n == 0:
        return 1.0
    tail = sum(math.comb(n, k) for k in range(0, min(wins, losses) + 1)) / 2**n
    return min(1.0, 2 * tail)


def _summarize_repeats(runs: list[dict]) -> dict:
    """Per-task call counts across repeated sweeps: mean±sd, pass count, sign test."""
    per_task: dict[str, dict] = {}
    for run in runs:
        for row in run.get("rows") or []:
            tid = str(row["task"])
            entry = per_task.setdefault(tid, {"base_calls": [], "chosen_calls": [], "pass": 0})
            entry["base_calls"].append(row["base"].get("llm_calls"))
            entry["chosen_calls"].append(row["chosen"].get("llm_calls"))
            entry["pass"] += int(bool((row["chosen"].get("score") or {}).get("all_pass")))
    tasks: dict[str, dict] = {}
    for tid, entry in per_task.items():
        base = [c for c in entry["base_calls"] if isinstance(c, int | float)]
        chosen = [c for c in entry["chosen_calls"] if isinstance(c, int | float)]
        pairs = [
            (b, c)
            for b, c in zip(entry["base_calls"], entry["chosen_calls"], strict=False)
            if isinstance(b, int | float) and isinstance(c, int | float)
        ]
        wins = sum(1 for b, c in pairs if c < b)
        losses = sum(1 for b, c in pairs if c > b)
        base_mean, base_sd = _mean_sd([float(b) for b in base])
        chosen_mean, chosen_sd = _mean_sd([float(c) for c in chosen])
        tasks[tid] = {
            "runs": len(pairs),
            "base_calls": entry["base_calls"],
            "chosen_calls": entry["chosen_calls"],
            "base_mean": round(base_mean, 2),
            "base_sd": round(base_sd, 2),
            "chosen_mean": round(chosen_mean, 2),
            "chosen_sd": round(chosen_sd, 2),
            "wins": wins,
            "ties": len(pairs) - wins - losses,
            "losses": losses,
            "sign_p": round(_sign_test_p(wins, losses), 4),
            "pass_runs": entry["pass"],
        }
    executor = sum(float(r.get("executor_cost_cny") or 0) for r in runs)
    proposer = sum(float(r.get("proposer_cost_cny") or 0) for r in runs)
    return {
        "n": len(runs),
        "tasks": sorted(tasks),
        "per_task": tasks,
        "spend_cny": {
            "executor": round(executor, 4),
            "proposer": round(proposer, 4),
            "total": round(executor + proposer, 4),
        },
        "failed_runs": sum(int(bool(r.get("failed"))) for r in runs),
    }


def _print_repeats(agg: dict, root: Path) -> None:
    print(f"\n{BRAND} — optimize repeat ×{agg['n']} (llm calls per task, chosen vs base)")
    for tid in agg["tasks"]:
        t = agg["per_task"][tid]
        print(
            f"  {tid}: base {t['base_mean']:.1f}±{t['base_sd']:.1f} → "
            f"chosen {t['chosen_mean']:.1f}±{t['chosen_sd']:.1f}"
            f" · wins {t['wins']}/{t['runs']} (ties {t['ties']}, losses {t['losses']},"
            f" sign p={t['sign_p']}) · pass {t['pass_runs']}/{t['runs']}"
        )
    spend = agg["spend_cny"]
    print(
        f"  spend: executor ¥{spend['executor']:.4f} + proposer ¥{spend['proposer']:.4f}"
        f" = ¥{spend['total']:.4f}"
    )
    print(f"  report: {root / 'repeat.json'}")


def cmd_optimize(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog=f"{SLUG} optimize",
        description=(
            "Stage-3: the Harness² closed loop over the auto-graded eval set — base rollout, "
            "propose → edit → execute → select per task, then judge what was chosen "
            "(spends API tokens for both the executor and the proposer)."
        ),
    )
    parser.add_argument("--tasks-dir", type=Path, default=config.REPO_ROOT / "evals" / "tasks")
    parser.add_argument("--output", type=Path, default=Path("runs/agent3-optimize"))
    parser.add_argument(
        "--model", default=None, help="executor chat model (default: default_model)"
    )
    parser.add_argument(
        "--proposer-model", default=None, help="proposer chat model (default: same as --model)"
    )
    parser.add_argument(
        "--task", action="append", default=None, help="task id (repeatable); default all"
    )
    parser.add_argument("--tier", default=None, help="only tasks whose task.json tier matches")
    parser.add_argument("--k", type=int, default=1)
    parser.add_argument("--mode", choices=("parallel", "sequential", "both"), default="parallel")
    parser.add_argument("--temperature", type=float, default=0.2)
    parser.add_argument("--recursion-limit", type=int, default=64, help="rollout step budget")
    parser.add_argument(
        "--proposer-recursion-limit",
        type=int,
        default=80,
        help=(
            "proposer session step budget (40 was tried: the compose and experience sessions on "
            "the bigger hidden tasks hit GraphRecursionError; 80 is safe)"
        ),
    )
    parser.add_argument(
        "--repeat",
        type=int,
        default=1,
        help=(
            "run the whole sweep N times (each into <output>/repeat-r<i>) and report per-task "
            "mean±sd, wins and an exact sign test — one sample cannot resolve a small harness "
            "edit because the run-to-run spread is as large as the effect"
        ),
    )
    parser.add_argument("--max-tasks", type=int, default=None)
    parser.add_argument(
        "--base-harness",
        type=Path,
        default=None,
        help=(
            "seed the baseline tree from this harness dir (default: self/); base -> chosen "
            "then describes the real prompt, so harness promote merges into "
            "self/systemprompt.md instead of reporting a conflict"
        ),
    )
    parser.add_argument(
        "--eval-base",
        action="store_true",
        help=(
            "use the synthetic 4-line eval prompt instead of self/ (pure benchmark; "
            "candidates then cannot be promoted into self/)"
        ),
    )
    parser.add_argument(
        "--security", choices=("off", "standard", "strict", "system"), default="standard"
    )
    parser.add_argument(
        "--yes", action="store_true", help="auto-approve actions that need approval"
    )
    parser.add_argument(
        "--memory-bank", default=None, help="Hindsight bank id (adds memory recall/save tools)"
    )
    parser.add_argument(
        "--memory-seed",
        action="append",
        default=None,
        help="file/dir to retain into --memory-bank before the optimize sweep (repeatable)",
    )
    parser.add_argument(
        "--memory-autosave",
        action="store_true",
        help="save each rollout answer back into --memory-bank (cross-run learning)",
    )
    args = parser.parse_args(argv)
    if args.k < 1:
        parser.error("--k must be positive")
    if args.repeat < 1:
        parser.error("--repeat must be positive")
    if args.eval_base and args.base_harness is not None:
        parser.error("--eval-base and --base-harness are mutually exclusive")
    if args.base_harness is None and not args.eval_base:
        args.base_harness = config.DEFAULT_SELF_DIR
    if args.base_harness is not None:
        args.base_harness = Path(args.base_harness).expanduser()
        if not (args.base_harness / "systemprompt.md").is_file():
            parser.error(f"--base-harness {args.base_harness} has no systemprompt.md")
    else:
        print(
            "  ! --eval-base: using the synthetic 4-line eval prompt; candidates cannot be"
            " promoted into self/"
        )

    from ..core.llm import default_model

    for seed_path in args.memory_seed or []:
        _seed_bank(seed_path, args.memory_bank)

    model = args.model or default_model()
    proposer_model = args.proposer_model or model
    root = args.output.expanduser().resolve()
    runs: list[dict] = []
    aborted = ""
    if args.repeat == 1:
        run = _optimize_once(args, model=model, proposer_model=proposer_model, root=root)
        runs.append(run)
        aborted = _repeat_abort_reason(run)
        if aborted:
            print(f"  ! {aborted} — no candidate can be promoted; aborting")
    else:
        for i in range(1, args.repeat + 1):
            sub = root / f"repeat-r{i}"
            print(f"\n=== repeat {i}/{args.repeat} → {sub} ===")
            run = _optimize_once(args, model=model, proposer_model=proposer_model, root=sub)
            runs.append(run)
            aborted = _repeat_abort_reason(run)
            if aborted:
                print(
                    f"  ! {aborted} — aborting repeat after {i}/{args.repeat} sweep(s)"
                )
                break
        agg = _summarize_repeats(runs)
        agg["manifest"] = ledger.run_manifest(
            model=model,
            proposer_model=proposer_model,
            tasks_dir=str(args.tasks_dir),
            base_harness=str(args.base_harness) if args.base_harness else None,
            tier=args.tier,
            k=args.k,
            repeat=args.repeat,
        )
        if aborted:
            agg["aborted_reason"] = aborted
        root.mkdir(parents=True, exist_ok=True)
        (root / "repeat.json").write_text(
            json.dumps(agg, indent=2, ensure_ascii=False, default=str) + "\n", encoding="utf-8"
        )
        _print_repeats(agg, root)
        note = _dirty_note(agg["manifest"])
        if note:
            print(note)
    return int(aborted != "" or any(run["failed"] > 0 for run in runs))


def _fmt(score: dict | None) -> str:
    if not score:
        return "—"
    return f"{score.get('n_passed')}/{score.get('n_criteria')}"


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
