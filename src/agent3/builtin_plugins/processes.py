"""Background process management tools as a builtin plugin.

Registers process_start/process_list/process_output/process_send/process_wait/process_kill from workspace state; workspace-required.
"""

from __future__ import annotations

import logging

log = logging.getLogger("agent3.plugins.processes")


def register(api):
    if api.workspace is None:
        return
    from agent3.tools.processes import make_process_tools

    try:
        built = make_process_tools(api.workspace)
    except Exception as exc:
        log.warning("processes tools unavailable: %s", exc)
        return
    items = built if isinstance(built, (list, tuple)) else [built]
    for tool in items:
        api.register_tool(tool, default_on=True)
