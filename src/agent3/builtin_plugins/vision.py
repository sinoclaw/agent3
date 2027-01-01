"""Vision tools (vision_analyze) as a builtin plugin.

Registers ``vision_analyze`` as the default-on ``vision`` feature; the substrate's
``vision=False`` switch still suppresses it. Implementation stays in
``agent3.tools.vision``; this plugin is the plugin-first registration layer.
"""

from __future__ import annotations


def register(api):
    from agent3.tools.vision import make_vision_tools

    for tool in make_vision_tools():
        api.register_tool(tool, default_on=True, feature="vision")
