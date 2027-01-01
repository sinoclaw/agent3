"""Deterministic cognition tools as a builtin plugin.

Registers cognition_plan_tasks/cognition_graph_search as the default-on ``cognition`` feature;
the substrate's ``cognition=False`` switch still suppresses it.
"""

from __future__ import annotations


def register(api):
    from agent3.tools.cognition import make_cognition_tools

    for tool in make_cognition_tools():
        api.register_tool(tool, default_on=True, feature="cognition")
