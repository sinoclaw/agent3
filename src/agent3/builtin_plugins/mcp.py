"""MCP tools as a builtin plugin.

MCP registration performs server discovery and client setup, so it is guarded
by ``api.feature_enabled("mcp_servers", default=False)`` *before* building
tools: with ``mcp_servers=False`` no config is read and no server is contacted.
"""

from __future__ import annotations

import logging

log = logging.getLogger("agent3.plugins.mcp")


def register(api):
    if not api.feature_enabled("mcp_servers", default=False):
        return
    from agent3.tools.mcp import make_mcp_tools

    try:
        tools = make_mcp_tools()
    except Exception as exc:
        log.warning("mcp tools unavailable: %s", exc)
        return
    for tool in tools:
        api.register_tool(tool, default_on=True, feature="mcp_servers")
