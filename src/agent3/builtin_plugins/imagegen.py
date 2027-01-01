"""Image generation tool as a builtin plugin.

Registers ``generate_image`` as the default-on ``imagegen`` feature; the substrate's
``imagegen=False`` switch still suppresses it. Implementation stays in
``agent3.tools.imagegen``; this plugin is the plugin-first registration layer.
"""

from __future__ import annotations


def register(api):
    from agent3.tools.imagegen import make_image_tools

    for tool in make_image_tools():
        api.register_tool(tool, default_on=True, feature="imagegen")
