"""Static validation for workspace plugins: ``plugin/*.py`` and ``hooks.json``.

Validation never executes plugin code (importing an untrusted plugin could run arbitrary
side effects).  It checks syntax, the documented entry points (``register(api)`` /
``HOOKS`` / ``pre_tool_use`` / ``post_tool_use`` / ``user_prompt_submit``), literal hook
event names passed to ``api.on(...)`` / ``HOOKS``, and the ``hooks.json`` schema
(event names, regex matchers, command/timeout fields).
"""

from __future__ import annotations

import ast
import json
import re
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

from .hooks import BUILTIN_MIDDLEWARE_ANCHORS, HOOK_EVENTS, MIDDLEWARE_ANCHORS

PLAIN_HOOK_FUNCS = ("pre_tool_use", "post_tool_use", "user_prompt_submit")


@dataclass
class PluginReport:
    ok: bool
    checked: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


def validate_plugin_source(path: Path | str) -> tuple[list[str], list[str]]:
    """Validate one ``plugin/<name>.py`` file statically."""
    p = Path(path)
    errors: list[str] = []
    warnings: list[str] = []
    try:
        source = p.read_text(encoding="utf-8", errors="replace")
    except OSError as exc:
        return [f"{p}: unreadable: {exc}"], []
    try:
        tree = ast.parse(source, filename=str(p))
        compile(tree, str(p), "exec")
    except SyntaxError as exc:
        return [f"{p}: syntax error line {exc.lineno}: {exc.msg}"], []

    top_funcs: set[str] = set()
    top_assigns: set[str] = set()
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            top_funcs.add(node.name)
        elif isinstance(node, ast.Assign):
            for target in node.targets:
                if isinstance(target, ast.Name):
                    top_assigns.add(target.id)
        elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
            top_assigns.add(node.target.id)

    has_register = "register" in top_funcs
    has_hooks = "HOOKS" in top_assigns
    has_plain = any(name in top_funcs for name in PLAIN_HOOK_FUNCS)
    if not (has_register or has_hooks or has_plain):
        errors.append(
            f"{p}: no entry point — define register(api), HOOKS = {{...}}, "
            "or pre_tool_use/post_tool_use/user_prompt_submit"
        )
    if has_register:
        fn = next(
            n
            for n in tree.body
            if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and n.name == "register"
        )
        if len(fn.args.args) < 1:
            errors.append(f"{p}: register() must accept the api argument")

    for node in ast.walk(tree):
        # api.on("Event", ...) literal must be a known hook event
        if (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and node.func.attr == "on"
            and isinstance(node.func.value, ast.Name)
            and node.func.value.id == "api"
            and node.args
            and isinstance(node.args[0], ast.Constant)
            and isinstance(node.args[0].value, str)
            and node.args[0].value not in HOOK_EVENTS
        ):
            errors.append(
                f"{p}: unknown hook event {node.args[0].value!r} "
                f"(supported: {', '.join(sorted(HOOK_EVENTS))})"
            )
        # api.register_middleware(..., anchor="...") literal must be a valid
        # non-builtin anchor (builtin slots would fail at load time).
        if (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and node.func.attr == "register_middleware"
            and isinstance(node.func.value, ast.Name)
            and node.func.value.id == "api"
        ):
            for kw in node.keywords:
                if kw.arg != "anchor" or not isinstance(kw.value, ast.Constant):
                    continue
                if not isinstance(kw.value.value, str):
                    continue
                anchor = kw.value.value
                if anchor not in MIDDLEWARE_ANCHORS:
                    errors.append(
                        f"{p}: unknown middleware anchor {anchor!r} "
                        f"(supported: {', '.join(MIDDLEWARE_ANCHORS)})"
                    )
                elif anchor in BUILTIN_MIDDLEWARE_ANCHORS:
                    errors.append(
                        f"{p}: middleware anchor {anchor!r} is reserved for builtin plugins"
                    )
        # HOOKS = {"Event": fn} keys must be known events (literal dict keys only)
        if (
            isinstance(node, ast.Assign)
            and any(isinstance(t, ast.Name) and t.id == "HOOKS" for t in node.targets)
            and isinstance(node.value, ast.Dict)
        ):
            errors.extend(
                f"{p}: unknown HOOKS event {key.value!r} "
                f"(supported: {', '.join(sorted(HOOK_EVENTS))})"
                for key in node.value.keys
                if isinstance(key, ast.Constant)
                and isinstance(key.value, str)
                and key.value not in HOOK_EVENTS
            )
            if not node.value.keys:
                warnings.append(f"{p}: HOOKS is an empty dict")
    if p.stem.startswith("_"):
        warnings.append(f"{p}: leading underscore filename — still loaded as a plugin")
    return errors, warnings


def validate_hooks_json(path: Path | str) -> tuple[list[str], list[str]]:
    """Validate ``hooks.json`` (event names, matcher regex, command/timeout types)."""
    p = Path(path)
    errors: list[str] = []
    warnings: list[str] = []
    try:
        doc = json.loads(p.read_text(encoding="utf-8"))
    except Exception as exc:
        return [f"{p}: invalid JSON: {exc}"], []
    if not isinstance(doc, dict):
        return [f"{p}: top level must be an object"], []
    hooks = doc.get("hooks")
    if hooks is None:
        return [f"{p}: missing 'hooks' object"], []
    if not isinstance(hooks, dict):
        return [f"{p}: 'hooks' must be an object"], []
    extra_top = set(doc) - {"hooks"}
    if extra_top:
        warnings.append(f"{p}: unknown top-level keys ignored: {', '.join(sorted(extra_top))}")
    for event, entries in hooks.items():
        if event not in HOOK_EVENTS:
            errors.append(
                f"{p}: unknown hook event {event!r} (supported: {', '.join(sorted(HOOK_EVENTS))})"
            )
            continue
        if not isinstance(entries, list):
            errors.append(f"{p}: hooks.{event} must be a list")
            continue
        for i, entry in enumerate(entries):
            where = f"hooks.{event}[{i}]"
            if not isinstance(entry, dict):
                errors.append(f"{p}: {where} must be an object")
                continue
            matcher = entry.get("matcher")
            if matcher is not None:
                if not isinstance(matcher, str):
                    errors.append(f"{p}: {where}.matcher must be a string")
                else:
                    try:
                        re.compile(matcher)
                    except re.error as exc:
                        errors.append(f"{p}: {where}.matcher invalid regex: {exc}")
            cmds = entry.get("hooks")
            if not isinstance(cmds, list) or not cmds:
                errors.append(f"{p}: {where}.hooks must be a non-empty list")
                continue
            for j, h in enumerate(cmds):
                hw = f"{where}.hooks[{j}]"
                if not isinstance(h, dict):
                    errors.append(f"{p}: {hw} must be an object")
                    continue
                if h.get("type") != "command":
                    errors.append(f"{p}: {hw}.type must be 'command'")
                cmd = h.get("command")
                if not isinstance(cmd, str) or not cmd.strip():
                    errors.append(f"{p}: {hw}.command must be a non-empty string")
                timeout = h.get("timeout")
                if timeout is not None and (
                    isinstance(timeout, bool)
                    or not isinstance(timeout, (int, float))
                    or timeout <= 0
                ):
                    errors.append(f"{p}: {hw}.timeout must be a positive number")
    return errors, warnings


def _resolve_target(path: Path | str) -> tuple[Path | None, Path | None, Path | None]:
    """→ (plugin_dir, hooks_file, single_py_file); raises ValueError on an unknown layout."""
    p = Path(path).expanduser()
    if p.is_file():
        if p.suffix != ".py":
            raise ValueError(f"{p}: not a .py plugin file")
        return None, None, p
    if not p.is_dir():
        raise ValueError(f"{p}: no such file or directory")
    if p.name == "plugin":
        hooks = p.parent / "hooks.json"
        return p, (hooks if hooks.is_file() else None), None
    plugin_dir = p / "plugin"
    hooks = p / "hooks.json"
    if plugin_dir.is_dir() or hooks.is_file():
        return (
            (plugin_dir if plugin_dir.is_dir() else None),
            (hooks if hooks.is_file() else None),
            None,
        )
    raise ValueError(f"{p}: expected a workspace with plugin/*.py or hooks.json, or a .py file")


def validate_plugin_sources(files: dict[str, str]) -> PluginReport:
    """Static-validate ``plugin/*.py`` and ``hooks.json`` contents from a harness tree.

    Used at Harness² proposal validation so an invalid plugin/hook is rejected (and fed
    back to the proposer) before any paid rollout, without executing plugin code.
    """
    if not any(
        rel == "hooks.json" or (rel.startswith("plugin/") and rel.endswith(".py")) for rel in files
    ):
        return PluginReport(ok=True)
    with tempfile.TemporaryDirectory(prefix="agent3-plugin-validate-") as td:
        ws = Path(td)
        for rel, src in files.items():
            if rel != "hooks.json" and not (rel.startswith("plugin/") and rel.endswith(".py")):
                continue
            clean = Path(rel)
            if clean.is_absolute() or ".." in clean.parts:
                continue
            target = ws / clean
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(src, encoding="utf-8")
        return validate_plugins(ws)


def validate_plugins(path: Path | str) -> PluginReport:
    report = PluginReport(ok=True)
    try:
        plugin_dir, hooks_file, single_py = _resolve_target(path)
    except ValueError as exc:
        report.ok = False
        report.errors.append(str(exc))
        return report
    if hooks_file is not None:
        report.checked.append(str(hooks_file))
        errs, warns = validate_hooks_json(hooks_file)
        report.errors.extend(errs)
        report.warnings.extend(warns)
    py_files: list[Path] = []
    if single_py is not None:
        py_files = [single_py]
    elif plugin_dir is not None and plugin_dir.is_dir():
        py_files = sorted(
            f for f in plugin_dir.glob("*.py") if f.is_file() and not f.name.startswith("__")
        )
        if not py_files and hooks_file is None:
            report.warnings.append(
                f"{plugin_dir}: no plugin/*.py files and no hooks.json — nothing to validate"
            )
    if single_py is None and plugin_dir is None and hooks_file is None:
        report.errors.append(f"{path}: nothing to validate")
    for py in py_files:
        report.checked.append(str(py))
        errs, warns = validate_plugin_source(py)
        report.errors.extend(errs)
        report.warnings.extend(warns)
    report.ok = not report.errors
    return report


__all__ = [
    "PLAIN_HOOK_FUNCS",
    "PluginReport",
    "validate_hooks_json",
    "validate_plugin_source",
    "validate_plugin_sources",
    "validate_plugins",
]
