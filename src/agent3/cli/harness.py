"""``agent3 harness promote`` — land an optimized harness back into a live harness tree."""

from __future__ import annotations

import argparse
import fnmatch
import json
import shutil
import sys
import tempfile
from pathlib import Path

from .. import SLUG
from ..core import promote as PR
from ..core import prompt_check as PC
from ..core.surface import DEEPAGENTS_SURFACE
from ..infra import config


def _resolve_optimize_root(root: Path, *, task: str | None, label: str | None) -> tuple[str, str]:
    """Pick the (task, chosen label) a run root should promote."""
    meta = json.loads((root / "optimize.json").read_text(encoding="utf-8"))
    rows = [r for r in meta.get("rows") or [] if isinstance(r, dict)]
    if task:
        rows = [r for r in rows if r.get("task") == task]
    if not rows:
        raise ValueError(
            f"{root}: optimize.json 里没有匹配的 task（可用: {', '.join(str(r.get('task')) for r in meta.get('rows') or [])}）"
        )
    labels = sorted({str(r.get("chosen_label") or "") for r in rows})
    if label:
        if label not in labels:
            raise ValueError(f"{root}: 这次运行没有 harness {label}（有: {', '.join(labels)}）")
    elif len(labels) > 1:
        raise ValueError(
            f"{root}: 多个任务选了不同的 harness（{', '.join(labels)}）—— "
            "用 --task <题> 或 --label <名字> 指定一个"
        )
    else:
        label = labels[0]
    picked = [str(r["task"]) for r in rows if str(r.get("chosen_label") or "") == label]
    if len(picked) > 1 and not task:
        raise ValueError(
            f"{root}: harness {label} 来自 {len(picked)} 个任务（{', '.join(picked)}）—— 用 --task 指定一个"
        )
    return picked[0], label  # type: ignore[return-value]


def resolve_source(
    source: Path, *, task: str | None = None, label: str | None = None
) -> tuple[Path, Path]:
    """``(harness_dir, base_dir)`` for a harness dir or an ``agent3 optimize`` run root."""
    p = source.expanduser().resolve()
    if not p.is_dir():
        raise ValueError(f"{p}: 不是目录")
    if PR.htree.is_tree(DEEPAGENTS_SURFACE, p):
        return p, p.parent / "base"
    if (p / "optimize.json").is_file():
        task_id, lab = _resolve_optimize_root(p, task=task, label=label)
        hits = sorted(p.glob(f"runs/*/{task_id}/harnesses/{lab}"))
        if not hits:
            raise ValueError(f"{p}: 找不到 runs/*/{task_id}/harnesses/{lab}")
        return hits[0], hits[0].parent / "base"
    raise ValueError(
        f"{p}: 既不是 harness 目录（没有 systemprompt.md）也不是 optimize 运行目录（没有 optimize.json）"
    )


def _print_plan(plan: PR.Plan, *, out: list[str]) -> None:
    marks = {"add": "+", "replace": "~", "merge": "~", "delete": "-", "conflict": "!"}
    for entry in plan.files:
        if entry.action == "same":
            continue
        mark = marks.get(entry.action, "?")
        detail = f" — {entry.detail}" if entry.detail else ""
        out.append(f"  {mark} {entry.action:<9} {entry.rel}{detail}")
        if entry.diff:
            out.extend("      " + line for line in entry.diff.rstrip("\n").splitlines())


def cmd_harness(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog=f"{SLUG} harness",
        description="Promote an optimized harness into a live harness tree (three-way merge).",
    )
    sub = parser.add_subparsers(dest="action", required=True)
    p = sub.add_parser(
        "promote",
        help="apply a chosen harness's edits (base -> chosen) onto a target harness dir",
    )
    p.add_argument("source", type=Path, help="harness dir, or an `agent3 optimize` run root")
    p.add_argument("--task", default=None, help="task id whose chosen harness to promote")
    p.add_argument("--label", default=None, help="harness label (e.g. agg1)")
    p.add_argument(
        "--base", type=Path, default=None, help="base harness (default: `base` next to the source)"
    )
    p.add_argument(
        "--to",
        type=Path,
        default=None,
        help="target harness dir (default: the default harness, self/)",
    )
    p.add_argument(
        "--only",
        action="append",
        default=None,
        metavar="GLOB",
        help="only touch files whose path matches (repeatable, e.g. 'tool_descriptions/*')",
    )
    p.add_argument("--yes", action="store_true", help="write the changes (default: dry run)")
    p.add_argument(
        "--force", action="store_true", help="write even if prompt-check fails on the staged tree"
    )
    p.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    if args.action != "promote":  # pragma: no cover - argparse enforces the subcommand
        parser.error(f"unknown action {args.action}")

    target = (args.to or config.DEFAULT_SELF_DIR).expanduser().resolve()
    try:
        source_dir, base_dir = resolve_source(args.source, task=args.task, label=args.label)
    except ValueError as exc:
        print(f"✗ {exc}", file=sys.stderr, flush=True)
        return 1
    if args.base is not None:
        base_dir = args.base.expanduser().resolve()
    if not PR.htree.is_tree(DEEPAGENTS_SURFACE, target):
        print(
            f"✗ {target}: 目标不是 harness 目录（没有 systemprompt.md）",
            file=sys.stderr,
            flush=True,
        )
        return 1
    if not PR.htree.is_tree(DEEPAGENTS_SURFACE, base_dir):
        print(
            f"✗ {base_dir}: 找不到基线 harness（用 --base 指定这次优化开始的 harness）",
            file=sys.stderr,
            flush=True,
        )
        return 1

    plan = PR.build_plan(DEEPAGENTS_SURFACE, base_dir, source_dir, target)
    if args.only:
        plan.files = [
            f for f in plan.files if any(fnmatch.fnmatch(f.rel, pat) for pat in args.only)
        ]
    plan = PR.build_plan(DEEPAGENTS_SURFACE, base_dir, source_dir, target)
    if args.only:
        plan.files = [
            f for f in plan.files if any(fnmatch.fnmatch(f.rel, pat) for pat in args.only)
        ]
    staging = Path(tempfile.mkdtemp(prefix="agent3-promote-"))
    try:
        PR.stage(plan, staging)
        report = PC.check_paths([staging])
        errors = [e.replace(str(staging), str(target)) for e in report.errors]
        blocked = bool(errors) and not args.force
        applied = bool(args.yes and not blocked)
        backup: Path | None = None
        if applied and plan.writes:
            backup = PR.commit(plan, staging, config.agent3_home() / "harness_backups")
        if args.json:
            print(
                json.dumps(
                    {
                        "source": str(plan.source),
                        "base": str(plan.base),
                        "target": str(plan.target),
                        "applied": applied and bool(plan.writes),
                        "backup": str(backup) if backup else None,
                        "prompt_check": {"ok": report.ok, "errors": errors},
                        "files": [
                            {"rel": f.rel, "action": f.action, "detail": f.detail}
                            for f in plan.files
                        ],
                    },
                    ensure_ascii=False,
                    indent=2,
                )
            )
        else:
            out = [f"harness promote: {plan.source} → {plan.target}", f"  base: {plan.base}"]
            _print_plan(plan, out=out)
            if plan.empty:
                out.append("  （没有需要施加的改动）")
            if errors:
                out.append(f"  ✗ prompt-check 未通过（{len(errors)} 个错误）:")
                out.extend(f"      {e}" for e in errors)
            if backup is not None:
                out.append(f"  备份: {backup}")
                out.append(
                    f"  ✅ 已写入 {len(plan.writes)} 个文件到 {plan.target}"
                    + (f"（{len(plan.conflicts)} 处冲突未写入）" if plan.conflicts else "")
                )
            elif blocked:
                out.append("  ✗ 未写入（prompt-check 未通过；--force 可强制）")
            elif plan.writes:
                out.append("  （干跑：加 --yes 才写入）")
            print("\n".join(out))
        if blocked:
            return 2
        return 1 if plan.conflicts else 0
    finally:
        shutil.rmtree(staging, ignore_errors=True)
