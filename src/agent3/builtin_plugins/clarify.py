"""The clarify tool as a builtin plugin.

Uses the channel-supplied ``clarifier`` callback from ``api.context``; without
one the tool still registers and returns the standard no-channel notice.
"""

from __future__ import annotations


def register(api):
    from agent3.core.clarify import make_clarify_tool

    api.register_tool(make_clarify_tool(api.context.get("clarifier")), default_on=True)
