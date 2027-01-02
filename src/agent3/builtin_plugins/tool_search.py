"""Tool-search disclosure middleware as a builtin plugin.

Hides low-frequency tool families behind ``tool_search`` / ``call_tool``; the
deferred names are computed by the substrate and passed in plugin context.
Registered at the ``innermost`` anchor (deepagents moves ToolSearchMiddleware
to the tail of its stack after SkillsMiddleware).
"""

from __future__ import annotations


def register(api):
    if not api.feature_enabled("tool_search", default=True):
        return
    deferred = [str(name) for name in (api.context.get("deferred_tools") or []) if name]
    if not deferred:
        return
    from agent3.core.tool_search import make_tool_search_middleware

    middleware = make_tool_search_middleware(deferred)
    if middleware is None:
        return
    api.register_middleware(
        middleware,
        default_on=True,
        feature="tool_search",
        anchor="innermost",
    )
