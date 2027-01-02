"""Mid-turn steering injection middleware as a builtin plugin."""

from __future__ import annotations


def register(api):
    if not api.feature_enabled("steering", default=False):
        return
    queue = api.context.get("steering")
    if queue is None:
        return
    from agent3.core.steering import make_steering_middleware

    api.register_middleware(
        make_steering_middleware(queue),
        default_on=True,
        feature="steering",
        anchor="after_budget",
    )
