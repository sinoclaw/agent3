"""Harness hooks + plugins for agent³ (a Python take on the harness² c8 slot).

Two editable extensions live in the workspace (part of ``surface.py``):

``hooks.json`` — Claude-Code-shaped command hooks::

    {"hooks": {"PreToolUse": [{"matcher": "execute|write_file",
                               "hooks": [{"type": "command", "command": "python3 scripts/guard.py"}]}]}}

``plugin/<name>.py`` — Python plugins that run INSIDE the tool loop.  A plugin
defines ``register(api)`` and registers handlers with ``api.on(event, fn, matcher=...)``,
or simply exposes ``HOOKS = {"PreToolUse": fn}`` / ``pre_tool_use`` / ``post_tool_use``::

    def on_write(payload):
        if str(payload["tool_input"].get("path", "")).endswith(".env"):
            return {"decision": "block", "reason": "no .env edits"}

Events dispatched: ``PreToolUse``, ``PostToolUse`` (middleware) and
``UserPromptSubmit`` (gateway turn entry).  A handler can block, rewrite
``tool_input``, or add context text.  Command hooks get the payload as JSON on
stdin and may exit 2 (block) or print JSON with ``decision``/``tool_input``.
"""

from __future__ import annotations

import importlib.metadata
import importlib.util
import json
import logging
import os
import re
import subprocess
import sys
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any, cast

if TYPE_CHECKING:
    from langchain_core.messages import ToolCall

log = logging.getLogger("agent3.hooks")

HOOK_EVENTS = frozenset({"PreToolUse", "PostToolUse", "UserPromptSubmit"})
DEFAULT_TIMEOUT = 30.0
_MAX_TEXT = 4000

HOOKS_FILE = "hooks.json"
PLUGIN_DIR = "plugin"
BUILTIN_PLUGIN_DIR = Path(__file__).resolve().parents[1] / "builtin_plugins"
EXTERNAL_ENTRYPOINT_GROUP = "agent3.plugins"
MIDDLEWARE_ANCHORS = (
    "outermost",
    "after_security",
    "budget",
    "after_budget",
    "after_steering",
    "hooks",
    "paths",
    "innermost",
)
#: anchor slots only the trusted builtin layer may use
BUILTIN_MIDDLEWARE_ANCHORS = frozenset({"outermost", "budget", "hooks", "paths"})
EXTERNAL_GATE_ENV = "AGENT3_EXTERNAL_PLUGINS"
EXTERNAL_ALLOWLIST_ENV = "AGENT3_EXTERNAL_PLUGIN_ALLOWLIST"
ALL_PLUGIN_KINDS = ("builtin", "workspace", "installed", "external")


@dataclass
class Outcome:
    """Accumulated result of dispatching one event."""

    blocked: bool = False
    reason: str = ""
    extra: list[str] = field(default_factory=list)
    updated_input: dict[str, Any] | None = None

    def text(self) -> str:
        return "\n".join(t for t in self.extra if t)


def _matches(matcher: str | None, tool_name: str) -> bool:
    if not matcher or matcher == "*":
        return True
    try:
        return re.search(matcher, tool_name) is not None
    except re.error:
        return matcher == tool_name


def _apply(out: Outcome, decision: Any) -> None:
    """Fold one handler return value (dict | None) into ``out``."""
    if not decision:
        return
    if not isinstance(decision, dict):
        return
    if decision.get("decision") == "block" or decision.get("continue") is False:
        out.blocked = True
        out.reason = str(decision.get("reason") or "blocked by hook")
        return
    spec = decision.get("hookSpecificOutput")
    if isinstance(spec, dict):
        if spec.get("permissionDecision") == "deny":
            out.blocked = True
            out.reason = str(spec.get("permissionDecisionReason") or "denied by hook")
            return
        ctx = spec.get("additionalContext")
        if ctx:
            out.extra.append(str(ctx)[:_MAX_TEXT])
    for key in ("tool_input", "updatedInput", "updated_input"):
        if isinstance(decision.get(key), dict):
            out.updated_input = decision[key]
    if isinstance(decision.get("systemMessage"), str) and decision["systemMessage"]:
        out.extra.append(decision["systemMessage"][:_MAX_TEXT])


# -- command hooks (hooks.json) -------------------------------------------------


@dataclass
class CommandHook:
    event: str
    matcher: str | None
    command: str
    timeout: float = DEFAULT_TIMEOUT
    source: str = HOOKS_FILE


def load_command_hooks(workspace: Path) -> list[CommandHook]:
    """Parse ``<workspace>/hooks.json``; malformed parts are skipped with a log line."""
    p = Path(workspace) / HOOKS_FILE
    if not p.is_file():
        return []
    try:
        doc = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        log.warning("hooks: %s unreadable (%s) — hooks disabled for this workspace", p, exc)
        return []
    hooks = doc.get("hooks") if isinstance(doc, dict) else None
    if not isinstance(hooks, dict):
        log.warning('hooks: %s needs a top-level {"hooks": {Event: [...]}} object', p)
        return []
    out: list[CommandHook] = []
    for event, entries in hooks.items():
        if event not in HOOK_EVENTS:
            log.warning(
                "hooks: unknown event %r in %s (supported: %s)",
                event,
                p,
                ", ".join(sorted(HOOK_EVENTS)),
            )
            continue
        if not isinstance(entries, list):
            continue
        for entry in entries:
            if not isinstance(entry, dict):
                continue
            matcher = entry.get("matcher")
            timeout = entry.get("timeout")
            for h in entry.get("hooks") or []:
                if not isinstance(h, dict) or h.get("type") != "command":
                    continue
                cmd = str(h.get("command", "")).strip()
                if not cmd:
                    continue
                out.append(
                    CommandHook(
                        event=event,
                        matcher=matcher if isinstance(matcher, str) else None,
                        command=cmd,
                        timeout=float(timeout)
                        if isinstance(timeout, (int, float))
                        else DEFAULT_TIMEOUT,
                    )
                )
    return out


def _run_command_hook(
    hook: CommandHook, payload: dict[str, Any], workspace: Path, out: Outcome
) -> None:
    env = dict(os.environ)
    env["AGENT3_HOOK_EVENT"] = hook.event
    env["AGENT3_WORKSPACE"] = str(workspace)
    try:
        proc = subprocess.run(  # noqa: S602  (a shell command is the point of command hooks)
            hook.command,
            shell=True,
            check=False,
            cwd=str(workspace),
            input=json.dumps(payload, ensure_ascii=False),
            capture_output=True,
            text=True,
            timeout=hook.timeout,
            env=env,
        )
    except subprocess.TimeoutExpired:
        log.warning(
            "hooks: %s hook timed out after %ss: %s", hook.event, hook.timeout, hook.command[:120]
        )
        return
    except OSError as exc:
        log.warning("hooks: %s hook failed to run: %s", hook.event, exc)
        return
    stdout = (proc.stdout or "").strip()
    stderr = (proc.stderr or "").strip()
    log.info(
        "hooks: event=%s tool=%s rc=%s cmd=%s",
        hook.event,
        payload.get("tool_name", "-"),
        proc.returncode,
        hook.command[:120],
    )
    if proc.returncode == 2:
        out.blocked = True
        out.reason = (stderr or stdout or "blocked by hook (exit 2)")[:_MAX_TEXT]
        return
    if proc.returncode != 0:
        log.warning(
            "hooks: %s hook exited %s: %s", hook.event, proc.returncode, (stderr or stdout)[:200]
        )
        return
    if stdout:
        try:
            _apply(out, json.loads(stdout))
        except ValueError:
            out.extra.append(stdout[:_MAX_TEXT])


# -- python plugins (plugin/<name>.py) -----------------------------------------


@dataclass
class PluginHook:
    event: str
    fn: Callable[[dict[str, Any]], Any]
    matcher: str | None = None
    source: str = ""


class PluginAPI:
    """Passed to a plugin's ``register(api)``."""

    def __init__(
        self,
        source: str = "",
        workspace: Path | None = None,
        *,
        kind: str = "workspace",
        name: str = "",
        features: dict[str, bool] | None = None,
        context: dict[str, Any] | None = None,
        permissions: set[str] | None = None,
    ) -> None:
        self.hooks: list[PluginHook] = []
        self.shell_backends: dict[str, Callable[[dict[str, Any]], Any]] = {}
        self.tools: list[Any] = []
        self.tool_meta: dict[int, tuple[bool, str | None]] = {}
        self.tool_deferred: set[int] = set()
        self.middlewares: list[Any] = []
        self.middleware_meta: dict[int, tuple[bool, str | None, str]] = {}
        self.workspace = Path(workspace) if workspace is not None else None
        self._source = source
        self.kind = kind
        self.name = name or Path(source).stem
        self.features = None if features is None else dict(features)
        self.context = {} if context is None else dict(context)
        self.permissions = None if permissions is None else set(permissions)
        self.prompts: list[str] = []

    def register_prompt(self, text: str) -> None:
        """Add a short instruction block to the system prompt while this plugin is loaded."""
        self._require_permission("prompt")
        clean = str(text or "").strip()
        if not clean:
            raise ValueError("plugin prompt text must be non-empty")
        if len(clean) > 4000:
            raise ValueError("plugin prompt text is too long (max 4000 chars)")
        self.prompts.append(clean)

    def _require_permission(self, permission: str) -> None:
        if self.permissions is not None and permission not in self.permissions:
            raise PermissionError(
                f"plugin {self.name!r} is missing manifest permission {permission!r}"
            )

    def feature_enabled(self, feature: str | None, *, default: bool = True) -> bool:
        """Whether a substrate feature flag is on.

        Plugins can use this *inside* ``register()`` to skip expensive
        registration (e.g. MCP server discovery) when the feature is off.
        When ``features`` was not supplied by the loader, ``default`` decides.
        """
        if feature is None:
            return True
        if self.features is None:
            return default
        return bool(self.features.get(feature, default))

    @property
    def source(self) -> str:
        return self._source

    @property
    def trusted(self) -> bool:
        """Builtins ship with the package; workspace/external code is untrusted."""
        return self.kind == "builtin"

    def register_tool(
        self,
        tool: Any,
        *,
        default_on: bool = False,
        feature: str | None = None,
        deferred: bool = False,
    ) -> None:
        """Register a LangChain tool (``@tool`` / ``BaseTool``) exposed to the agent.

        Loading plugin tools requires ``AGENT3_PLUGIN_TOOLS=1`` (default off). A tool
        replacing a previously default-on core capability may pass ``default_on=True``
        and a ``feature`` flag (e.g. ``browser``) so it follows that existing feature
        switch; names colliding with built-in tools are skipped with a warning.
        """
        self._require_permission("tools")
        name = str(getattr(tool, "name", "") or getattr(tool, "__name__", "")).strip()
        if not name or name == "<lambda>":
            raise ValueError("plugin tool must have a name (use @tool or set .name)")
        if not (callable(tool) or hasattr(tool, "invoke")):
            raise TypeError(f"plugin tool {name!r} is not callable")
        if feature is not None and not re.fullmatch(r"[a-z][a-z0-9_]{0,32}", feature):
            raise ValueError(f"invalid plugin tool feature {feature!r}")
        self.tools.append(tool)
        self.tool_meta[id(tool)] = (bool(default_on), feature)
        if deferred:
            self.tool_deferred.add(id(tool))

    def register_middleware(
        self,
        middleware: Any,
        *,
        default_on: bool = False,
        feature: str | None = None,
        anchor: str = "after_security",
    ) -> None:
        """Register a LangChain agent middleware.

        Plugin middleware always runs **inside** the core SecurityMiddleware so it
        cannot widen what the policy allows; ``default_on`` / ``feature`` follow
        the same semantics as :meth:`register_tool`.
        """
        self._require_permission("middleware")
        checks = (
            "wrap_tool_call",
            "awrap_tool_call",
            "wrap_model_call",
            "awrap_model_call",
        )
        if middleware is None or not any(callable(getattr(middleware, n, None)) for n in checks):
            raise TypeError("plugin middleware must look like a LangChain AgentMiddleware")
        if feature is not None and not re.fullmatch(r"[a-z][a-z0-9_]{0,32}", feature):
            raise ValueError(f"invalid plugin middleware feature {feature!r}")
        if anchor not in MIDDLEWARE_ANCHORS:
            raise ValueError(
                f"invalid middleware anchor {anchor!r} (supported: {', '.join(MIDDLEWARE_ANCHORS)})"
            )
        if anchor in BUILTIN_MIDDLEWARE_ANCHORS and self.kind != "builtin":
            raise ValueError(f"middleware anchor {anchor!r} is reserved for builtin plugins")
        self.middlewares.append(middleware)
        self.middleware_meta[id(middleware)] = (bool(default_on), feature, anchor)

    def register_shell_backend(self, name: str, factory: Callable[[dict[str, Any]], Any]) -> None:
        """Register a shell backend factory selectable via ``AGENT3_SHELL_BACKEND``.

        ``factory(ctx)`` receives ``{workspace, root_dir, env, virtual_mode,
        extra_rw, security}`` and returns a deepagents-compatible backend object.
        Built-in names (``local``, ``sandbox``) cannot be overridden.
        """
        self._require_permission("shell_backends")
        clean = str(name or "").strip().lower()
        if not re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,31}", clean):
            raise ValueError(f"invalid shell backend name {name!r}")
        if clean in {"local", "sandbox"}:
            raise ValueError(f"shell backend {clean!r} is reserved")
        if not callable(factory):
            raise TypeError("shell backend factory must be callable")
        self.shell_backends[clean] = factory

    def on(
        self,
        event: str,
        fn: Callable[[dict[str, Any]], Any] | None = None,
        matcher: str | None = None,
    ):
        self._require_permission("hooks")
        if event not in HOOK_EVENTS:
            raise ValueError(
                f"unknown hook event {event!r} (supported: {', '.join(sorted(HOOK_EVENTS))})"
            )

        def _register(f: Callable[[dict[str, Any]], Any]) -> Callable[[dict[str, Any]], Any]:
            self.hooks.append(PluginHook(event=event, fn=f, matcher=matcher, source=self._source))
            return f

        return _register(fn) if fn is not None else _register


def _register_plugin_api(
    module: Any,
    path: Path,
    workspace: Path | None,
    *,
    kind: str,
    name: str,
    source: str,
    features: dict[str, bool] | None = None,
    context: dict[str, Any] | None = None,
    permissions: set[str] | None = None,
) -> PluginAPI | None:
    """Build a PluginAPI from a loaded plugin module and run its ``register()``."""
    api = PluginAPI(
        source=source or f"{PLUGIN_DIR}/{path.name}",
        workspace=workspace,
        kind=kind,
        name=name or path.stem,
        features=features,
        context=context,
        permissions=permissions,
    )
    try:
        register = getattr(module, "register", None)
        if callable(register):
            register(api)
            return api
        hooks = getattr(module, "HOOKS", None)
        if isinstance(hooks, dict):
            for event, value in hooks.items():
                items = value if isinstance(value, (list, tuple)) else [value]
                for item in items:
                    if callable(item):
                        api.on(event, item)
                    elif isinstance(item, (list, tuple)) and len(item) == 2 and callable(item[1]):
                        api.on(event, item[1], matcher=item[0])
        else:
            legacy = {
                "PreToolUse": "pre_tool_use",
                "PostToolUse": "post_tool_use",
                "UserPromptSubmit": "user_prompt_submit",
            }
            for event, attr in legacy.items():
                fn = getattr(module, attr, None)
                if callable(fn):
                    api.on(event, fn)
    except Exception as exc:
        log.warning(
            "plugin: %s register() failed (%s: %s) — skipped", path, type(exc).__name__, exc
        )
        return None
    return api


def _load_one_plugin_api(
    path: Path,
    workspace: Path | None = None,
    *,
    kind: str = "workspace",
    name: str = "",
    source: str = "",
    features: dict[str, bool] | None = None,
    context: dict[str, Any] | None = None,
) -> PluginAPI | None:
    if kind == "builtin":
        # Builtin plugins ship inside the agent3 package, so import them under their real
        # dotted name: they stay ordinary modules (coverage sees them, module identity is
        # stable) instead of one-off anonymous loads.
        module_name = f"agent3.builtin_plugins.{path.stem}"
        try:
            module = importlib.import_module(module_name)
        except Exception as exc:
            log.warning(
                "plugin: %s failed to import (%s: %s) — skipped", path, type(exc).__name__, exc
            )
            return None
        return _register_plugin_api(
            module,
            path,
            workspace,
            kind=kind,
            name=name,
            source=source,
            features=features,
            context=context,
        )
    module_name = f"agent3_plugin_{kind}_{path.stem}"
    spec = importlib.util.spec_from_file_location(module_name, path)
    if spec is None or spec.loader is None:
        return None
    module = importlib.util.module_from_spec(spec)
    sys.modules[module_name] = module
    try:
        spec.loader.exec_module(module)
    except Exception as exc:
        sys.modules.pop(module_name, None)
        log.warning("plugin: %s failed to import (%s: %s) — skipped", path, type(exc).__name__, exc)
        return None
    return _register_plugin_api(
        module,
        path,
        workspace,
        kind=kind,
        name=name,
        source=source,
        features=features,
        context=context,
    )


def _load_one_plugin(path: Path, out: list[PluginHook]) -> None:
    """Back-compat wrapper for callers that only need the hook handlers."""
    api = _load_one_plugin_api(path, path.parent.parent)
    if api is not None:
        out.extend(h for h in api.hooks if h.event in HOOK_EVENTS)


def _builtin_plugin_dir() -> Path:
    return BUILTIN_PLUGIN_DIR


def _load_builtin_plugin_apis(
    workspace: Path | None,
    *,
    features: dict[str, bool] | None = None,
    context: dict[str, Any] | None = None,
) -> list[PluginAPI]:
    d = _builtin_plugin_dir()
    if not d.is_dir():
        return []
    out: list[PluginAPI] = []
    for p in sorted(d.glob("*.py")):
        if p.name.startswith("_") or p.name == "__init__.py":
            continue
        api = _load_one_plugin_api(
            p,
            workspace,
            kind="builtin",
            name=p.stem,
            source=f"builtin/{p.name}",
            features=features,
            context=context,
        )
        if api is not None:
            out.append(api)
    return out


def _load_workspace_plugin_apis(
    workspace: Path,
    *,
    features: dict[str, bool] | None = None,
    context: dict[str, Any] | None = None,
) -> list[PluginAPI]:
    d = Path(workspace) / PLUGIN_DIR
    if not d.is_dir():
        return []
    out: list[PluginAPI] = []
    for p in sorted(d.glob("*.py")):
        if p.name.startswith("_"):
            continue
        api = _load_one_plugin_api(
            p,
            Path(workspace),
            kind="workspace",
            name=p.stem,
            source=f"{PLUGIN_DIR}/{p.name}",
            features=features,
            context=context,
        )
        if api is not None:
            out.append(api)
    return out


def _truthy_env(name: str) -> bool:
    return str(os.environ.get(name, "")).strip().lower() in {"1", "true", "yes", "on"}


def _external_allowlist() -> set[str]:
    raw = os.environ.get(EXTERNAL_ALLOWLIST_ENV, "")
    return {part.strip() for part in raw.split(",") if part.strip()}


def _load_installed_plugin_apis(
    workspace: Path | None,
    *,
    features: dict[str, bool] | None = None,
    context: dict[str, Any] | None = None,
) -> list[PluginAPI]:
    """Load enabled plugins from ``$AGENT3_HOME/plugins/<name>/plugin.json``.

    Installed plugins are untrusted and default-off: the layer is only read when
    ``AGENT3_INSTALLED_PLUGINS=1`` and each manifest has ``enabled: true``.
    """
    if not _truthy_env("AGENT3_INSTALLED_PLUGINS"):
        return []
    from . import plugin_store

    out: list[PluginAPI] = []
    for entry in plugin_store.installed_entries():
        if not entry["valid"]:
            if entry["enabled"]:
                log.warning(
                    "installed plugin %r invalid — skipped: %s",
                    entry["name"],
                    "; ".join(entry.get("errors") or []),
                )
            continue
        if not entry["enabled"]:
            continue
        if entry.get("compat_errors"):
            log.warning(
                "installed plugin %r incompatible — skipped: %s",
                entry["name"],
                "; ".join(entry.get("compat_errors") or []),
            )
            continue
        name = entry["name"]
        d = Path(entry["dir"])
        entry_path = (d / str(entry.get("entry") or "plugin.py")).resolve()
        try:
            entry_path.relative_to(d.resolve())
        except ValueError:
            log.warning("installed plugin %r entry escapes plugin dir — skipped", name)
            continue
        if not entry_path.is_file():
            log.warning("installed plugin %r entry missing (%s) — skipped", name, entry_path)
            continue
        module_name = f"agent3_plugin_installed_{name}"
        spec = importlib.util.spec_from_file_location(module_name, entry_path)
        if spec is None or spec.loader is None:
            continue
        module = importlib.util.module_from_spec(spec)
        sys.modules[module_name] = module
        try:
            spec.loader.exec_module(module)
        except Exception as exc:
            sys.modules.pop(module_name, None)
            log.warning(
                "installed plugin %r failed to load (%s: %s) — skipped",
                name,
                type(exc).__name__,
                exc,
            )
            continue
        api = _register_plugin_api(
            module,
            entry_path,
            workspace,
            kind="installed",
            name=name,
            source=f"installed/{name}",
            features=features,
            context=context,
            permissions=set(entry.get("permissions") or []),
        )
        if api is not None:
            out.append(api)
    return out


def _load_external_plugin_apis(
    workspace: Path | None,
    *,
    features: dict[str, bool] | None = None,
    context: dict[str, Any] | None = None,
) -> list[PluginAPI]:
    if not _truthy_env(EXTERNAL_GATE_ENV):
        return []
    allow = _external_allowlist()
    if not allow:
        log.warning(
            "external plugins: %s is off (no allowlist in %s) — skipped",
            EXTERNAL_GATE_ENV,
            EXTERNAL_ALLOWLIST_ENV,
        )
        return []
    try:
        eps = importlib.metadata.entry_points(group=EXTERNAL_ENTRYPOINT_GROUP)
    except Exception as exc:
        log.warning("external plugins: entry_points failed (%s: %s)", type(exc).__name__, exc)
        return []
    out: list[PluginAPI] = []
    seen: set[str] = set()
    for ep in sorted(eps, key=lambda e: e.name):
        if ep.name in seen:
            log.warning("external plugin %r duplicated — later entry skipped", ep.name)
            continue
        seen.add(ep.name)
        if ep.name not in allow:
            log.warning(
                "external plugin %r is not in %s — skipped", ep.name, EXTERNAL_ALLOWLIST_ENV
            )
            continue
        try:
            module = ep.load()
        except Exception as exc:
            log.warning(
                "external plugin %r failed to load (%s: %s) — skipped",
                ep.name,
                type(exc).__name__,
                exc,
            )
            continue
        api = PluginAPI(
            source=f"external:{ep.name}",
            workspace=workspace,
            kind="external",
            name=ep.name,
            features=features,
            context=context,
        )
        try:
            register = getattr(module, "register", None)
            if not callable(register):
                raise TypeError("entry point module must define register(api)")
            register(api)
        except Exception as exc:
            log.warning(
                "external plugin %r register() failed (%s: %s) — skipped",
                ep.name,
                type(exc).__name__,
                exc,
            )
            continue
        out.append(api)
    return out


_SHADOW_WARNED: set[tuple[str, str]] = set()


def load_plugin_apis(
    workspace: Path | None,
    *,
    kinds: tuple[str, ...] = ("workspace",),
    features: dict[str, bool] | None = None,
    context: dict[str, Any] | None = None,
) -> list[PluginAPI]:
    """Load plugin APIs from the requested layers.

    Layers: ``builtin`` (shipped in ``agent3/builtin_plugins``), ``workspace``
    (``<workspace>/plugin/*.py``) and ``external`` (installed packages via the
    ``agent3.plugins`` entry-point group, gated by ``AGENT3_EXTERNAL_PLUGINS``
    plus ``AGENT3_EXTERNAL_PLUGIN_ALLOWLIST``).

    Higher layers cannot be shadowed by lower ones: the first plugin name in
    precedence order ``builtin > workspace > external`` wins; duplicates are
    skipped with a warning.
    """
    out: list[PluginAPI] = []
    seen: set[str] = set()
    for kind in kinds:
        if kind == "builtin":
            apis = _load_builtin_plugin_apis(workspace, features=features, context=context)
        elif kind == "workspace":
            apis = (
                []
                if workspace is None
                else _load_workspace_plugin_apis(
                    Path(workspace), features=features, context=context
                )
            )
        elif kind == "installed":
            apis = _load_installed_plugin_apis(workspace, features=features, context=context)
        elif kind == "external":
            apis = _load_external_plugin_apis(workspace, features=features, context=context)
        else:
            raise ValueError(f"unknown plugin kind {kind!r}")
        for api in apis:
            if api.name in seen:
                key = (api.name, api.source)
                if key not in _SHADOW_WARNED:
                    _SHADOW_WARNED.add(key)
                    log.warning(
                        "plugin %r from %s shadowed by an earlier layer — skipped",
                        api.name,
                        api.source,
                    )
                continue
            seen.add(api.name)
            out.append(api)
    return out


def load_plugins(
    workspace: Path,
    *,
    kinds: tuple[str, ...] = ("workspace",),
) -> list[PluginHook]:
    """Hook handlers registered by the requested plugin layers."""
    out: list[PluginHook] = []
    for api in load_plugin_apis(workspace, kinds=kinds):
        out.extend(h for h in api.hooks if h.event in HOOK_EVENTS)
    return out


def load_plugin_middleware_groups(
    workspace: Path,
    *,
    kinds: tuple[str, ...] = ("workspace",),
    only_default: bool = False,
    features: dict[str, bool] | None = None,
    context: dict[str, Any] | None = None,
) -> dict[str, list[Any]]:
    """Plugin middleware grouped by anchor (builtin ``outermost``; others after security)."""
    out: dict[str, list[Any]] = {anchor: [] for anchor in MIDDLEWARE_ANCHORS}
    for api in load_plugin_apis(workspace, kinds=kinds, features=features, context=context):
        for mw in api.middlewares:
            default_on, feature, anchor = api.middleware_meta.get(
                id(mw), (False, None, "after_security")
            )
            if only_default and not default_on:
                continue
            if feature is not None and features is not None and not features.get(feature, True):
                continue
            out.setdefault(anchor, []).append(mw)
    return out


def load_plugin_middlewares(
    workspace: Path,
    *,
    kinds: tuple[str, ...] = ("workspace",),
    only_default: bool = False,
    features: dict[str, bool] | None = None,
    context: dict[str, Any] | None = None,
    anchor: str | None = None,
) -> list[Any]:
    """Agent middleware instances registered by plugins (filtered like tools)."""
    groups = load_plugin_middleware_groups(
        workspace,
        kinds=kinds,
        only_default=only_default,
        features=features,
        context=context,
    )
    if anchor is not None:
        return list(groups.get(anchor, []))
    return [mw for group in groups.values() for mw in group]


def load_plugin_tools(
    workspace: Path,
    *,
    kinds: tuple[str, ...] = ("workspace",),
    only_default: bool = False,
    features: dict[str, bool] | None = None,
    context: dict[str, Any] | None = None,
    prompts_out: list[str] | None = None,
    deferred_out: list[str] | None = None,
) -> list[Any]:
    """LangChain tools registered by ``<workspace>/plugin/*.py``.

    ``only_default`` returns just tools marked ``default_on=True`` (used when
    ``AGENT3_PLUGIN_TOOLS`` is off, to preserve migrated default-on capabilities).
    ``features`` filters tools that declare a feature flag (e.g. ``browser``).
    """
    out: list[Any] = []
    for api in load_plugin_apis(workspace, kinds=kinds, features=features, context=context):
        if prompts_out is not None:
            prompts_out.extend(api.prompts)
        for tool in api.tools:
            default_on, feature = api.tool_meta.get(id(tool), (False, None))
            if only_default and not default_on:
                continue
            if feature is not None and features is not None and not features.get(feature, True):
                continue
            if deferred_out is not None and id(tool) in api.tool_deferred:
                nm = str(getattr(tool, "name", "") or getattr(tool, "__name__", "")).strip()
                if nm:
                    deferred_out.append(nm)
            out.append(tool)
    return out


# -- dispatch ------------------------------------------------------------------


def _record(event: str, tool_name: str, out: Outcome, source: str = HOOKS_FILE) -> None:
    """Emit an observability event for a blocking hook (never raises)."""
    try:
        from ..infra import obs

        obs.record(
            "hook",
            event=event,
            tool=tool_name,
            source=source,
            blocked=True,
            reason=out.reason[:200],
        )
    except Exception:
        pass


def _locked_skill_violation(
    tool_name: str, tool_input: dict[str, Any], workspace: Path
) -> str | None:
    """Block file mutations targeting a locked skill in the workspace tree."""
    try:
        from ..infra import config
        from .skills import locked_skill_names

        locked = locked_skill_names(config.user_skills_dir())
    except Exception:
        return None
    if not locked:
        return None
    locked_set = set(locked)
    if tool_name in {"write_file", "edit_file", "delete"}:
        raw = tool_input.get("file_path") or tool_input.get("path")
        if not raw:
            return None
        target = str(raw).replace("\\", "/")
        parts = target.split("/")
        for idx, part in enumerate(parts[:-1]):
            if part == "skills" and parts[idx + 1] in locked_set:
                return f"skill '{parts[idx + 1]}' is locked (unlock it with curator unlock)"
        return None
    if tool_name == "execute":
        cmd = str(tool_input.get("command") or "")
        if not cmd:
            return None
        write_markers = ("rm ", "mv ", "cp ", "sed -i", "tee ", ">", "truncate", "touch ")
        if not any(marker in cmd for marker in write_markers):
            return None
        for name in locked:
            if f"skills/{name}" in cmd:
                return f"skill '{name}' is locked (unlock it with curator unlock)"
    return None


def dispatch(event: str, payload: dict[str, Any], workspace: Path) -> Outcome:
    """Run every command hook and plugin handler registered for ``event``."""
    out = Outcome()
    if event not in HOOK_EVENTS:
        return out
    workspace = Path(workspace)
    base = {"hook_event_name": event, "event": event, "cwd": str(workspace)}
    base.update(payload)
    tool_name = str(base.get("tool_name") or "")
    if event == "PreToolUse":
        lock_reason = _locked_skill_violation(tool_name, base.get("tool_input") or {}, workspace)
        if lock_reason:
            out.blocked = True
            out.reason = lock_reason
            _record(event, tool_name, out, source="skill-lock")
            return out
    for hook in load_command_hooks(workspace):
        if hook.event != event or (
            event != "UserPromptSubmit" and not _matches(hook.matcher, tool_name)
        ):
            continue
        _run_command_hook(hook, base, workspace, out)
        if out.blocked:
            _record(event, tool_name, out)
            return out
    for plugin_hook in load_plugins(workspace, kinds=ALL_PLUGIN_KINDS):
        if plugin_hook.event != event or (
            event != "UserPromptSubmit" and not _matches(plugin_hook.matcher, tool_name)
        ):
            continue
        try:
            decision = plugin_hook.fn(dict(base))
        except Exception as exc:
            log.warning(
                "plugin: %s handler for %s raised %s: %s",
                plugin_hook.source,
                event,
                type(exc).__name__,
                exc,
            )
            continue
        _apply(out, decision)
        if out.blocked:
            log.info("plugin: %s blocked %s tool=%s", plugin_hook.source, event, tool_name)
            _record(event, tool_name, out, source=plugin_hook.source)
            return out
    if out.extra or out.updated_input:
        log.info(
            "hooks: event=%s tool=%s extra=%d updated_input=%s",
            event,
            tool_name or "-",
            len(out.extra),
            bool(out.updated_input),
        )
    return out


# -- middleware ----------------------------------------------------------------


def make_hooks_middleware(workspace: Path) -> Any:
    """LangChain AgentMiddleware enforcing PreToolUse / PostToolUse hooks."""
    from langchain.agents.middleware.types import AgentMiddleware
    from langchain_core.messages import ToolMessage

    ws = Path(workspace)

    class HooksMiddleware(AgentMiddleware):  # type: ignore[misc,valid-type]
        def __init__(self) -> None:
            super().__init__()
            self.tools = []

        def wrap_tool_call(self, request, handler):
            tool_call = request.tool_call
            tool_name = tool_call["name"]
            args = tool_call.get("args") or {}
            pre = dispatch("PreToolUse", {"tool_name": tool_name, "tool_input": args}, ws)
            if pre.blocked:
                return ToolMessage(
                    content=f"Blocked by hook ({tool_name}): {pre.reason}",
                    tool_call_id=tool_call["id"],
                    name=tool_name,
                    status="error",
                )
            if pre.updated_input is not None:
                tool_call = {**tool_call, "args": pre.updated_input}
                request = request.override(tool_call=cast("ToolCall", tool_call))
            result = handler(request)
            text = str(getattr(result, "content", ""))
            post = dispatch(
                "PostToolUse",
                {
                    "tool_name": tool_name,
                    "tool_input": tool_call.get("args") or {},
                    "tool_response": text[:20000],
                },
                ws,
            )
            if post.blocked:
                return ToolMessage(
                    content=f"Blocked by PostToolUse hook ({tool_name}): {post.reason}",
                    tool_call_id=tool_call["id"],
                    name=tool_name,
                    status="error",
                )
            extra = "\n".join(filter(None, [pre.text(), post.text()]))
            if extra and isinstance(result, ToolMessage):
                result = result.model_copy(
                    update={"content": f"{result.content}\n\n[hook] {extra}"}
                )
            return result

    return HooksMiddleware()
