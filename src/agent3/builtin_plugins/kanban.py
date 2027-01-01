"""Workspace kanban board tools as a builtin plugin.

Registers kanban_add/kanban_list/kanban_show/kanban_update/kanban_comment from workspace state; workspace-required.
"""

from __future__ import annotations

import logging

log = logging.getLogger("agent3.plugins.kanban")


def register(api):
    if api.workspace is None:
        return
    if not api.feature_enabled("kanban", default=False):
        return
    from agent3.tools.kanban import make_kanban_tools

    try:
        built = make_kanban_tools(api.workspace)
    except Exception as exc:
        log.warning("kanban tools unavailable: %s", exc)
        return
    items = built if isinstance(built, (list, tuple)) else [built]
    for tool in items:
        api.register_tool(tool, default_on=True, feature="kanban")
