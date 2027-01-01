"""``agent3 plugins`` — validate, list and check workspace/builtin plugins."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from .. import SLUG
from ..core import hooks as H
from ..core import plugins as PL

_SAFE_FEATURES = {
    "browser": False,
    "vision": False,
    "tts": False,
    "imagegen": False,
    "stt": False,
    "video": False,
    "web": False,
    "a2a_client": False,
    "cognition": False,
    "worldgraph": False,
    "workflow": False,
    "mcp_servers": False,
    "kanban": False,
    "coding_assist": False,
    "memory": False,
    "code_exec": False,
    "delegate": False,
}


def _builtin_names() -> list[str]:
    d = H.BUILTIN_PLUGIN_DIR
    if not d.is_dir():
        return []
    return sorted(
        p.stem for p in d.glob("*.py") if not p.name.startswith("_") and p.name != "__init__.py"
    )


def _workspace_names(workspace: Path) -> list[str]:
    d = workspace / H.PLUGIN_DIR
    if not d.is_dir():
        return []
    return sorted(p.stem for p in d.glob("*.py") if not p.name.startswith("_"))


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
    p_list = sub.add_parser("list", help="list builtin/workspace plugin names (static)")
    p_list.add_argument("--workspace", default=".", help="workspace dir to inspect")
    p_list.add_argument("--json", action="store_true")
    p_check = sub.add_parser(
        "check", help="check builtin plugins load + statically validate workspace plugins"
    )
    p_check.add_argument("--workspace", default="", help="optional workspace dir to validate")
    p_check.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)

    if args.action == "list":
        data = {
            "builtin": _builtin_names(),
            "workspace": _workspace_names(Path(args.workspace)),
        }
        if args.json:
            print(json.dumps(data, ensure_ascii=False, indent=2))
        else:
            print(f"builtin ({len(data['builtin'])}): " + ", ".join(data["builtin"]))
            ws_label = str(Path(args.workspace) / H.PLUGIN_DIR)
            print(
                f"workspace {ws_label} ({len(data['workspace'])}): "
                + (", ".join(data["workspace"]) or "(none)")
            )
        return 0

    if args.action == "check":
        apis = H.load_plugin_apis(
            None, kinds=("builtin",), features=dict(_SAFE_FEATURES), context={}
        )
        loaded = {api.name: api for api in apis}
        builtin_names = _builtin_names()
        errors: list[str] = []
        warnings: list[str] = []
        for name in builtin_names:
            api = loaded.get(name)
            if api is None:
                errors.append(f"builtin plugin failed to load: {name}")
            elif api.kind != "builtin" or not api.trusted:
                errors.append(f"builtin plugin {name} is not marked trusted")
        tools = {name: len(api.tools) for name, api in sorted(loaded.items())}
        ws_report = None
        if args.workspace:
            ws_report = PL.validate_plugins(Path(args.workspace))
            errors.extend(ws_report.errors)
            warnings.extend(ws_report.warnings)
        data = {
            "ok": not errors,
            "builtin": {
                "count": len(builtin_names),
                "loaded": len(loaded),
                "tools": tools,
            },
            "workspace": (
                {
                    "ok": ws_report.ok,
                    "checked": len(ws_report.checked),
                    "errors": ws_report.errors,
                    "warnings": ws_report.warnings,
                }
                if ws_report is not None
                else None
            ),
            "errors": errors,
            "warnings": warnings,
        }
        if args.json:
            print(json.dumps(data, ensure_ascii=False, indent=2))
        else:
            print(
                f"builtin: {len(loaded)}/{len(builtin_names)} loaded "
                f"({sum(tools.values())} tool objects registered with all features off)"
            )
            if ws_report is not None:
                print(
                    f"workspace: {'ok' if ws_report.ok else 'FAILED'} "
                    f"({len(ws_report.checked)} checked)"
                )
            for w in warnings:
                print(f"⚠ {w}")
            for e in errors:
                print(f"✗ {e}")
            print("✅ check passed" if not errors else f"❌ {len(errors)} error(s)")
        return 0 if not errors else 1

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
