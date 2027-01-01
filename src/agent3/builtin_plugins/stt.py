"""Speech-to-text tool as a builtin plugin.

Registers ``transcribe_audio`` as the default-on ``stt`` feature; the substrate's
``stt=False`` switch still suppresses it. Implementation stays in
``agent3.tools.stt``; this plugin is the plugin-first registration layer.
"""

from __future__ import annotations


def register(api):
    from agent3.tools.stt import make_stt_tools

    for tool in make_stt_tools():
        api.register_tool(tool, default_on=True, feature="stt")
