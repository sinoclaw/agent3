"""The delegate_task tool as a builtin plugin.

``api.context["delegate_factory"]`` returns the substrate-bound tool (or None
when recursion depth is exhausted / subagents are off).
"""

from __future__ import annotations

import logging

log = logging.getLogger("agent3.plugins.delegate")


def register(api):
    if not api.feature_enabled("delegate", default=False):
        return
    factory = api.context.get("delegate_factory")
    if not callable(factory):
        return
    try:
        tool = factory(api.workspace)
    except Exception as exc:
        log.warning("delegate_task unavailable: %s", exc)
        return
    if tool is not None:
        api.register_tool(tool, default_on=True, feature="delegate")
