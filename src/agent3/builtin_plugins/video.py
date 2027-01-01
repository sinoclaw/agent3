"""Video generation tool as a builtin plugin.

Registers ``generate_video`` as the default-on ``video`` feature; the substrate's
``video=False`` switch still suppresses it. Implementation stays in
``agent3.tools.video``; this plugin is the plugin-first registration layer.
"""

from __future__ import annotations


def register(api):
    from agent3.tools.video import make_video_tools

    for tool in make_video_tools():
        api.register_tool(tool, default_on=True, feature="video")
