"""The execute_code tool as a builtin plugin.

The substrate passes ``api.context["code_exec_policy"]`` (the mutable policy
holder filled with the turn security policy before the first run) and the
feature map marks ``code_exec`` off for ``security="strict"``.
"""

from __future__ import annotations

import logging

log = logging.getLogger("agent3.plugins.code_exec")


def register(api):
    if api.workspace is None:
        return
    if not api.feature_enabled("code_exec", default=False):
        return
    from agent3.tools.code_exec import make_code_exec_tools

    try:
        tools = make_code_exec_tools(
            api.workspace, policy_holder=api.context.get("code_exec_policy")
        )
    except Exception as exc:
        log.warning("execute_code unavailable: %s", exc)
        return
    for tool in tools:
        api.register_tool(tool, default_on=True, feature="code_exec")
