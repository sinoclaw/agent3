"""Cron schedule search. See SPEC.md."""

from __future__ import annotations

from datetime import datetime


def next_run(expr: str, after: datetime) -> datetime:
    """Return the earliest matching datetime strictly after ``after``."""
    raise NotImplementedError


def next_runs(expr: str, after: datetime, n: int) -> list[datetime]:
    """Return the first ``n`` matching datetimes after ``after``."""
    raise NotImplementedError
