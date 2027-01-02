"""Live turn progress middleware (heartbeat / batch nudge) as a builtin plugin."""

from __future__ import annotations


def register(api):
    if not api.feature_enabled("progress", default=False):
        return
    progress = api.context.get("progress")
    budget = api.context.get("budget")
    if progress is None or budget is None:
        return
    from agent3.core.progress import make_progress_middleware

    api.register_middleware(
        make_progress_middleware(progress, budget),
        default_on=True,
        feature="progress",
        anchor="after_budget",
    )
