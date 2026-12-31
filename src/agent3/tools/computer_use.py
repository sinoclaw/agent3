"""Desktop control via cua-driver (opt-in).

The tool is registered only when ``computer_use=True`` on the substrate or
``AGENT3_COMPUTER_USE=1`` is set (default off).  Security policy: ``strict`` denies it,
``standard``/``system`` always ask the user for approval, ``off`` allows (explicit opt-out).

Driver resolution: ``AGENT3_CUA_DRIVER`` → ``cua-driver`` on PATH →
``~/.hermes/tools/cua-driver-*/cua-driver`` (newest).  A missing daemon is reported with
the exact ``cua-driver serve`` hint; nothing is auto-started.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
from pathlib import Path
from typing import Any

ACTION_RE = re.compile(r"^[a-z][a-z0-9_]{1,48}$")
TRUTHY = ("1", "true", "yes", "on")


def computer_use_enabled() -> bool:
    return str(os.environ.get("AGENT3_COMPUTER_USE", "")).strip().lower() in TRUTHY


def driver_path() -> Path | None:
    explicit = str(os.environ.get("AGENT3_CUA_DRIVER", "")).strip()
    if explicit:
        p = Path(explicit).expanduser()
        return p if p.is_file() else None
    found = shutil.which("cua-driver")
    if found:
        return Path(found)
    candidates = sorted(
        Path.home().glob(".hermes/tools/cua-driver-*/cua-driver"),
        key=lambda p: (p.stat().st_mtime if p.exists() else 0, str(p)),
    )
    for p in reversed(candidates):
        if p.is_file():
            return p
    return None


def _daemon_hint(driver: Path) -> str:
    return f"cua-driver daemon is not running; start it with: {driver} serve"


def call_cua(
    action: str,
    args: dict[str, Any] | None = None,
    *,
    screenshot_out: str | Path | None = None,
    timeout: float = 60.0,
) -> dict[str, Any]:
    """Invoke one cua-driver MCP tool through the local daemon; returns output text/path."""
    name = str(action or "").strip()
    if not ACTION_RE.match(name):
        raise ValueError(f"invalid computer_use action: {action!r}")
    payload = args if isinstance(args, dict) else {}
    driver = driver_path()
    if driver is None:
        raise RuntimeError(
            "cua-driver not found (install cua-driver or set AGENT3_CUA_DRIVER)"
        )
    cmd = [str(driver), "call", name, json.dumps(payload, ensure_ascii=False)]
    shot = Path(screenshot_out).expanduser() if screenshot_out else None
    if shot is not None:
        shot.parent.mkdir(parents=True, exist_ok=True)
        cmd += ["--screenshot-out-file", str(shot)]
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired as exc:
        raise TimeoutError(f"computer_use {name} timed out after {timeout:g}s") from exc
    stderr = (proc.stderr or "").strip()
    stdout = (proc.stdout or "").strip()
    if proc.returncode != 0:
        msg = stderr or stdout or f"exit {proc.returncode}"
        if "daemon is not running" in msg.lower():
            raise RuntimeError(_daemon_hint(driver))
        raise RuntimeError(f"cua-driver call failed (rc={proc.returncode}): {msg[:400]}")
    return {
        "output": stdout,
        "screenshot": str(shot) if shot is not None and shot.is_file() else "",
    }


def _inside(path: Path, root: Path) -> bool:
    try:
        p = path.expanduser().resolve()
        r = root.expanduser().resolve()
    except OSError:
        return False
    return p == r or r in p.parents


def make_computer_use_tools(workspace: Path | str | None = None) -> list[Any]:
    from langchain_core.tools import tool

    root = Path(workspace).expanduser().resolve() if workspace else None

    @tool("computer_use")
    def computer_use_tool(
        action: str,
        params: dict[str, Any] | None = None,
        screenshot_path: str = "",
    ) -> str:
        """Control the desktop through the local cua-driver (screenshots, mouse, keyboard, apps).

        action: a cua-driver tool name, e.g. 'list_apps', 'list_windows', 'get_window_state',
        'click', 'type_text', 'key_press', 'scroll', 'drag', 'screenshot'. Input actions require
        user approval. params: JSON object passed to the driver. screenshot_path: optional path
        inside the workspace where an image returned by the action is saved (returns MEDIA:<path>).
        """
        shot: Path | None = None
        if screenshot_path:
            if root is None:
                return "computer_use error: screenshot_path requires a workspace"
            shot = Path(screenshot_path).expanduser()
            if not shot.is_absolute():
                shot = root / shot
            if not _inside(shot, root):
                return "computer_use error: screenshot_path must be inside the workspace"
        try:
            res = call_cua(action, params or {}, screenshot_out=shot)
        except Exception as exc:  # noqa: BLE001
            return f"computer_use error: {type(exc).__name__}: {exc}"
        text = res.get("output") or "(no output)"
        if res.get("screenshot"):
            text += f"\nMEDIA:{res['screenshot']}"
        return text

    return [computer_use_tool]


__all__ = [
    "ACTION_RE",
    "call_cua",
    "computer_use_enabled",
    "driver_path",
    "make_computer_use_tools",
]
