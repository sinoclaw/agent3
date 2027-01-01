"""Live turn progress — what the running turn is doing *right now* (for chat feedback).

A turn can run for minutes (many model calls + tools).  The IM gateway reads
:class:`TurnProgress` from the turn thread and posts a periodic
``⏳ 正在处理——N 分钟`` heartbeat, and mid-run steering acknowledgments quote the
current step/tool.  Nothing here is persisted; it is per-turn in-memory state.
"""

from __future__ import annotations

import logging
import os
import threading
import time
from typing import Any

log = logging.getLogger("agent3.progress")

#: default heartbeat interval in seconds (Hermes' ``gateway_notify_interval`` default is 180)
DEFAULT_HEARTBEAT_SECONDS = 180.0

#: send one short "收到，正在处理…" when a turn has not produced a token yet
#: (``AGENT3_ACK_SECONDS``; default 0 = off — it fires on almost every normal turn)
DEFAULT_EARLY_ACK_SECONDS = 0.0

#: default per-turn *inactivity* deadline in seconds (``AGENT3_TURN_TIMEOUT_SECONDS``; Hermes'
#: ``agent.gateway_timeout`` default is 1800).  ``0`` disables the watchdog.  The clock is
#: reset on every model / tool call boundary, so a long but steadily working turn is not
#: killed — only a turn with no activity for this long is.
DEFAULT_TURN_TIMEOUT_SECONDS = 1800.0

#: default inactivity warning in seconds (``AGENT3_TURN_TIMEOUT_WARNING_SECONDS``; Hermes'
#: ``agent.gateway_timeout_warning`` default is 900).  Notify-only, once per turn.  ``0`` off.
DEFAULT_TURN_TIMEOUT_WARNING_SECONDS = 900.0


class TurnTimeout(RuntimeError):
    """Raised inside the graph when a turn exceeds its deadline (watchdog)."""


class TurnAborted(RuntimeError):
    """Raised inside the graph when the kill switch stopped this turn (``/stop``)."""


def _seconds_env(name: str, default: float) -> float:
    raw = str(os.environ.get(name, "") or "").strip()
    if not raw:
        return default
    try:
        value = float(raw)
    except ValueError:
        return default
    return max(0.0, value)


def turn_timeout_seconds() -> float:
    """``AGENT3_TURN_TIMEOUT_SECONDS`` — inactivity deadline (default 1800; ``0`` off).

    Mirrors Hermes' ``agent.gateway_timeout``: the clock restarts at every model / tool
    boundary, so only a *stalled* turn trips the watchdog.
    """
    return _seconds_env("AGENT3_TURN_TIMEOUT_SECONDS", DEFAULT_TURN_TIMEOUT_SECONDS)


def turn_timeout_warning_seconds() -> float:
    """``AGENT3_TURN_TIMEOUT_WARNING_SECONDS`` — idle warning (default 900; ``0`` off).

    Mirrors Hermes' ``agent.gateway_timeout_warning``: notify-only, never aborts the turn.
    """
    return _seconds_env("AGENT3_TURN_TIMEOUT_WARNING_SECONDS", DEFAULT_TURN_TIMEOUT_WARNING_SECONDS)


def early_ack_seconds() -> float:
    """``AGENT3_ACK_SECONDS`` (default 3; ``0`` disables the early acknowledgement)."""
    return _seconds_env("AGENT3_ACK_SECONDS", DEFAULT_EARLY_ACK_SECONDS)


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
        self._last_activity = 0.0
        self._iteration = 0
        self._max_turns = 0
        self._activity = ""
        self._timeout = 0.0
        self._warn = 0.0
        self._warned = False
        self._warned_at = 0.0
        self._abort_reason = ""
        self._batch_nudged = False

    def reset(
        self, max_turns: int = 0, timeout: float | None = None, warn: float | None = None
    ) -> None:
        """Start a new turn (``timeout``/``warn`` in seconds of inactivity; 0 = off)."""
        now = time.time()
        with self._lock:
            self._started = now
            self._last_activity = now
            self._iteration = 0
            self._max_turns = int(max_turns or 0)
            self._activity = "preparing"
            self._timeout = float(timeout or 0.0)
            self._warn = float(warn or 0.0)
            self._warned = False
            self._warned_at = 0.0
            self._abort_reason = ""
            self._batch_nudged = False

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

    def idle_seconds(self) -> float:
        """Seconds since the last model / tool boundary (the watchdog's clock)."""
        with self._lock:
            last = self._last_activity
        return max(0.0, time.time() - last) if last else 0.0

    def over_deadline(self) -> bool:
        """True when the turn has been *idle* longer than its watchdog deadline."""
        with self._lock:
            last, timeout = self._last_activity, self._timeout
        return bool(last and timeout > 0 and (time.time() - last) > timeout)

    def check_deadline(self) -> None:
        """Raise :class:`TurnTimeout` when the turn has been idle past the deadline."""
        if self.over_deadline():
            snap = self.snapshot()
            minutes = max(1, int(float(snap.get("idle") or 0) // 60))
            raise TurnTimeout(
                f"turn stalled for {minutes} minute(s) (AGENT3_TURN_TIMEOUT_SECONDS); "
                f"last step: {snap.get('activity')}"
            )

    def warning_due(self) -> bool:
        """True once per turn when the idle warning threshold has been passed."""
        with self._lock:
            last, warn, warned = self._last_activity, self._warn, self._warned
            if not last or warn <= 0 or warned:
                return False
            if (time.time() - last) <= warn:
                return False
            self._warned = True
            self._warned_at = time.time()
        return True

    def take_batch_nudge(self) -> bool:
        """Once per turn: claim the right to inject a single-tool batching reminder."""
        with self._lock:
            if self._batch_nudged:
                return False
            self._batch_nudged = True
            return True

    def on_api_call(self, iteration: int, max_turns: int) -> None:
        """A model API call just started (iteration is 1-based)."""
        with self._lock:
            self._iteration = int(iteration)
            self._max_turns = int(max_turns or 0)
            self._activity = f"starting API call #{int(iteration)}"
            self._last_activity = time.time()

    def on_tool_start(self, tool_name: str, detail: str = "") -> None:
        """A tool call just started (``detail`` is an optional short task summary)."""
        suffix = f" — {detail}" if detail else ""
        with self._lock:
            self._activity = f"running: {tool_name}{suffix}"
            self._last_activity = time.time()

    def on_tool_end(self, tool_name: str = "") -> None:
        """A tool call finished — the next model call will replace the activity."""
        with self._lock:
            self._last_activity = time.time()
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
            "idle": self.idle_seconds() if started else 0.0,
        }


def format_heartbeat(snap: dict[str, Any]) -> str:
    """``⏳ 正在处理——3 分钟，第 12/150 次模型调用，starting API call #12``."""
    minutes = max(1, int(float(snap.get("elapsed") or 0) / 60 + 0.5))
    detail = ""
    iteration = int(snap.get("iteration") or 0)
    max_turns = int(snap.get("max_turns") or 0)
    if iteration and max_turns:
        detail += f"，第 {iteration}/{max_turns} 次模型调用"
    activity = str(snap.get("activity") or "").strip()
    if activity:
        detail += f"，{activity}"
    return f"⏳ 正在处理——{minutes} 分钟{detail}"


def format_idle_warning(snap: dict[str, Any]) -> str:
    """``⏳ 本回合已经 15 分钟没有进展（最后一步：running: execute）——仍在运行，/stop 可以中止。``"""
    minutes = max(1, int(float(snap.get("idle") or 0) // 60))
    activity = str(snap.get("activity") or "").strip() or "working"
    iteration = int(snap.get("iteration") or 0)
    max_turns = int(snap.get("max_turns") or 0)
    step = f"第 {iteration}/{max_turns} 次模型调用，" if iteration and max_turns else ""
    return (
        f"⏳ 本回合已经 {minutes} 分钟没有进展（{step}最后一步：{activity}）——仍在运行，"
        "/stop 可以中止。"
    )


def format_redirect(snap: dict[str, Any]) -> str:
    """Acknowledgement sent when a user message is steered into the running turn."""
    iteration = int(snap.get("iteration") or 0)
    max_turns = int(snap.get("max_turns") or 0)
    activity = str(snap.get("activity") or "").strip()
    bits: list[str] = []
    if iteration and max_turns:
        bits.append(f"第 {iteration}/{max_turns} 次模型调用")
    if activity:
        bits.append(f"正在 {activity}")
    detail = "，".join(bits) or "准备中"
    return f"↪ 已重定向当前运行（{detail}）。我会根据你的修正进行调整。"


def _tool_detail(tool_name: str, args: Any) -> str:
    """Short human-readable hint for heartbeat activity (command / path / query)."""
    if not isinstance(args, dict):
        return ""
    if tool_name in {"execute", "execute_code"}:
        raw = args.get("command") or args.get("code") or ""
        first = next((ln.strip() for ln in str(raw).splitlines() if ln.strip()), "")
    elif tool_name in {"read_file", "write_file", "edit_file", "delete_file"}:
        first = str(args.get("file_path") or args.get("path") or "")
    elif tool_name in {"web_search", "memory_recall", "memory_save", "memory_reflect"}:
        first = str(args.get("query") or args.get("content") or "")
    else:
        return ""
    first = " ".join(first.split())
    if not first:
        return ""
    return first if len(first) <= 80 else first[:77] + "..."


BATCH_NUDGE_TEXT = (
    "【批处理提醒】你已经连续多次只发一个工具调用。下一步请把多个独立检查合并到同一个 "
    "execute_code 脚本（或一条 execute 命令里的多个步骤）中，减少模型往返；"
    "已经有答案就直接回复，不要继续零散探测。"
)
_BATCHABLE_TOOLS = frozenset(
    {"execute", "execute_code", "read_file", "grep", "glob", "ls", "search_files", "web_search"}
)


def _trailing_single_tool_steps(messages: list[Any]) -> list[str]:
    """Names of consecutive trailing model steps that each requested exactly one tool."""
    names: list[str] = []
    i = len(messages) - 1
    while i >= 0:
        while i >= 0 and getattr(messages[i], "type", "") == "tool":
            i -= 1
        if i < 0:
            break
        msg = messages[i]
        if getattr(msg, "type", "") not in {"ai", "assistant"}:
            break
        calls = getattr(msg, "tool_calls", None) or []
        if len(calls) != 1:
            break
        name = str(calls[0].get("name") or "")
        names.append(name)
        i -= 1
    return names


def _should_nudge_batching(messages: list[Any]) -> bool:
    names = _trailing_single_tool_steps(messages)
    return len(names) >= 4 and all(n in _BATCHABLE_TOOLS for n in names)


def make_progress_middleware(progress: TurnProgress, budget: Any):
    """``AgentMiddleware`` that feeds model-call and tool-call activity into ``progress``."""
    from langchain.agents.middleware.types import AgentMiddleware

    class ProgressMiddleware(AgentMiddleware):  # type: ignore[misc,valid-type]
        def __init__(self) -> None:
            super().__init__()
            self.tools = []

        def wrap_model_call(self, request, handler):
            progress.check_stop()
            used = int(getattr(budget, "used", 0) or 0)
            max_turns = int(getattr(budget, "max_turns", 0) or 0)
            progress.on_api_call(used or 1, max_turns)
            messages = list(getattr(request, "messages", None) or [])
            if _should_nudge_batching(messages) and progress.take_batch_nudge():
                from langchain_core.messages import HumanMessage

                messages.append(HumanMessage(content=BATCH_NUDGE_TEXT))
                request = request.override(messages=messages)
                log.info("batch nudge injected after 4 single-tool steps")
            return handler(request)

        def wrap_tool_call(self, request, handler):
            progress.check_stop()
            tool_call = getattr(request, "tool_call", None) or {}
            name = str(tool_call.get("name") or "")
            progress.on_tool_start(name, _tool_detail(name, tool_call.get("args")))
            try:
                return handler(request)
            finally:
                progress.on_tool_end(name)

    return ProgressMiddleware()
