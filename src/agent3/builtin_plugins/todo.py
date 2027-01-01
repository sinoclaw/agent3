"""Workspace todo list tools as a builtin plugin.

Registers todo_write/todo_read from workspace state; workspace-required.
"""

from __future__ import annotations

import logging

log = logging.getLogger("agent3.plugins.todo")


def register(api):
    if api.workspace is None:
        return
    from agent3.tools.todo import make_todo_tools

    try:
        built = make_todo_tools(api.workspace)
    except Exception as exc:
        log.warning("todo tools unavailable: %s", exc)
        return
    items = built if isinstance(built, (list, tuple)) else [built]
    for tool in items:
        api.register_tool(tool, default_on=True)
