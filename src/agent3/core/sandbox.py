"""Opt-in per-command kernel sandbox for the ``execute`` tool.

Enabled with ``AGENT3_SANDBOX=1`` (or ``DeepAgentsSubstrate(sandbox=True)``).  Each shell
command runs in fresh Linux namespaces via ``unshare``: user (mapped root), mount, net
(loopback only — no egress), pid, uts, ipc.  Inside the namespace the host root is
remounted read-only, then the workspace (plus ``AGENT3_SANDBOX_RW`` colon-separated paths)
is bind-mounted read-write; ``HOME``/``TMPDIR`` point at the workspace.

Limits (honest): reads of the host filesystem (read-only) remain possible; device nodes
under /dev are not masked; kernel exploits are out of scope.  If user namespaces are
unavailable the backend refuses to run (fail-closed) instead of silently running
unsandboxed.
"""

from __future__ import annotations

import logging
import os
import shlex
import shutil
import subprocess
from functools import lru_cache
from pathlib import Path
from typing import Any

from ..infra import config

log = logging.getLogger("agent3.sandbox")

TRUTHY = ("1", "true", "yes", "on")
ENV_ENABLE = "AGENT3_SANDBOX"
ENV_RW = "AGENT3_SANDBOX_RW"
ENV_NET = "AGENT3_SANDBOX_NET"


def sandbox_enabled() -> bool:
    return str(config.env(ENV_ENABLE, "")).strip().lower() in TRUTHY


def sandbox_net_isolated() -> bool:
    """Whether to create a new network namespace (no egress); default on."""
    raw = str(config.env(ENV_NET, "") or "").strip().lower()
    return raw not in ("0", "false", "no", "off", "host")


@lru_cache(maxsize=1)
def sandbox_available() -> bool:
    """True when ``unshare --user --map-root-user`` works in this environment."""
    if shutil.which("unshare") is None:
        return False
    try:
        r = subprocess.run(
            ["unshare", "--user", "--map-root-user", "true"],
            capture_output=True,
            timeout=5,
            check=False,
        )
        return r.returncode == 0
    except Exception:
        return False


def ensure_sandbox_supported() -> None:
    if not sandbox_available():
        raise RuntimeError(
            "sandbox requested but unprivileged user namespaces (unshare) are unavailable; "
            "refusing to run unsandboxed (unset AGENT3_SANDBOX or enable userns)"
        )


def extra_rw_paths() -> list[Path]:
    raw = str(config.env(ENV_RW, "") or "").strip()
    if not raw:
        return []
    out: list[Path] = []
    for raw_item in raw.split(os.pathsep):
        item = raw_item.strip()
        if not item:
            continue
        p = Path(item).expanduser()
        if p.is_dir() and p.resolve() != Path("/"):
            out.append(p.resolve())
    return out


def wrap_command(
    command: str,
    workspace: Path | str,
    *,
    extra_rw: list[Path] | tuple[Path, ...] = (),
    net: bool = True,
) -> str:
    """Wrap a shell command in the namespace sandbox (returns a shell command string)."""
    ws = Path(workspace).expanduser().resolve()
    if not ws.is_dir():
        raise FileNotFoundError(f"sandbox workspace not found: {ws}")
    q = shlex.quote
    writable: list[Path] = [ws]
    for p in extra_rw:
        rp = Path(p).expanduser().resolve()
        if rp.is_dir() and rp not in writable and rp != Path("/"):
            writable.append(rp)
    parts = ["mount -o remount,bind,ro / 2>/dev/null || true"]
    for p in writable:
        parts.append(f"mount --bind {q(str(p))} {q(str(p))} 2>/dev/null || true")
        parts.append(f"mount -o remount,bind,rw {q(str(p))} 2>/dev/null || true")
    parts.append(f"cd {q(str(ws))}")
    parts.append(f"export HOME={q(str(ws))}")
    parts.append(f"export TMPDIR={q(str(ws))}")
    # keep git usable while HOME points at the sandboxed workspace: read-only host config +
    # explicit credential-store file (both already readable as the same user inside userns).
    home = Path(os.environ.get("HOME") or Path.home())
    gitconfig = home / ".gitconfig"
    if gitconfig.is_file():
        parts.append(f"export GIT_CONFIG_GLOBAL={q(str(gitconfig))}")
    credentials = home / ".git-credentials"
    if credentials.is_file():
        parts.append("export GIT_CONFIG_COUNT=2")
        parts.append("export GIT_CONFIG_KEY_0=credential.helper")
        parts.append("export GIT_CONFIG_VALUE_0=")
        parts.append("export GIT_CONFIG_KEY_1=credential.helper")
        parts.append(f"export GIT_CONFIG_VALUE_1={q(f'store --file={credentials}')}")
    parts.append("export GIT_TERMINAL_PROMPT=0")
    parts.append(f"exec sh -c {q(command)}")
    setup = "; ".join(parts)
    flags = ["--user", "--map-root-user", "--mount", "--pid", "--fork", "--uts", "--ipc"]
    if net:
        flags.append("--net")
    flags.append("--mount-proc")
    return f"unshare {' '.join(flags)} sh -c {q(setup)}"


def _make_backend_class() -> Any:
    from deepagents.backends.local_shell import LocalShellBackend

    class SandboxedShellBackend(LocalShellBackend):
        """LocalShellBackend whose ``execute`` runs commands inside the namespace sandbox."""

        def __init__(
            self,
            root_dir: str | Path | None = None,
            *,
            extra_rw: list[Path] | tuple[Path, ...] = (),
            net: bool = True,
            **kwargs: Any,
        ) -> None:
            super().__init__(root_dir=root_dir, **kwargs)
            self._sbx_workspace = Path(self.cwd).resolve()
            self._sbx_extra_rw = [Path(p).expanduser().resolve() for p in extra_rw]
            self._sbx_net = bool(net)

        def _execute(self, command: str, *, timeout: int | None, cancellation_event: Any = None):
            if not command or not isinstance(command, str):
                return super()._execute(
                    command, timeout=timeout, cancellation_event=cancellation_event
                )
            wrapped = wrap_command(
                command,
                self._sbx_workspace,
                extra_rw=self._sbx_extra_rw,
                net=self._sbx_net,
            )
            return super()._execute(wrapped, timeout=timeout, cancellation_event=cancellation_event)

    return SandboxedShellBackend


class _LazySandboxedShellBackend:
    """Deferred import wrapper so importing agent3.core.sandbox never imports deepagents."""

    _cls: Any = None

    @classmethod
    def cls(cls) -> Any:
        if cls._cls is None:
            cls._cls = _make_backend_class()
        return cls._cls

    def __call__(self, *args: Any, **kwargs: Any) -> Any:
        return self.cls()(*args, **kwargs)


SandboxedShellBackend: Any = _LazySandboxedShellBackend()


__all__ = [
    "ENV_ENABLE",
    "ENV_NET",
    "ENV_RW",
    "SandboxedShellBackend",
    "ensure_sandbox_supported",
    "extra_rw_paths",
    "sandbox_available",
    "sandbox_enabled",
    "sandbox_net_isolated",
    "wrap_command",
]
