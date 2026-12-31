"""Prompt regression checks — a zero-cost gate on the harness prompt and its skills.

The harness is editable at run time: the agent may rewrite its own ``systemprompt.md``,
and the post-turn self-review patches ``skills/*/SKILL.md`` on its own.  A silent
regression (a section dropped, a skill shadowed by a stale duplicate, a description that
no longer fits the skills table) only shows up as worse behaviour many turns later.
:func:`check_paths` is the deterministic guard — no model, no cost — used by
``agent3 prompt-check`` and by ``tests/test_prompt_check.py`` in CI.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from . import skills as skills_mod

#: sections the prompt must keep (both the seeded and the long-lived session harness)
REQUIRED_SECTIONS: tuple[str, ...] = (
    "## Your harness (this is editable by you)",
    "## Your own source code",
    "## Restarting the gateway (never from the shell)",
)
#: clauses that carry a hard behavioural rule — losing one of them is a regression
REQUIRED_CLAUSES: tuple[str, ...] = (
    "write_file",
    "request_restart",
    "systemctl restart agent3-gateway",
)
#: the self-review writes skills whose description fits the skills table (<= 60 chars)
MAX_DESCRIPTION_CHARS = 60
#: a SKILL.md that is only frontmatter teaches nothing
MIN_BODY_CHARS = 80


@dataclass
class PromptReport:
    """Result of one or more prompt regression checks."""

    ok: bool = True
    checked: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


def is_harness_tree(path: Path) -> bool:
    """``path`` is a harness tree (``systemprompt.md`` + ``skills/``) rather than a library."""
    return (path / "systemprompt.md").is_file()


def check_skills(root: Path, report: PromptReport, label: str) -> None:
    """Check the skills held directly under ``root`` (the skills container directory)."""
    nested = root / "skills"
    if nested.is_dir():
        report.errors.append(
            f"{label}: nested skills directory {nested} — shadow copies of real skills "
            "are overlaid into every session; move them up and delete it"
        )
    direct = sorted(p for p in root.iterdir() if p.is_dir() and (p / "SKILL.md").is_file())
    seen: dict[str, Path] = {}
    for skill_dir in direct:
        try:
            info = skills_mod.load_skill(skill_dir)
        except ValueError as exc:
            report.errors.append(f"{label}: {exc}")
            continue
        report.checked.append(f"{label}: skill {info.name}")
        if info.name != skill_dir.name:
            report.errors.append(
                f"{label}: skill {skill_dir.name}: frontmatter name {info.name!r} != directory name"
            )
        if len(info.description) > MAX_DESCRIPTION_CHARS:
            report.errors.append(
                f"{label}: skill {skill_dir.name}: description is {len(info.description)} chars "
                f"(max {MAX_DESCRIPTION_CHARS} — the skills table is one line per skill)"
            )
        if len(info.body.strip()) < MIN_BODY_CHARS:
            report.warnings.append(
                f"{label}: skill {skill_dir.name}: body is {len(info.body.strip())} chars "
                f"(< {MIN_BODY_CHARS}) — frontmatter without a procedure"
            )
        if info.name in seen:
            report.errors.append(
                f"{label}: duplicate skill name {info.name!r} ({seen[info.name]} and {skill_dir})"
            )
        else:
            seen[info.name] = skill_dir
    # SKILL.md files below the first level are shadow copies (skills/skills/<name>/SKILL.md)
    for md in sorted(root.rglob("SKILL.md")):
        rel = md.relative_to(root)
        if len(rel.parts) != 2:
            report.errors.append(f"{label}: misplaced skill file {md.relative_to(root)}")
    if not direct:
        report.warnings.append(f"{label}: no skills found under {root}")


def check_tree(tree: Path, report: PromptReport, label: str) -> None:
    """Check one harness tree: ``systemprompt.md`` sections/clauses + its skills."""
    prompt_path = tree / "systemprompt.md"
    text = prompt_path.read_text(encoding="utf-8", errors="replace")
    report.checked.append(f"{label}: systemprompt.md ({len(text)} chars)")
    if not text.strip():
        report.errors.append(f"{label}: systemprompt.md is empty")
    for section in REQUIRED_SECTIONS:
        if section not in text:
            report.errors.append(f"{label}: systemprompt.md is missing section {section!r}")
    for clause in REQUIRED_CLAUSES:
        if clause not in text:
            report.errors.append(f"{label}: systemprompt.md is missing clause {clause!r}")
    # the assembled prompt (harness + tool notes) must keep the same sections
    from .substrate import build_system_prompt

    assembled = build_system_prompt(tree)
    for section in REQUIRED_SECTIONS:
        if section not in assembled:
            report.errors.append(f"{label}: assembled prompt is missing section {section!r}")
    report.checked.append(f"{label}: assembled prompt ({len(assembled)} chars)")
    if (tree / "skills").is_dir():
        check_skills(tree / "skills", report, label)


def check_paths(paths: list[Path] | tuple[Path, ...]) -> PromptReport:
    """Run every check over harness trees and/or skills libraries."""
    report = PromptReport()
    for raw in paths:
        path = Path(raw).expanduser()
        label = str(path)
        if not path.is_dir():
            report.errors.append(f"{label}: not a directory")
            continue
        if is_harness_tree(path):
            check_tree(path, report, label)
        else:
            report.checked.append(f"{label}: skill library")
            check_skills(path, report, label)
    report.ok = not report.errors
    return report
