"""Virtual-path normalisation middleware as a builtin plugin.

Rewrites ``/workspace/...`` and host-workspace absolute paths in file-tool arguments;
registered at the ``paths`` anchor after hooks so hook rewrites are normalised too.
"""

from __future__ import annotations


def register(api):
    if not api.feature_enabled("paths", default=True):
        return
    if api.workspace is None:
        return
    from agent3.core.paths import make_path_middleware

    api.register_middleware(
        make_path_middleware(api.workspace),
        default_on=True,
        feature="paths",
        anchor="paths",
    )
