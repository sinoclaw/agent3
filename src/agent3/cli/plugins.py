"""``agent3 plugins validate`` — static checks for plugin/*.py + hooks.json."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from .. import SLUG
from ..core import plugins as PL


def cmd_plugins(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog=f"{SLUG} plugins", description="extensions that act inside the tool loop"
    )
    sub = parser.add_subparsers(dest="action", required=True)
    p_val = sub.add_parser(
        "validate",
        help="statically validate a workspace (plugin/*.py + hooks.json) or one .py file",
    )
    p_val.add_argument(
        "path", nargs="?", default=".", help="workspace dir, plugin/ dir, or .py file"
    )
    p_val.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)

    report = PL.validate_plugins(Path(args.path))
    if args.json:
        print(
            json.dumps(
                {
                    "ok": report.ok,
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
        print(f"✅ 校验通过（{len(report.checked)} 项）")
        for item in report.checked:
            print(f"  - {item}")
    else:
        print(f"❌ 发现 {len(report.errors)} 个错误（检查了 {len(report.checked)} 项）")
    return 0 if report.ok else 1
