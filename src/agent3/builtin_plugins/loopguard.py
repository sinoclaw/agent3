"""Loop guard middleware (blocks repeated identical tool calls) as a builtin plugin."""

from __future__ import annotations


def register(api):
    guard = api.context.get("loop_guard")
    if guard is None:
        return
    from agent3.core.loopguard import make_loop_guard_middleware

    api.register_middleware(
        make_loop_guard_middleware(guard),
        default_on=True,
        anchor="after_steering",
    )
