"""Staged workflow tools as a builtin plugin.

Registers workflow_* as the default-on ``workflow`` feature;
the substrate's ``workflow=False`` switch still suppresses it.
"""

from __future__ import annotations


def register(api):
    if api.workspace is None:
        return
    from agent3.tools.workflow import make_workflow_tools

    for tool in make_workflow_tools(api.workspace):
        api.register_tool(tool, default_on=True, feature="workflow")
