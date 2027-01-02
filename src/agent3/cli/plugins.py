"""``agent3 plugins`` — validate, list and check workspace/builtin plugins."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from .. import SLUG
from ..core import hooks as H
from ..core import plugin_store as PS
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


def cmd_plugins(argv: list[str] | None = None) -> int:  # noqa: PLR0911, PLR0912, PLR0915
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
    p_check.add_argument(
        "--load-installed",
        action="store_true",
        help="execute enabled installed plugins' register() to verify permissions/entry (runs code!)",
    )
    p_check.add_argument("--json", action="store_true")
    p_install = sub.add_parser(
        "install",
        help="install a plugin (local dir/.py or git URL) into the plugin store (disabled by default)",
    )
    p_install.add_argument("source", help="local plugin dir, .py file, or git URL")
    p_install.add_argument("--name", default="", help="override manifest plugin name")
    p_install.add_argument("--force", action="store_true", help="replace an installed plugin")
    p_install.add_argument("--enable", action="store_true", help="enable immediately")
    p_install.add_argument("--json", action="store_true")
    for action_name in ("enable", "disable", "uninstall"):
        p_act = sub.add_parser(action_name, help=f"{action_name} an installed plugin")
        p_act.add_argument("name")
        p_act.add_argument("--json", action="store_true")
    p_info = sub.add_parser("info", help="show an installed plugin manifest")
    p_info.add_argument("name")
    p_info.add_argument("--json", action="store_true")
    p_update = sub.add_parser(
        "update",
        help="reinstall an installed plugin from its recorded source (keeps enabled state)",
    )
    p_update.add_argument("name")
    p_update.add_argument("--json", action="store_true")
    p_retry = sub.add_parser(
        "retry-evicted",
        help="retry plugins disabled by update: re-enable now-compatible ones or update from source",
    )
    p_retry.add_argument(
        "--no-update",
        action="store_true",
        help="only re-enable already-compatible plugins; do not fetch newer source",
    )
    p_retry.add_argument("--json", action="store_true")
    p_rehash = sub.add_parser(
        "rehash", help="recompute/re-trust the installed plugin digest after intentional edits"
    )
    p_rehash.add_argument("name")
    p_rehash.add_argument("--json", action="store_true")
    p_rollback = sub.add_parser(
        "rollback", help="restore an installed plugin from its previous backup"
    )
    p_rollback.add_argument("name")
    p_rollback.add_argument("--backup", help="specific backup directory name (default: newest)")
    p_rollback.add_argument("--json", action="store_true")
    p_scaffold = sub.add_parser(
        "scaffold", help="create a minimal valid plugin package (plugin.json + plugin.py + README)"
    )
    p_scaffold.add_argument("name")
    p_scaffold.add_argument("--dir", default=".", help="parent directory (default: .)")
    p_scaffold.add_argument(
        "--permissions", default="tools", help="comma-separated permissions (default: tools)"
    )
    p_scaffold.add_argument("--description", default="", help="manifest description")
    p_scaffold.add_argument("--force", action="store_true", help="overwrite an existing plugin dir")
    p_scaffold.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)

    if args.action == "list":
        data = {
            "builtin": _builtin_names(),
            "workspace": _workspace_names(Path(args.workspace)),
            "installed": PS.installed_entries(),
            "evicted": PS.evicted_entries(),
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
            inst = data["installed"]
            if inst:
                for e in inst:
                    state = "enabled" if e["enabled"] else "disabled"
                    flag = "" if e["valid"] else " INVALID"
                    if e.get("compat_errors") and not flag:
                        flag = " INCOMPATIBLE"
                    if e.get("evicted"):
                        flag += " DISABLED_BY_UPDATE"
                    print(f"installed {e['name']} {e['version']} [{state}{flag}] {e['dir']}")
            else:
                print("installed (0): (none)")
            if data["evicted"]:
                print(
                    "disabled by update: "
                    + ", ".join(f"{e['name']} ({e.get('reason', '')})" for e in data["evicted"])
                )
        return 0

    if args.action == "install":
        try:
            manifest = PS.install(
                args.source,
                name=(args.name or None),
                force=bool(args.force),
                enable=bool(args.enable),
            )
        except ValueError as exc:
            print(f"✗ {exc}")
            return 1
        if args.json:
            print(json.dumps(manifest, ensure_ascii=False, indent=2))
        else:
            state = "enabled" if manifest.get("enabled") else "disabled"
            print(f"✅ installed {manifest['name']} {manifest.get('version', '')} [{state}]")
            print(f"  dir: {PS.installed_root() / manifest['name']}")
            if not manifest.get("enabled"):
                print(f"next: agent3 plugins enable {manifest['name']}")
            print("note: loading requires AGENT3_INSTALLED_PLUGINS=1 in the gateway env")
        return 0

    if args.action in {"enable", "disable"}:
        try:
            manifest = PS.set_enabled(args.name, args.action == "enable")
        except ValueError as exc:
            print(f"✗ {exc}")
            return 1
        if args.json:
            print(json.dumps(manifest, ensure_ascii=False, indent=2))
        else:
            print(f"✅ {args.action}d {manifest['name']}")
            if args.action == "enable":
                print("note: loading requires AGENT3_INSTALLED_PLUGINS=1 in the gateway env")
        return 0

    if args.action == "uninstall":
        try:
            removed = PS.uninstall(args.name)
        except ValueError as exc:
            print(f"✗ {exc}")
            return 1
        if args.json:
            print(json.dumps({"removed": str(removed)}, ensure_ascii=False, indent=2))
        else:
            print(f"✅ uninstalled {args.name}")
        return 0

    if args.action == "rehash":
        try:
            manifest = PS.rehash(args.name)
        except ValueError as exc:
            print(f"✗ {exc}")
            return 1
        if args.json:
            print(json.dumps(manifest, ensure_ascii=False, indent=2))
        else:
            print(f"✅ rehashed {manifest['name']}: {manifest.get('digest', '')}")
        return 0

    if args.action == "scaffold":
        perms = [p.strip() for p in str(args.permissions).split(",") if p.strip()]
        try:
            created = PS.scaffold(
                args.name,
                args.dir,
                permissions=perms,
                description=args.description,
                force=bool(args.force),
            )
        except ValueError as exc:
            print(f"✗ {exc}")
            return 1
        data = {"name": args.name, "dir": str(created), "permissions": perms}
        if args.json:
            print(json.dumps(data, ensure_ascii=False, indent=2))
        else:
            print(f"✅ scaffolded {args.name} at {created}")
            print(f"next: agent3 plugins install {created} && agent3 plugins enable {args.name}")
        return 0

    if args.action == "retry-evicted":
        try:
            reconciled = PS.reconcile_evictions()
            result = PS.retry_evicted(fetch_updates=not bool(args.no_update))
        except ValueError as exc:
            print(f"✗ {exc}")
            return 1
        data = {"reconcile": reconciled, **result}
        if args.json:
            print(json.dumps(data, ensure_ascii=False, indent=2))
        else:
            if reconciled["evicted"]:
                print("evicted now: " + ", ".join(reconciled["evicted"]))
            if reconciled["restored"]:
                print("restored: " + ", ".join(reconciled["restored"]))
            if result["restored"]:
                print("restored: " + ", ".join(result["restored"]))
            if result["updated"]:
                print("updated + enabled: " + ", ".join(result["updated"]))
            if result["pending"]:
                for item in result["pending"]:
                    print(f"pending {item['name']}: {item.get('error', '')}")
            else:
                print("no pending plugins disabled by update")
        return 0 if not result["pending"] else 1

    if args.action == "update":
        try:
            manifest = PS.update(args.name)
        except ValueError as exc:
            print(f"✗ {exc}")
            return 1
        if args.json:
            print(json.dumps(manifest, ensure_ascii=False, indent=2))
        else:
            state = "enabled" if manifest.get("enabled") else "disabled"
            print(f"✅ updated {manifest['name']} {manifest.get('version', '')} [{state}]")
            if manifest.get("backup"):
                print(f"  previous version backed up to: {manifest['backup']}")
        return 0

    if args.action == "rollback":
        try:
            manifest = PS.rollback(args.name, backup=args.backup)
        except ValueError as exc:
            print(f"✗ {exc}")
            return 1
        if args.json:
            print(json.dumps(manifest, ensure_ascii=False, indent=2))
        else:
            state = "enabled" if manifest.get("enabled") else "disabled"
            print(
                f"✅ rolled back {manifest['name']} to {manifest.get('version', '')} "
                f"[{state}] from {manifest.get('restored_from', '')}"
            )
        return 0

    if args.action == "info":
        entry = PS.get_installed(args.name)
        if entry is None:
            print(f"✗ plugin {args.name!r} is not installed")
            return 1
        if args.json:
            print(json.dumps(entry, ensure_ascii=False, indent=2))
        else:
            for key in ("name", "version", "enabled", "valid", "entry", "description", "dir"):
                print(f"{key}: {entry.get(key)}")
            for e in entry.get("errors") or []:
                print(f"✗ {e}")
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
        installed = PS.installed_entries()
        for item in installed:
            if item["enabled"] and not item["valid"]:
                errors.extend(f"installed plugin {item['name']}: {e}" for e in item["errors"])
            if item["enabled"] and item.get("valid") and item.get("compat_errors"):
                errors.extend(
                    f"installed plugin {item['name']} incompatible: {e}"
                    for e in item.get("compat_errors") or []
                )
        installed_loaded: dict[str, dict[str, int]] | None = None
        if args.load_installed:
            import os as _os_chk

            prev_gate = _os_chk.environ.get("AGENT3_INSTALLED_PLUGINS")
            _os_chk.environ["AGENT3_INSTALLED_PLUGINS"] = "1"
            try:
                inst_apis = H.load_plugin_apis(
                    Path(args.workspace) if args.workspace else None,
                    kinds=("installed",),
                    features=dict(_SAFE_FEATURES),
                    context={},
                )
            finally:
                if prev_gate is None:
                    _os_chk.environ.pop("AGENT3_INSTALLED_PLUGINS", None)
                else:
                    _os_chk.environ["AGENT3_INSTALLED_PLUGINS"] = prev_gate
            by_name = {api.name: api for api in inst_apis}
            installed_loaded = {
                api.name: {
                    "tools": len(api.tools),
                    "hooks": len(api.hooks),
                    "middlewares": len(api.middlewares),
                    "shell_backends": len(api.shell_backends),
                }
                for api in sorted(inst_apis, key=lambda a: a.name)
            }
            errors.extend(
                f"installed plugin {item['name']} failed to load "
                "(register() raised — check manifest permissions / entry)"
                for item in installed
                if item["enabled"]
                and item["valid"]
                and not item.get("compat_errors")
                and item["name"] not in by_name
            )
        data = {
            "ok": not errors,
            "builtin": {
                "count": len(builtin_names),
                "loaded": len(loaded),
                "tools": tools,
            },
            "installed": installed,
            "installed_loaded": installed_loaded,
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
            if installed_loaded is not None:
                print(f"installed loaded: {len(installed_loaded)} plugin(s)")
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
