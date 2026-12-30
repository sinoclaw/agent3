"""Live turn progress — what the running turn is doing *right now* (for chat feedback).

A turn can run for minutes (many model calls + tools).  The IM gateway reads
:class:`TurnProgress` from the turn thread and posts a periodic
``⏳ 正在处理——N 分钟`` heartbeat, and mid-run steering acknowledgments quote the
current step/tool.  Nothing here is persisted; it is per-turn in-memory state.
"""

from __future__ import annotations

import os
import threading
import time
from typing import Any

#: default heartbeat interval in seconds (Hermes' ``gateway_notify_interval`` default is 180)
DEFAULT_HEARTBEAT_SECONDS = 180.0

#: default per-turn deadline in seconds (``AGENT3_TURN_TIMEOUT_SECONDS``; Hermes'
#: ``agent.gateway_timeout`` default is 1800).  ``0`` disables the deadline.
DEFAULT_TURN_TIMEOUT_SECONDS = 1800.0


class TurnTimeout(RuntimeError):
    """Raised inside the graph when a turn exceeds its deadline (watchdog)."""


class TurnAborted(RuntimeError):
    """Raised inside the graph when the kill switch stopped this turn (``/stop``)."""


def turn_timeout_seconds() -> float:
    """``AGENT3_TURN_TIMEOUT_SECONDS`` (default 1800; ``0`` disables the watchdog)."""
    raw = str(os.environ.get("AGENT3_TURN_TIMEOUT_SECONDS", "") or "").strip()
    if not raw:
        return DEFAULT_TURN_TIMEOUT_SECONDS
    try:
        value = float(raw)
    except ValueError:
        return DEFAULT_TURN_TIMEOUT_SECONDS
    return max(0.0, value)


def heartbeat_seconds() -> float:
    """``AGENT3_HEARTBEAT_SECONDS`` (default 180; ``0`` disables heartbeats)."""
    raw = str(os.environ.get("AGENT3_HEARTBEAT_SECONDS", "") or "").strip()
    if not raw:
        return DEFAULT_HEARTBEAT_SECONDS
    try:
        value = float(raw)
    except ValueError:
        return DEFAULT_HEARTBEAT_SECONDS
    return max(0.0, value)


class TurnProgress:
    """Thread-safe snapshot of the active turn's progress (updated by middleware)."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._started = 0.0
        self._iteration = 0
        self._max_turns = 0
        self._activity = ""
        self._timeout = 0.0
        self._abort_reason = ""

    def reset(self, max_turns: int = 0, timeout: float | None = None) -> None:
        """Start a new turn (``timeout`` is the watchdog deadline in seconds, 0 = off)."""
        with self._lock:
            self._started = time.time()
            self._iteration = 0
            self._max_turns = int(max_turns or 0)
            self._activity = "preparing"
            self._timeout = float(timeout or 0.0)
            self._abort_reason = ""

    # -- kill switch -----------------------------------------------------------
    def request_abort(self, reason: str = "") -> None:
        """Ask this turn to stop at the next model/tool boundary (``/stop``)."""
        with self._lock:
            self._abort_reason = str(reason or "stopped by the kill switch")

    def clear_abort(self) -> None:
        with self._lock:
            self._abort_reason = ""

    def aborting(self) -> bool:
        with self._lock:
            return bool(self._abort_reason)

    def check_abort(self) -> None:
        """Raise :class:`TurnAborted` when an abort was requested (cooperative)."""
        with self._lock:
            reason = self._abort_reason
        if reason:
            raise TurnAborted(reason)

    def check_stop(self) -> None:
        """Both cooperative stop conditions, checked at model/tool call boundaries."""
        self.check_abort()
        self.check_deadline()

    def over_deadline(self) -> bool:
        """True when the turn has been running longer than its watchdog deadline."""
        with self._lock:
            started, timeout = self._started, getattr(self, "_timeout", 0.0)
        return bool(started and timeout > 0 and (time.time() - started) > timeout)

    def check_deadline(self) -> None:
        """Raise :class:`TurnTimeout` when the deadline has passed (cooperative watchdog)."""
        if self.over_deadline():
            snap = self.snapshot()
            minutes = max(1, int(float(snap.get("elapsed") or 0) // 60))
            raise TurnTimeout(
                f"turn exceeded the {minutes}-minute deadline (AGENT3_TURN_TIMEOUT_SECONDS)"
            )

    def on_api_call(self, iteration: int, max_turns: int) -> None:
        """A model API call just started (iteration is 1-based)."""
        with self._lock:
            self._iteration = int(iteration)
            self._max_turns = int(max_turns or 0)
            self._activity = f"starting API call #{int(iteration)}"

    def on_tool_start(self, tool_name: str) -> None:
        """A tool call just started."""
        with self._lock:
            self._activity = f"running: {tool_name}"

    def on_tool_end(self, tool_name: str = "") -> None:  # noqa: ARG002
        """A tool call finished — the next model call will replace the activity."""
        with self._lock:
            if self._activity.startswith("running: "):
                self._activity = f"finished: {tool_name or self._activity[9:]}"

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            started = self._started
            iteration, max_turns, activity = self._iteration, self._max_turns, self._activity
        elapsed = max(0.0, time.time() - started) if started else 0.0
        return {
            "iteration": iteration,
            "max_turns": max_turns,
            "activity": activity or "working",
            "elapsed": elapsed,
        }


def format_heartbeat(snap: dict[str, Any]) -> str:
    """``⏳ 正在处理——3 分钟，第 12/150 步，starting API call #12``."""
    minutes = max(1, int(float(snap.get("elapsed") or 0) // 60))
    detail = ""
    iteration = int(snap.get("iteration") or 0)
    max_turns = int(snap.get("max_turns") or 0)
    if iteration and max_turns:
        detail += f"，第 {iteration}/{max_turns} 步"
    activity = str(snap.get("activity") or "").strip()
    if activity:
        detail += f"，{activity}"
    return f"⏳ 正在处理——{minutes} 分钟{detail}"


def format_redirect(snap: dict[str, Any]) -> str:
    """Acknowledgement sent when a user message is steered into the running turn."""
    iteration = int(snap.get("iteration") or 0)
    max_turns = int(snap.get("max_turns") or 0)
    activity = str(snap.get("activity") or "").strip()
    bits: list[str] = []
    if iteration and max_turns:
        bits.append(f"第 {iteration}/{max_turns} 步")
    if activity:
        bits.append(f"正在 {activity}")
    detail = "，".join(bits) or "准备中"
    return f"↪ 已重定向当前运行（{detail}）。我会根据你的修正进行调整。"


def make_progress_middleware(progress: TurnProgress, budget: Any):
    """``AgentMiddleware`` that feeds model-call and tool-call activity into ``progress``."""
    from langchain.agents.middleware.types import AgentMiddleware

    class ProgressMiddleware(AgentMiddleware):  # type: ignore[misc,valid-type]
        def __init__(self) -> None:
            super().__init__()
            self.tools: list[Any] = []

        def wrap_model_call(self, request, handler):  # noqa: ANN001, ANN202
            progress.check_stop()
            used = int(getattr(budget, "used", 0) or 0)
            max_turns = int(getattr(budget, "max_turns", 0) or 0)
            progress.on_api_call(used or 1, max_turns)
            return handler(request)

        def wrap_tool_call(self, request, handler):  # noqa: ANN001, ANN202
            progress.check_stop()
            name = str((getattr(request, "tool_call", None) or {}).get("name") or "")
            progress.on_tool_start(name)
            try:
                return handler(request)
            finally:
                progress.on_tool_end(name)

    return ProgressMiddleware()
