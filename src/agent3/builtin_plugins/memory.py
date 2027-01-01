"""Long-term memory tools (Hindsight) as a builtin plugin.

``api.context["memory_bank"]`` carries the target bank; the plugin runs the
same ``ensure_bank`` best-effort setup and builds the tool list with the
current workspace.
"""

from __future__ import annotations

import logging

log = logging.getLogger("agent3.plugins.memory")


def register(api):
    if not api.feature_enabled("memory", default=False):
        return
    bank = api.context.get("memory_bank")
    if not bank:
        return
    from agent3.tools.memory import ensure_bank, make_memory_tools

    try:
        ensure_bank(bank)
    except Exception:
        pass
    try:
        tools = make_memory_tools(bank_id=bank, workspace=api.workspace)
    except Exception as exc:
        log.warning("memory tools unavailable: %s", exc)
        return
    for tool in tools:
        api.register_tool(tool, default_on=True, feature="memory")
