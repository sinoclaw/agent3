"""The ``clarify`` tool — ask the user one structured question instead of guessing.

Hermes ships a ``clarify`` toolset: when a decision cannot be inferred from the request
or the files, the agent asks the user a short question with optional choices and gets the
answer back *inside the same turn*.  agent³ had no way to do that: the model could only
write its question in the final reply, which ends the turn and loses all intermediate
work.

The pure parts (prompt text, answer parsing, the pending-request object) live here so they
are unit-testable without a channel; :func:`make_clarify_tool` builds the LangChain tool
around an ``ask(question, options) -> str`` callback supplied by the channel (the IM
gateway pushes the question and waits for the next inbound message, see
``channels/gateway.py::_make_clarifier``).
"""

from __future__ import annotations

import threading
from dataclasses import dataclass, field
from typing import Any, Callable

from ..infra.config import clarify_timeout

#: what the tool returns when there is nobody to answer (one-shot CLI, A2A task, …)
NO_CHANNEL_NOTICE = (
    "(no interactive channel for this run — ask the question in your final reply instead of "
    "calling clarify, and state the assumption you would make)"
)


def format_clarify_prompt(question: str, options: list[str] | None = None) -> str:
    """The text pushed to the chat while the turn is blocked waiting for an answer."""
    q = str(question or "").strip() or "(no question text)"
    lines = ["❓ 我需要你确认一件事：", q]
    if options:
        lines += [f"{i}. {opt}" for i, opt in enumerate(options, 1)]
        lines.append("直接回复选项序号或你自己的答案即可（回合会在你回复后继续）。")
    else:
        lines.append("直接回复你的答案即可（回合会在你回复后继续）。")
    return "\n".join(lines)


def parse_options(options: Any) -> list[str]:
    """Accept a list, or a newline / ``|``-separated string; blank entries dropped."""
    if not options:
        return []
    if isinstance(options, str):
        raw = options.replace("|", "\n").splitlines()
    elif isinstance(options, (list, tuple)):
        raw = [str(o) for o in options]
    else:
        raw = [str(options)]
    return [o.strip() for o in raw if str(o).strip()][:10]


def parse_clarify_reply(reply: str, options: list[str] | None = None) -> str:
    """``"2"`` → ``options[1]`` when it matches an option, else the trimmed reply itself."""
    text = str(reply or "").strip()
    opts = list(options or [])
    if opts:
        head = text.lstrip("#").rstrip("。.!！) ）")
        if head.isdigit():
            idx = int(head)
            if 1 <= idx <= len(opts):
                return opts[idx - 1]
    return text


@dataclass
class PendingClarify:
    """One unanswered ``clarify`` call (channel state, resolved by an inbound message)."""

    question: str
    options: list[str] = field(default_factory=list)
    event: threading.Event = field(default_factory=threading.Event)
    answer: str = ""

    def prompt_text(self) -> str:
        return format_clarify_prompt(self.question, self.options)

    def resolve(self, reply: str) -> str:
        """Store the parsed answer and wake the blocked tool call; returns what was stored."""
        self.answer = parse_clarify_reply(reply, self.options) or reply
        self.event.set()
        return self.answer


def make_clarify_tool(ask: Callable[[str, list[str]], str] | None) -> Any:
    """LangChain ``clarify`` tool bound to one channel's ``ask`` callback (None → notice)."""
    from langchain_core.tools import tool

    timeout = clarify_timeout()

    @tool
    def clarify(question: str, options: str = "") -> str:
        """Ask the user one clarifying question and wait for the answer in the same turn.

        Use it only when a decision genuinely cannot be inferred from the request or the
        files (an ambiguous amount, which of two interpretations, a missing name). Do not
        use it for things you can find yourself. `options` is optional: one per line or
        separated by ``|``; the user may answer with an index or free text. Returns the
        user's answer, or a note that no answer arrived (then state your assumption).
        """
        if ask is None:
            return NO_CHANNEL_NOTICE
        opts = parse_options(options)
        try:
            answer = str(ask(str(question), opts) or "").strip()
        except Exception as exc:  # noqa: BLE001  (a broken channel must not kill the turn)
            return f"(clarify failed: {type(exc).__name__}: {str(exc)[:200]})"
        if not answer:
            return (
                f"(no answer within {timeout:.0f}s — proceed with your best assumption "
                "and say what you assumed)"
            )
        return answer

    return clarify
