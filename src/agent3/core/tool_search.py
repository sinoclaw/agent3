"""On-demand tool loading (``tool_search`` + ``call_tool``) — Hermes-style tool disclosure.

Every tool's JSON schema is re-sent on every model call.  With ~40 registered tools that
is ~14k characters (≈4k tokens) per call, most of it for capabilities the turn never
touches (browser, video, kanban, MCP servers…).  Instead of binding all of them up
front, the low-frequency groups are marked *searchable*: the model sees a compact
``tool_search(query)`` tool, searches with a few words, and runs what it finds through
``call_tool(name, arguments)`` in the same step.

The mechanism is LangChain's ``ToolSearchMiddleware`` in ``loading="dispatch"`` mode:
the dispatch call is rewritten into a *direct* tool call on the model response, so
approvals, the security policy, hooks, the loop guard and tracing all see the real tool
name and arguments (hiding a tool is not access control — it only saves context).

deepagents recognises a middleware named ``ToolSearchMiddleware`` and moves it to the
tail of its stack (after ``SkillsMiddleware``), so skill-loaded tools are disclosed too.
"""

from __future__ import annotations

import os
from collections.abc import Iterable, Sequence
from typing import Any

#: Tools kept bound on every call: small, high-frequency, or part of the protocol.
ALWAYS_ON: frozenset[str] = frozenset(
    {
        "web_search",
        "web_extract",
        "clarify",
        "vision_analyze",
        "memory_recall",
        "memory_save",
        "todo_write",
        "todo_read",
        "session_search",
        "session_read",
        "request_restart",
    }
)

#: Name prefixes loaded on demand (whole tool families).
DEFER_PREFIXES: tuple[str, ...] = (
    "browser_",
    "process_",
    "cognition_",
    "workflow_",
    "world_",
    "a2a_",
    "mcp_",
    "kanban_",
    "cron_",
)

#: Individual tools loaded on demand.
DEFER_NAMES: frozenset[str] = frozenset(
    {
        "text_to_speech",
        "generate_image",
        "transcribe_audio",
        "generate_video",
        "computer_use",
    }
)

ENV_FLAG = "AGENT3_TOOL_SEARCH"


def enabled() -> bool:
    """On unless ``AGENT3_TOOL_SEARCH`` is explicitly off (0/false/no/off)."""
    raw = str(os.environ.get(ENV_FLAG, "1")).strip().lower()
    return raw not in ("0", "false", "no", "off")


def deferred_names(tools: Iterable[Any]) -> list[str]:
    """Names of ``tools`` that should be hidden behind ``tool_search`` (sorted).

    Only names this module knows are deferred — an unknown/extra tool stays visible:
    hiding something we did not classify would make it undiscoverable.
    """
    out: set[str] = set()
    for tool in tools or ():
        name = str(getattr(tool, "name", "") or "")
        if not name or name in ALWAYS_ON:
            continue
        if name in DEFER_NAMES or name.startswith(DEFER_PREFIXES):
            out.add(name)
    return sorted(out)


def make_tool_search_middleware(names: Sequence[str]) -> Any | None:
    """Build the middleware that hides ``names`` behind ``tool_search`` (None if empty)."""
    names = [n for n in dict.fromkeys(names or ()) if n]
    if not names:
        return None
    import warnings

    from langchain.agents.middleware.tool_search import ToolSearchMiddleware
    from langchain_core._api import LangChainBetaWarning

    with warnings.catch_warnings():
        warnings.simplefilter("ignore", LangChainBetaWarning)
        return ToolSearchMiddleware(searchable_tools=names, loading="dispatch")


def tool_search_note(names: Sequence[str]) -> str:
    """System-prompt section advertising the hidden tools (names only, no schemas)."""
    if not names:
        return ""
    return (
        "\n\n## On-demand tools (tool_search / call_tool)\n"
        "These tools are loaded on demand to keep this prompt small: "
        + ", ".join(names)
        + ".\nCall `tool_search(query)` with a few words describing what you need — it ranks the hidden "
        "tools and returns their names and input schemas — then run one with "
        "`call_tool(name, arguments)` (arguments is a JSON object). Calling a hidden tool by name also "
        "works once you have seen its schema.\n"
    )
