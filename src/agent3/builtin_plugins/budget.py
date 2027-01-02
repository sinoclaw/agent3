"""Turn-budget middleware (per-turn model-call cap + wrap-up) as a builtin plugin.

The substrate still owns the TurnBudget counter object (shared with progress); this
plugin only contributes the middleware at the ``budget`` anchor.
"""

from __future__ import annotations


def register(api):
    if not api.feature_enabled("budget", default=True):
        return
    budget = api.context.get("budget")
    if budget is None:
        return
    from agent3.core.budget import make_budget_middleware

    api.register_middleware(
        make_budget_middleware(budget),
        default_on=True,
        feature="budget",
        anchor="budget",
    )
