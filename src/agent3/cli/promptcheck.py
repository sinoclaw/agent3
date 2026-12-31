"""``agent3 prompt-check`` — zero-cost prompt regression gate (harness prompt + skills)."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from .. import SLUG
from ..core import prompt_check as PC
from ..infra import config


def cmd_prompt_check(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog=f"{SLUG} prompt-check",
        description="Check the harness prompt (sections/clauses) and the skills it offers.",
    )
    parser.add_argument(
        "paths",
        nargs="*",
        type=Path,
        default=None,
        help="harness trees or skills libraries (default: self/ + the user skills library)",
    )
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)

    targets = (
        list(args.paths)
        if args.paths
        else [
            config.REPO_ROOT / "self",
            config.user_skills_dir(),
        ]
    )
    report = PC.check_paths(targets)
    if args.json:
        print(
            json.dumps(
                {
                    "ok": report.ok,
                    "targets": [str(p) for p in targets],
                    "checked": report.checked,
                    "errors": report.errors,
                    "warnings": report.warnings,
                },
                ensure_ascii=False,
                indent=2,
            )
        )
        return 0 if report.ok else 1
    for w in report.warnings:
        print(f"⚠ {w}")
    for e in report.errors:
        print(f"✗ {e}")
    if report.ok:
        print(f"✅ prompt 回归检查通过（{len(report.checked)} 项，{len(targets)} 个目标）")
        return 0
    print(f"❌ {len(report.errors)} 个错误（检查了 {len(report.checked)} 项）")
    return 1
