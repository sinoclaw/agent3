"""Turn budget — how much work one turn may do before it has to wrap up.

Hermes counts *iterations* (model API calls) against ``agent.max_turns`` and, when the
budget is spent, makes one last tool-less call asking the model for a summary
(``agent/chat_completion_helpers.py: handle_max_iterations``).  agent3 used a raw
langgraph ``recursion_limit`` instead, which counts **graph ticks**, not turns — so the
effective cap silently depended on how many middleware nodes the workspace happened to
install.  With a ``skills/`` directory deepagents adds ``SkillsMiddleware.before_model``,
every round costs 3 ticks instead of 2, and ``recursion_limit=150`` became ~50 rounds.
When it blew up, ``GraphRecursionError`` discarded the whole turn: 56 tool results were
lost and the user got ``⚠️ 本回合失败``.

This module restores the Hermes shape:

* :class:`TurnBudget` — a per-session counter of model calls; ``max_turns()`` reads
  ``AGENT3_MAX_TURNS`` (default 150 — Hermes ships 90, we run longer turns; ``0`` / ``-1`` /
  ``none`` / ``unlimited`` = no limit, like Hermes' ``resolve_turn_limit``).
* :func:`make_budget_middleware` — an ``AgentMiddleware`` that consumes one unit per model
  call and, once the budget is spent, answers with a tool-less wrap-up call instead of
  letting the graph run into the recursion limit.  It also sums per-call token usage so a
  turn that dies later can still be billed.
* :func:`recursion_limit` — ``AGENT3_RECURSION_LIMIT`` (default 600 ticks) stays as a hard
  safety net only: the turn budget is what normally stops a turn.
"""

from __future__ import annotations

import logging
import os
import sys
import threading
from typing import Any

log = logging.getLogger("agent3.gateway")

#: model calls allowed per turn by default (Hermes ships ``agent.max_turns: 90``; raised to 150
#: because a long session on this box routinely needs ~50-80 model calls)
DEFAULT_MAX_TURNS = 150
#: langgraph tick safety net (ticks, not turns) — only reached if the budget middleware is bypassed
DEFAULT_RECURSION_LIMIT = 900

#: the spellings Hermes' ``resolve_turn_limit`` treats as "no limit"
_UNLIMITED_SPELLINGS = frozenset(
    {"none", "null", "unlimited", "infinite", "inf", "infinity", "∞", "-1", "0"}
)

#: appended to the conversation for the one tool-less wrap-up call
WRAPUP_NUDGE = (
    "You have reached this turn's step limit and cannot call any more tools. "
    "Do NOT call any tools. Reply with a concise summary for the user: what you did, "
    "what you found, and what is still left to do."
)

#: used when the wrap-up call itself fails or returns nothing
WRAPUP_FALLBACK = (
    "⚠️ 本回合达到步数上限（{used}/{max} 次模型调用），已停止继续执行。"
    "已完成的部分保留在工作区与历史里，可以接着让我做。"
)


def _parse_limit(raw: str, default: int) -> int:
    """Parse a turn limit: unlimited spellings → ``sys.maxsize``, else a positive int."""
    text = str(raw or "").strip().lower()
    if text in _UNLIMITED_SPELLINGS:
        return sys.maxsize
    if not text:
        return default
    try:
        value = int(float(text))
    except ValueError:
        log.warning("budget: unparseable value %r — using default %s", raw, default)
        return default
    if value <= 0:
        return sys.maxsize
    return value


def max_turns() -> int:
    """Model calls allowed per turn: ``AGENT3_MAX_TURNS`` (default 150, unlimited allowed)."""
    return _parse_limit(os.environ.get("AGENT3_MAX_TURNS", ""), DEFAULT_MAX_TURNS)


def recursion_limit() -> int:
    """langgraph tick safety net: ``AGENT3_RECURSION_LIMIT`` (default 900)."""
    raw = str(os.environ.get("AGENT3_RECURSION_LIMIT", "") or "").strip()
    if not raw:
        return DEFAULT_RECURSION_LIMIT
    try:
        value = int(float(raw))
    except ValueError:
        return DEFAULT_RECURSION_LIMIT
    return value if value > 0 else DEFAULT_RECURSION_LIMIT


class TurnBudget:
    """Thread-safe per-turn counter of model calls (+ the tokens they burned)."""

    def __init__(self, max_turns: int = DEFAULT_MAX_TURNS) -> None:
        self.max_turns = max(1, int(max_turns))
        self._used = 0
        self._prompt_tokens = 0
        self._completion_tokens = 0
        self._cache_read_tokens = 0
        self._lock = threading.Lock()

    def reset(self) -> None:
        """Start a new turn (called by the turn engine before each invoke)."""
        with self._lock:
            self._used = 0
            self._prompt_tokens = 0
            self._completion_tokens = 0
            self._cache_read_tokens = 0

    def consume(self) -> bool:
        """Count one model call; ``True`` while that call is still within budget."""
        with self._lock:
            self._used += 1
            return self._used <= self.max_turns

    def add_usage(
        self, prompt_tokens: int = 0, completion_tokens: int = 0, cache_read_tokens: int = 0
    ) -> None:
        """Accumulate the token usage reported by one model response."""
        with self._lock:
            self._prompt_tokens += max(0, int(prompt_tokens or 0))
            self._completion_tokens += max(0, int(completion_tokens or 0))
            self._cache_read_tokens += max(0, int(cache_read_tokens or 0))

    @property
    def used(self) -> int:
        with self._lock:
            return self._used

    @property
    def exhausted(self) -> bool:
        with self._lock:
            return self._used > self.max_turns

    def usage(self) -> dict[str, int]:
        """Tokens burned so far this turn (works even when the turn never returned)."""
        with self._lock:
            pt, ct, cr = self._prompt_tokens, self._completion_tokens, self._cache_read_tokens
        return {
            "prompt_tokens": pt,
            "completion_tokens": ct,
            "cache_read_tokens": cr,
            "total_tokens": pt + ct,
        }

    def snapshot(self) -> dict[str, int]:
        """``used`` / ``max_turns`` for logs and observability rows."""
        return {"used": self.used, "max_turns": self.max_turns}


def _usage_of(response: Any) -> tuple[int, int, int]:
    """(prompt, completion, cache-read) tokens from a ModelResponse or a bare message."""
    from .llm import cache_read_of

    messages = getattr(response, "result", None)
    if messages is None:
        messages = [response]
    pt = ct = cr = 0
    for m in messages or []:
        usage = getattr(m, "usage_metadata", None) or {}
        pt += int(usage.get("input_tokens") or 0)
        ct += int(usage.get("output_tokens") or 0)
        cr += cache_read_of(usage)
    return pt, ct, cr


def wrapup_message(request: Any, budget: TurnBudget) -> Any:
    """One last tool-less model call so the turn ends with a real summary.

    ``request.model`` is the unbound chat model (tools are bound by the middleware
    handler, not on the model object), so this call cannot produce tool calls.
    """
    from langchain_core.messages import AIMessage, HumanMessage

    messages = list(getattr(request, "messages", None) or [])
    system_message = getattr(request, "system_message", None)
    if system_message is not None:
        messages = [system_message, *messages]
    messages = [*messages, HumanMessage(content=WRAPUP_NUDGE)]
    text = ""
    model = getattr(request, "model", None)
    if model is not None:
        from ..infra import trace
        from .llm import cost_cny
        from .tracing import model_name_of

        name = model_name_of(model) or "llm"
        response: Any = None
        pt = ct = cr = 0
        try:
            with trace.span("llm", name, purpose="wrapup") as sp:
                response = model.invoke(messages)
                pt, ct, cr = _usage_of(response)
                sp.fields.update(
                    {
                        "prompt_tokens": pt,
                        "completion_tokens": ct,
                        "cache_read_tokens": cr,
                        "cost_cny": cost_cny(name, pt, ct, cr),
                    }
                )
            text = str(getattr(response, "content", "") or "").strip()
            budget.add_usage(pt, ct, cr)
        except Exception:
            log.exception("wrap-up call failed after the turn budget was spent")
    if not text:
        text = WRAPUP_FALLBACK.format(used=budget.used, max=budget.max_turns)
    log.warning(
        "turn budget spent: %d/%d model calls — wrapped up with a summary",
        budget.used,
        budget.max_turns,
    )
    return AIMessage(content=text)


def make_budget_middleware(budget: TurnBudget):
    """Build the ``AgentMiddleware`` that enforces ``budget`` on model calls."""
    from langchain.agents.middleware.types import AgentMiddleware

    class BudgetMiddleware(AgentMiddleware):  # type: ignore[misc,valid-type]
        def __init__(self) -> None:
            super().__init__()
            self.tools = []
            self.budget = budget

        def wrap_model_call(self, request, handler):
            if not self.budget.consume():
                return wrapup_message(request, self.budget)
            response = handler(request)
            pt, ct, cr = _usage_of(response)
            if pt or ct:
                self.budget.add_usage(pt, ct, cr)
            return response

    return BudgetMiddleware()
