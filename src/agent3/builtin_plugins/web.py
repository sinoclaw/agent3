"""Web tools (web_search / web_extract) as a builtin plugin.

Registers web_search/web_extract as the default-on ``web`` feature;
the substrate's ``web=False`` switch still suppresses it.
"""

from __future__ import annotations


def register(api):
    from agent3.tools.webtools import make_web_tools

    for tool in make_web_tools():
        api.register_tool(tool, default_on=True, feature="web")
