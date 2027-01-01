"""Desktop control plugin (trycua/cua's cua-driver) for agent³.

Registers the ``computer_use`` LangChain tool only when both
``AGENT3_PLUGIN_TOOLS=1`` (the plugin-tools gate) and
``AGENT3_COMPUTER_USE=1`` (this capability's default-off gate) are set.
Security policy still lives in agent³ core: strict denies, standard/system
require approval, off allows. The heavy lifting is done by the external
``cua-driver`` binary (trycua/cua); this file is only the agent-side adapter,
so normal changes to this tool do not touch agent³ core.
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
        raise RuntimeError("cua-driver not found (install cua-driver or set AGENT3_CUA_DRIVER)")
    cmd = [str(driver), "call", name, json.dumps(payload, ensure_ascii=False)]
    shot = Path(screenshot_out).expanduser() if screenshot_out else None
    if shot is not None:
        shot.parent.mkdir(parents=True, exist_ok=True)
        cmd += ["--screenshot-out-file", str(shot)]
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, check=False)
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
        except Exception as exc:
            return f"computer_use error: {type(exc).__name__}: {exc}"
        text = res.get("output") or "(no output)"
        if res.get("screenshot"):
            text += f"\nMEDIA:{res['screenshot']}"
        return text

    return [computer_use_tool]


def register(api):
    if not computer_use_enabled():
        return
    for tool in make_computer_use_tools(getattr(api, "workspace", None)):
        api.register_tool(tool)


__all__ = [
    "ACTION_RE",
    "call_cua",
    "computer_use_enabled",
    "driver_path",
    "make_computer_use_tools",
    "register",
]
