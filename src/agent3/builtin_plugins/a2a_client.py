"""A2A client tools as a builtin plugin.

Registers a2a_peers/a2a_discover/a2a_call as the default-on ``a2a_client`` feature;
the substrate's ``a2a_client=False`` switch still suppresses it.
"""

from __future__ import annotations


def register(api):
    from agent3.channels.a2aclient import make_a2a_tools

    for tool in make_a2a_tools():
        api.register_tool(tool, default_on=True, feature="a2a_client")
