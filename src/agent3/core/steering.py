"""Mid-run steering — inject a user's correction into the turn that is already running.

Hermes lets a message that arrives while the agent is busy redirect the current run
("↪ 已重定向当前运行…").  agent³ used to serialise whole turns per session, so the new
message simply waited for the previous turn to finish.

Here the gateway pushes the text into the session's :class:`SteeringQueue`
(pre-lock, from the gateway's admission hook) and the middleware below drains it at the
next model-call boundary, appending a ``HumanMessage`` with the correction.  The turn is
not killed; tool results so far are kept.
"""

from __future__ import annotations

import logging
import threading
from collections import deque
from typing import Any

log = logging.getLogger("agent3.steering")

_PREFIX = (
    "The user sent a mid-run correction while you were working. "
    "Adjust your plan/answer accordingly (this supersedes earlier instructions where they conflict):"
)


class SteeringQueue:
    """Thread-safe per-session inbox of mid-run user corrections."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._pending: deque[str] = deque()
        self._consumed: list[str] = []

    def push(self, text: str) -> None:
        cleaned = str(text or "").strip()
        if not cleaned:
            return
        with self._lock:
            self._pending.append(cleaned)

    def take_pending(self) -> list[str]:
        """Pop pending corrections *without* marking them consumed (turn engine re-invoke)."""
        with self._lock:
            items = list(self._pending)
            self._pending.clear()
        return items

    def drain(self) -> list[str]:
        """Pop pending corrections and remember them as injected into the model context."""
        with self._lock:
            items = list(self._pending)
            self._pending.clear()
            self._consumed.extend(items)
        return items

    def take_consumed(self) -> list[str]:
        """Corrections that were actually injected into a model call (for history)."""
        with self._lock:
            items = list(self._consumed)
            self._consumed.clear()
        return items

    def pending_count(self) -> int:
        with self._lock:
            return len(self._pending)

    def clear(self) -> None:
        with self._lock:
            self._pending.clear()
            self._consumed.clear()


def steering_message_text(notes: list[str]) -> str:
    lines = "\n".join(f"- {n}" for n in notes)
    return f"{_PREFIX}\n{lines}"


def make_steering_middleware(queue: SteeringQueue):
    """``AgentMiddleware`` draining ``queue`` into the model request at each call."""
    from langchain.agents.middleware.types import AgentMiddleware
    from langchain_core.messages import HumanMessage

    class SteeringMiddleware(AgentMiddleware):  # type: ignore[misc,valid-type]
        def __init__(self) -> None:
            super().__init__()
            self.tools: list[Any] = []

        def wrap_model_call(self, request, handler):  # noqa: ANN001, ANN202
            notes = queue.drain()
            if notes:
                try:
                    from ..infra import obs

                    obs.record("steering", injected=len(notes))
                except Exception:  # noqa: BLE001
                    pass
                log.info("steering injected %d correction(s) into the running turn", len(notes))
                messages = list(getattr(request, "messages", None) or [])
                messages.append(HumanMessage(content=steering_message_text(notes)))
                request = request.override(messages=messages)
            return handler(request)

    return SteeringMiddleware()
