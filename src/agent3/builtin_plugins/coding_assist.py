"""Coding-assist middleware as a builtin plugin.

Injects post-write lint / read tracking / stale-write guard middleware inside
the core SecurityMiddleware (registered after security) when ``coding_assist``
is enabled.
"""

from __future__ import annotations


def register(api):
    if api.workspace is None:
        return
    if not api.feature_enabled("coding_assist", default=False):
        return
    from agent3.core.coding_assist import make_coding_assist_middleware

    api.register_middleware(
        make_coding_assist_middleware(api.workspace),
        default_on=True,
        feature="coding_assist",
    )
