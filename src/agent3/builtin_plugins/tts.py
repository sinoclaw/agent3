"""Text-to-speech tool as a builtin plugin.

Registers ``text_to_speech`` as the default-on ``tts`` feature; the substrate's
``tts=False`` switch still suppresses it. Implementation stays in
``agent3.tools.tts``; this plugin is the plugin-first registration layer.
"""

from __future__ import annotations


def register(api):
    from agent3.tools.tts import make_tts_tools

    for tool in make_tts_tools():
        api.register_tool(tool, default_on=True, feature="tts")
