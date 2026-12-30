"""Deferred self-restart: a restart must never kill an in-flight reply.

A gateway restart in the middle of a turn throws that turn away — its tool results and
its reply are gone and the user sees silence.  The old workaround (``systemd-run
--on-active=25 systemctl restart``) was a race: if the turn took longer than the grace
period, the process died anyway.

Instead, a turn only *asks* for the restart (:func:`request_restart`, exposed to the
model as the ``request_restart`` tool).  The request is queued in this module and the
gateway spawns the restart from :func:`flush_pending_restart`, which runs **after** the
reply has been delivered:

* IM channel: the processor's event-stream finalizer (``aclose`` after ``COMPLETED``),
* cron push: right after ``push_text`` returned,
* A2A: right after the JSON response was written.

Environment:
  AGENT3_RESTART_UNIT   systemd unit to restart (default ``agent3-gateway``)
  AGENT3_RESTART_DELAY  grace period in seconds between "reply sent" and the restart
                        (default ``1.5``)
  AGENT3_RESTART_DRY=1  log the command instead of running it (tests / dry runs)
"""

from __future__ import annotations

import logging
import os
import shlex
import shutil
import subprocess
import threading
import time
from pathlib import Path
from typing import Any, Callable

log = logging.getLogger("agent3.restart")

_LOCK = threading.Lock()
_pending: dict[str, Any] | None = None
DEFAULT_UNIT = "agent3-gateway"
DEFAULT_DELAY = 1.5


# -- configuration ---------------------------------------------------------------
def restart_unit() -> str:
    """The systemd unit this process serves (``AGENT3_RESTART_UNIT``)."""
    return (os.environ.get("AGENT3_RESTART_UNIT") or DEFAULT_UNIT).strip() or DEFAULT_UNIT


def restart_delay() -> float:
    """Seconds between "reply delivered" and the restart (``AGENT3_RESTART_DELAY``)."""
    raw = (os.environ.get("AGENT3_RESTART_DELAY") or "").strip()
    try:
        return max(0.0, float(raw)) if raw else DEFAULT_DELAY
    except ValueError:
        return DEFAULT_DELAY


def _dry_run() -> bool:
    return (os.environ.get("AGENT3_RESTART_DRY") or "").strip().lower() in (
        "1",
        "true",
        "yes",
        "on",
    )


# -- queue -----------------------------------------------------------------------
def request_restart(reason: str = "") -> str:
    """Queue a restart of the gateway service; it fires after this reply is delivered."""
    global _pending
    with _LOCK:
        if _pending is not None:
            return "重启已经在队列里了：这条回复发出后执行，不用重复请求。"
        _pending = {"reason": reason or "", "ts": time.time()}
    unit = restart_unit()
    log.info(
        "restart queued unit=%s reason=%s (deferred until the reply is delivered)",
        unit,
        reason or "-",
    )
    return (
        f"已排队：这条回复发出后执行 `systemctl restart {unit}`。"
        "当前回合不会被打断，这条回复也不会丢；请在回复里说明重启后要做的验证。"
    )


def pending_restart() -> dict[str, Any] | None:
    """A copy of the queued restart request, or ``None``."""
    with _LOCK:
        return dict(_pending) if _pending is not None else None


def cancel_restart() -> bool:
    """Drop a queued restart (used by tests; a turn may also abort its own request)."""
    global _pending
    with _LOCK:
        had, _pending = _pending is not None, None
    return had


# -- execution -------------------------------------------------------------------
def systemd_run_available() -> bool:
    """True when a transient unit can be scheduled (systemd is PID 1 and systemd-run exists)."""
    return Path("/run/systemd/system").is_dir() and bool(shutil.which("systemd-run"))


def restart_command(unit: str | None = None, delay: float | None = None) -> list[str]:
    """The command that performs the restart *in a detached unit* (survives our own stop)."""
    unit = unit or restart_unit()
    delay = restart_delay() if delay is None else delay
    if systemd_run_available():
        # A transient unit lives outside our cgroup, so killing this process cannot
        # cancel the restart it is about to perform.
        name = f"{unit}-restart-{os.getpid()}-{int(time.time())}"
        return [
            "systemd-run",
            f"--on-active={delay:g}",
            f"--unit={name}",
            "--collect",
            "/bin/systemctl",
            "restart",
            unit,
        ]
    return ["/bin/sh", "-c", f"sleep {delay:g}; systemctl restart {shlex.quote(unit)}"]


def _spawn(cmd: list[str]) -> None:
    subprocess.Popen(  # noqa: S603  (fixed argv, no shell unless it is our own /bin/sh -c)
        cmd,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
        close_fds=True,
    )


def flush_pending_restart(*, spawn: Callable[[list[str]], None] | None = None) -> bool:
    """Spawn the queued restart, if any.  Call only once the reply has been delivered.

    Returns ``True`` when a restart was launched (or would have been, in dry-run mode).
    """
    global _pending
    with _LOCK:
        request, _pending = _pending, None
    if request is None:
        return False
    unit, delay = restart_unit(), restart_delay()
    cmd = restart_command(unit, delay)
    log.info(
        "restart flush unit=%s delay=%.1fs reason=%s cmd=%s",
        unit,
        delay,
        request.get("reason") or "-",
        " ".join(cmd),
    )
    if _dry_run():
        return True
    try:
        (spawn or _spawn)(cmd)
    except Exception:  # noqa: BLE001  (a failed spawn must not break the turn)
        log.exception("restart spawn failed unit=%s", unit)
        return False
    return True


# -- model-facing tool -------------------------------------------------------------
def make_restart_tools() -> list[Any]:
    """LangChain tool ``request_restart`` for the gateway processor."""
    try:
        from langchain_core.tools import tool
    except Exception:  # noqa: BLE001  (optional at import time)
        return []

    @tool("request_restart")
    def _request_restart(reason: str = "") -> str:
        """Restart the gateway service AFTER this reply is delivered.

        Use this instead of `systemctl restart agent3-gateway` in the shell: a shell
        restart kills the in-flight turn and swallows the reply. This tool only queues
        the restart; the gateway performs it once your answer has been sent.
        """
        return request_restart(reason)

    return [_request_restart]
