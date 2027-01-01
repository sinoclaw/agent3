"""WorldGraph working-state tools as a builtin plugin.

Registers world_* as the default-on ``worldgraph`` feature;
the substrate's ``worldgraph=False`` switch still suppresses it.
"""

from __future__ import annotations


def register(api):
    if api.workspace is None:
        return
    from agent3.tools.worldgraph import make_worldgraph_tools

    for tool in make_worldgraph_tools(api.workspace):
        api.register_tool(tool, default_on=True, feature="worldgraph")
