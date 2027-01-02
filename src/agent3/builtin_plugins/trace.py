"""Trace middleware (per model/tool span) as a builtin plugin.

Registered at the reserved builtin-only ``outermost`` anchor so its latency
covers the whole inner chain (security, budget, steering, loop guard, hooks).
"""

from __future__ import annotations


def register(api):
    if not api.feature_enabled("trace", default=True):
        return
    from agent3.core.tracing import make_trace_middleware

    api.register_middleware(
        make_trace_middleware(str(api.context.get("model_name") or "")),
        default_on=True,
        feature="trace",
        anchor="outermost",
    )
