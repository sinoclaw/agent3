"""Promote an optimized harness back into a live harness tree (three-way merge).

An ``agent3 optimize`` run leaves its result on disk as ``harnesses/<label>`` next to the
``harnesses/base`` it started from.  Until now nothing moved a winning harness into the
harness the agent actually runs, so every optimization stayed a report.  :func:`build_plan`
closes that gap: it diffs ``base -> chosen`` and applies *that edit* onto a target tree
(the production ``self/`` by default) instead of overwriting the target wholesale — a file
the target changed on its own becomes a conflict for a human to resolve, never a silent
loss.

The plan is staged into a copy first and gated by
:func:`agent3.core.prompt_check.check_paths`, so a promotion that would break the prompt
contract is refused before any file in the target is touched.
"""

from __future__ import annotations

import difflib
import shutil
import time
from dataclasses import dataclass, field
from pathlib import Path

from harness2.core import tree as htree
from harness2.core.tree import SurfaceSpec

#: actions a plan can assign to a file
WRITE_ACTIONS = ("add", "replace", "merge", "delete")


@dataclass(frozen=True)
class FilePlan:
    """What the promotion does to one file of the target tree."""

    rel: str
    action: str  # add | replace | merge | delete | conflict | same
    detail: str = ""
    content: str | None = None  # resulting file content for add/replace/merge
    diff: str = ""


@dataclass
class Plan:
    """The full promotion plan for one target tree."""

    source: Path
    base: Path
    target: Path
    files: list[FilePlan] = field(default_factory=list)

    @property
    def writes(self) -> list[FilePlan]:
        return [f for f in self.files if f.action in WRITE_ACTIONS]

    @property
    def conflicts(self) -> list[FilePlan]:
        return [f for f in self.files if f.action == "conflict"]

    @property
    def empty(self) -> bool:
        return not self.writes and not self.conflicts


def _lines(text: str) -> list[str]:
    return text.splitlines(keepends=True)


def _find_block(hay: list[str], block: list[str], start: int) -> int | None:
    """Index of ``block`` in ``hay`` at or after ``start``; ``None`` when it is not there."""
    limit = len(hay) - len(block)
    for i in range(start, limit + 1):
        if hay[i : i + len(block)] == block:
            return i
    return None


def apply_edit(base: str, chosen: str, target: str) -> str | None:
    """Apply the ``base -> chosen`` edit to ``target``; ``None`` if its context is missing.

    Line-anchored: every unchanged block of ``base`` must still be found, in order, in
    ``target``; the changed blocks are taken from ``chosen``.  This is what lets a small
    edit land on a target that is otherwise a different, longer file.
    """
    base_lines, chosen_lines = _lines(base), _lines(chosen)
    target_lines = _lines(target)
    if not base_lines:
        return target if target == chosen else None
    out: list[str] = []
    ti = 0
    matcher = difflib.SequenceMatcher(None, base_lines, chosen_lines, autojunk=False)
    for tag, i1, i2, j1, j2 in matcher.get_opcodes():
        if tag == "insert":
            if ti > len(target_lines):
                return None
            out.extend(chosen_lines[j1:j2])
            continue
        anchor = base_lines[i1:i2]
        idx = _find_block(target_lines, anchor, ti)
        if idx is None:
            return None
        out.extend(target_lines[ti:idx])
        if tag == "equal":
            out.extend(anchor)
        elif tag == "replace":
            out.extend(chosen_lines[j1:j2])
        ti = idx + len(anchor)
    out.extend(target_lines[ti:])
    return "".join(out)


def unified(rel: str, before: str, after: str) -> str:
    """Unified diff of a single file (empty when the two texts are equal)."""
    return "".join(
        difflib.unified_diff(
            _lines(before),
            _lines(after),
            fromfile=f"a/{rel}",
            tofile=f"b/{rel}",
        )
    )


def plan_trees(
    surface: SurfaceSpec,
    base: dict[str, str],
    chosen: dict[str, str],
    target_dir: Path,
    *,
    source: Path,
    base_dir: Path,
) -> Plan:
    """Plan ``base -> chosen`` onto the tree stored at ``target_dir`` (all trees in memory)."""
    target = htree.read_tree(surface, target_dir)
    plan = Plan(source=Path(source), base=Path(base_dir), target=Path(target_dir))
    for rel in sorted(set(base) | set(chosen)):
        entry = _plan_file(rel, base.get(rel), chosen.get(rel), target.get(rel))
        if entry is not None:
            plan.files.append(entry)
    return plan


def build_plan(surface: SurfaceSpec, base_dir: Path, source_dir: Path, target_dir: Path) -> Plan:
    """Plan the promotion of ``source_dir`` over ``target_dir`` relative to ``base_dir``."""
    return plan_trees(
        surface,
        htree.read_tree(surface, base_dir),
        htree.read_tree(surface, source_dir),
        target_dir,
        source=Path(source_dir),
        base_dir=Path(base_dir),
    )


def _plan_file(
    rel: str, base: str | None, chosen: str | None, target: str | None
) -> FilePlan | None:
    """One file's entry: ``None`` when the optimization did not touch it."""
    if base == chosen:
        return None
    if chosen is None:  # removed by the optimization
        if target is None:
            return FilePlan(rel, "same", "已经不在目标里")
        if target != base:
            return FilePlan(
                rel,
                "conflict",
                "目标里这个文件已被改过，而优化删掉了它",
                diff=unified(rel, base or "", ""),
            )
        return FilePlan(rel, "delete", diff=unified(rel, target, ""))
    if target is None:
        return FilePlan(rel, "add", f"{len(chosen)} 字符", chosen, unified(rel, "", chosen))
    if target == chosen:
        return FilePlan(rel, "same", "目标已经是这个内容")
    if target == base:
        return FilePlan(
            rel, "replace", "目标与基线一致，直接换成新内容", chosen, unified(rel, target, chosen)
        )
    merged = apply_edit(base or "", chosen, target)
    if merged is None:
        return FilePlan(
            rel,
            "conflict",
            "目标文本与本次优化基于的基线不同，改动无法自动落位",
            diff=unified(rel, base or "", chosen),
        )
    if merged == target:
        return FilePlan(rel, "same", "合并后没有变化")
    return FilePlan(
        rel,
        "merge",
        "三方合并（基线的上下文在目标里仍然找得到）",
        merged,
        unified(rel, target, merged),
    )


def stage(plan: Plan, staging: Path) -> None:
    """Copy the target to ``staging`` and apply the plan's writes there."""
    shutil.copytree(
        plan.target,
        staging,
        ignore=shutil.ignore_patterns("__pycache__"),
        dirs_exist_ok=True,
    )
    for entry in plan.writes:
        dest = staging / entry.rel
        if entry.action == "delete":
            dest.unlink(missing_ok=True)
            _prune_empty(dest.parent, staging)
            continue
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_text(entry.content or "", encoding="utf-8")


def _prune_empty(directory: Path, root: Path) -> None:
    while directory != root and directory.is_dir() and not any(directory.iterdir()):
        directory.rmdir()
        directory = directory.parent


def preview(
    surface: SurfaceSpec, base_dir: Path, source_dir: Path, target_dir: Path
) -> dict | None:
    """Dry-run the promotion of ``source_dir`` into ``target_dir``: plan + prompt gate.

    Returns ``{"ok", "errors", "actions", "conflicts", "target"}`` — the same dict the
    CLI reports — or ``None`` when a directory is missing.  ``agent3 optimize`` calls this
    per candidate so a tree that could never be promoted is rejected during selection,
    before a selector session is paid for.
    """
    if not (base_dir.is_dir() and source_dir.is_dir() and target_dir.is_dir()):
        return None
    return _gate(build_plan(surface, base_dir, source_dir, target_dir))


def preview_tree(
    surface: SurfaceSpec, base: dict[str, str], chosen: dict[str, str], target_dir: Path
) -> dict | None:
    """:func:`preview` for candidate trees that exist only in memory.

    ``agent3``'s eval adapter validates a proposed tree while the proposer can still fix it,
    long before a rollout is paid for, so the promote gate has to run on the tree dict the
    proposal arrived as (there is no directory to read it from yet).  ``None`` when the
    target (the production ``self/``) is missing.
    """
    if not Path(target_dir).is_dir():
        return None
    plan = plan_trees(
        surface,
        base,
        chosen,
        target_dir,
        source=Path("<candidate>"),
        base_dir=Path("<base>"),
    )
    return _gate(plan)


def _gate(plan: Plan) -> dict:
    """The promote verdict for one plan: conflicts first, then the prompt gate on a staging."""
    from . import prompt_check

    target_dir = plan.target
    actions = {f.rel: f.action for f in plan.files if f.action in WRITE_ACTIONS}
    out: dict = {
        "target": str(target_dir),
        "actions": actions,
        "conflicts": [f.rel for f in plan.conflicts],
    }
    if plan.conflicts:
        out["ok"] = False
        out["errors"] = [f"conflict: {f.rel}" for f in plan.conflicts][:5]
        return out
    import tempfile

    with tempfile.TemporaryDirectory(prefix="agent3-promote-") as tmp:
        staging = Path(tmp) / "staged"
        stage(plan, staging)
        rep = prompt_check.check_paths([staging])
    out["ok"] = rep.ok
    out["errors"] = list(rep.errors)[:5]
    return out


def commit(plan: Plan, staging: Path, backup_root: Path | None = None) -> Path | None:
    """Write the staged writes into the target, after backing the target up."""
    backup: Path | None = None
    if backup_root is not None:
        stamp = time.strftime("%Y%m%d-%H%M%S")
        backup = backup_root / f"{plan.target.name}-{stamp}"
        shutil.copytree(
            plan.target, backup, ignore=shutil.ignore_patterns("__pycache__"), dirs_exist_ok=True
        )
    for entry in plan.writes:
        dest = plan.target / entry.rel
        if entry.action == "delete":
            dest.unlink(missing_ok=True)
            _prune_empty(dest.parent, plan.target)
            continue
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(staging / entry.rel, dest)
    return backup
