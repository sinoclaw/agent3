"""Patch tool as a builtin plugin (coding_assist feature).

Registers patch from workspace state; workspace-required.
"""

from __future__ import annotations

import logging

log = logging.getLogger("agent3.plugins.patch_tool")


def register(api):
    if api.workspace is None:
        return
    if not api.feature_enabled("coding_assist", default=False):
        return
    from agent3.tools.patch import make_patch_tool

    try:
        built = make_patch_tool(api.workspace)
    except Exception as exc:
        log.warning("patch_tool tools unavailable: %s", exc)
        return
    items = built if isinstance(built, (list, tuple)) else [built]
    for tool in items:
        api.register_tool(tool, default_on=True, feature="coding_assist")
