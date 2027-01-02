"""Workspace hooks middleware (PreToolUse / PostToolUse) as a builtin plugin.

Dispatches ``hooks.json`` and workspace ``plugin/*.py`` hooks around each tool call;
registered at the ``hooks`` anchor (inside SecurityMiddleware, before path
normalisation).
"""

from __future__ import annotations


def register(api):
    if not api.feature_enabled("hooks", default=True):
        return
    if api.workspace is None:
        return
    from agent3.core.hooks import make_hooks_middleware

    api.register_middleware(
        make_hooks_middleware(api.workspace),
        default_on=True,
        feature="hooks",
        anchor="hooks",
    )
