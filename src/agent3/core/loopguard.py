"""Loop guard — stop the model from spinning on the exact same tool call.

Hermes has a whole family of loop guards (``hermes_state_loop_guard.py``,
``state/loop`` detectors).  The cheap, high-value part for agent³ is the one that
bit us in practice: a model that has made the same ``execute`` call (identical
tool name **and** identical arguments) three times in a row with nothing else in
between is almost certainly stuck — it already has the output, and re-running
the command only burns the turn budget.

The guard is a LangChain ``AgentMiddleware`` that sits next to the security and
budget middleware.  It counts *consecutive* identical signatures: any different
tool call (or different arguments) resets the streak, so legitimate repeats such
as ``pytest -q`` after each edit pass straight through.  ``AGENT3_LOOP_GUARD``
sets the threshold (default 3; ``0`` disables the guard).
"""

from __future__ import annotations

import json
import logging
import os
import threading
from typing import Any

log = logging.getLogger("agent3.gateway")

#: identical consecutive calls allowed before the guard steps in
DEFAULT_MAX_REPEAT = 3

#: what the model sees instead of the tool's output when the guard fires
BLOCKED_TEXT = (
    "⚠️ Loop guard: this exact call has already been made {n} times in a row and you "
    "have its output. Running it again will not change the result. Do something "
    "different — change the command, read the earlier result, or tell the user where "
    "you are stuck."
)


def max_repeat() -> int:
    """``AGENT3_LOOP_GUARD`` (default 3; 0 disables)."""
    raw = str(os.environ.get("AGENT3_LOOP_GUARD", "") or "").strip()
    if not raw:
        return DEFAULT_MAX_REPEAT
    try:
        value = int(float(raw))
    except ValueError:
        return DEFAULT_MAX_REPEAT
    return max(0, value)


def _signature(tool_name: str, args: Any) -> str:
    """Stable signature of one tool call: name + canonical JSON args."""
    try:
        blob = json.dumps(args or {}, sort_keys=True, ensure_ascii=False, default=str)
    except Exception:  # noqa: BLE001
        blob = str(args)
    return f"{tool_name}|{blob}"


class LoopGuard:
    """Thread-safe counter of *consecutive* identical tool calls."""

    def __init__(self, max_repeat: int = DEFAULT_MAX_REPEAT) -> None:
        self.max_repeat = max(0, int(max_repeat))
        self._last = ""
        self._streak = 0
        self._blocked = 0
        self._lock = threading.Lock()

    def reset(self) -> None:
        """Start a new turn (called by the turn engine before each invoke)."""
        with self._lock:
            self._last = ""
            self._streak = 0
            self._blocked = 0

    def check(self, tool_name: str, args: Any) -> bool:
        """Record one call; ``True`` when it is a repeat the guard should block."""
        signature = _signature(tool_name, args)
        with self._lock:
            if signature == self._last:
                self._streak += 1
            else:
                self._last = signature
                self._streak = 1
            blocked = self.max_repeat > 0 and self._streak >= self.max_repeat
            if blocked:
                self._blocked += 1
            return blocked

    @property
    def streak(self) -> int:
        with self._lock:
            return self._streak

    @property
    def blocked(self) -> int:
        with self._lock:
            return self._blocked


def make_loop_guard_middleware(guard: LoopGuard):
    """Build the ``AgentMiddleware`` enforcing ``guard`` on tool calls."""
    from langchain.agents.middleware.types import AgentMiddleware
    from langchain_core.messages import ToolMessage

    class LoopGuardMiddleware(AgentMiddleware):  # type: ignore[misc,valid-type]
        def __init__(self) -> None:
            super().__init__()
            self.tools: list[Any] = []
            self.guard = guard

        def wrap_tool_call(self, request, handler):  # noqa: ANN001, ANN202
            tool_call = request.tool_call
            tool_name = str(tool_call.get("name") or "")
            if self.guard.check(tool_name, tool_call.get("args") or {}):
                log.warning(
                    "loop guard blocked a repeated %s call (streak=%d)",
                    tool_name,
                    self.guard.streak,
                )
                try:
                    from ..infra import obs

                    obs.record("loop_guard", tool=tool_name, streak=self.guard.streak)
                except Exception:  # noqa: BLE001
                    pass
                return ToolMessage(
                    content=BLOCKED_TEXT.format(n=self.guard.streak),
                    tool_call_id=str(tool_call.get("id") or ""),
                    name=tool_name,
                    status="success",
                )
            return handler(request)

    return LoopGuardMiddleware()
