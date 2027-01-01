"""Shell backend provider point for the ``execute`` tool.

``DeepAgentsSubstrate`` uses deepagents' ``LocalShellBackend`` by default.  A
workspace plugin may register a stronger shell backend (SWE-ReX, microsandbox,
a remote runtime, ...) from ``plugin/<name>.py``::

    def register(api):
        def factory(ctx):
            from my_sdk import Runtime
            return Runtime(workspace=ctx["workspace"], ...)
        api.register_shell_backend("my-backend", factory)

Select it with ``AGENT3_SHELL_BACKEND=my-backend``.  Builtins are ``local``
(deepagents' LocalShellBackend) and ``sandbox`` (agent3's namespace sandbox).
An explicitly selected backend that cannot be resolved fails closed; we never
silently fall back to the host shell.
"""

from __future__ import annotations

import logging
import os
from collections.abc import Callable
from pathlib import Path
from typing import Any

log = logging.getLogger(__name__)

BUILTIN_BACKENDS = ("local", "sandbox")


class ShellBackendError(RuntimeError):
    """The requested shell backend is unknown, unavailable, or failed to build."""


def _truthy(value: object) -> bool:
    return str(value or "").strip().lower() in {"1", "true", "yes", "on"}


def requested_backend(override: str | None = None) -> str:
    if override:
        return str(override).strip().lower() or "local"
    raw = os.environ.get("AGENT3_SHELL_BACKEND", "").strip().lower()
    return raw or "local"


def _sandbox_requested(sandbox: bool) -> bool:
    return bool(sandbox) or _truthy(os.environ.get("AGENT3_SANDBOX", ""))


def _plugin_backends(workspace: Path) -> dict[str, tuple[Callable[[dict[str, Any]], Any], str]]:
    from .hooks import load_plugin_apis

    found: dict[str, tuple[Callable[[dict[str, Any]], Any], str]] = {}
    for api in load_plugin_apis(Path(workspace), kinds=("builtin", "workspace", "external")):
        for name, factory in api.shell_backends.items():
            if name in BUILTIN_BACKENDS:
                log.warning(
                    "plugin %s tried to override built-in shell backend %r — ignored",
                    api.source,
                    name,
                )
                continue
            found[name] = (factory, api.source)
    return found


def _sandbox_backend(workspace: Path, extra_rw: list[Path] | None = None) -> Any:
    from .sandbox import SandboxedShellBackend, ensure_sandbox_supported, extra_rw_paths
    from .substrate import shell_env

    ensure_sandbox_supported()
    return SandboxedShellBackend(
        root_dir=str(workspace),
        virtual_mode=True,
        env=shell_env(),
        extra_rw=list(extra_rw) if extra_rw is not None else extra_rw_paths(),
    )


def resolve_shell_backend(
    workspace: Path,
    *,
    sandbox: bool = False,
    security: str = "standard",
    requested: str | None = None,
    extra_rw: list[Path] | None = None,
) -> tuple[Any | None, str]:
    """Return ``(backend, label)`` for ``workspace``.

    ``backend is None`` means deepagents' default ``LocalShellBackend``.
    ``security == "strict"`` is handled by the substrate's FilesystemBackend and
    never reaches here in normal builds, but returns no shell backend defensively.
    """
    if security == "strict":
        return None, "filesystem-strict"
    workspace = Path(workspace)
    name = requested_backend(requested)
    sandbox_on = _sandbox_requested(sandbox)
    if name == "sandbox" or (name == "local" and sandbox_on):
        return _sandbox_backend(workspace, extra_rw), "sandbox"
    if name == "local":
        return None, "local"
    plugins = _plugin_backends(workspace)
    if name not in plugins:
        available = ", ".join([*BUILTIN_BACKENDS, *sorted(plugins)]) or "local"
        raise ShellBackendError(
            f"AGENT3_SHELL_BACKEND={name!r} is not available "
            f"(available: {available}). Refusing to fall back to the host shell."
        )
    factory, source = plugins[name]
    from .substrate import shell_env

    ctx: dict[str, Any] = {
        "workspace": workspace,
        "root_dir": str(workspace),
        "env": shell_env(),
        "virtual_mode": True,
        "extra_rw": list(extra_rw or []),
        "security": security,
    }
    try:
        backend = factory(ctx)
    except Exception as exc:
        raise ShellBackendError(
            f"shell backend plugin {source} ({name!r}) failed to build: "
            f"{type(exc).__name__}: {exc}"
        ) from exc
    if backend is None or not callable(getattr(backend, "execute", None)):
        raise ShellBackendError(
            f"shell backend plugin {source} ({name!r}) did not return an object with execute()"
        )
    log.info("shell backend: %s (plugin %s)", name, source)
    return backend, f"plugin:{name}"
