"""Cron schedule search. See SPEC.md."""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta

_NUM = re.compile(r"^[0-9]+$")

_MONTH_NAMES = {
    name: i
    for i, name in enumerate(
        ["JAN", "FEB", "MAR", "APR", "MAY", "JUN", "JUL", "AUG", "SEP", "OCT", "NOV", "DEC"],
        1,
    )
}
_DOW_NAMES = {"SUN": 0, "MON": 1, "TUE": 2, "WED": 3, "THU": 4, "FRI": 5, "SAT": 6}

_BOUNDS = {"minute": (0, 59), "hour": (0, 23), "dom": (1, 31), "month": (1, 12), "dow": (0, 7)}

_MACROS = {
    "@yearly": "0 0 1 1 *",
    "@annually": "0 0 1 1 *",
    "@monthly": "0 0 1 * *",
    "@weekly": "0 0 * * 0",
    "@daily": "0 0 * * *",
    "@midnight": "0 0 * * *",
    "@hourly": "0 * * * *",
}

_SEARCH_DAYS = 366 * 5


@dataclass(frozen=True)
class _Spec:
    minutes: tuple[int, ...]
    hours: tuple[int, ...]
    doms: frozenset[int]
    months: frozenset[int]
    dows: frozenset[int]
    dom_star: bool
    dow_star: bool


def _value(token: str, field: str) -> int:
    names = {"month": _MONTH_NAMES, "dow": _DOW_NAMES}.get(field, {})
    if token.upper() in names:
        return names[token.upper()]
    if not _NUM.match(token):
        raise ValueError(f"bad value {token!r} in {field}")
    return int(token)


def _range(text: str, field: str) -> tuple[int, int]:
    left, sep, right = text.partition("-")
    if not sep or not left or not right:
        raise ValueError(f"bad range {text!r} in {field}")
    start, end = _value(left, field), _value(right, field)
    lo, hi = _BOUNDS[field]
    if start < lo or end > hi or start > end:
        raise ValueError(f"range {text!r} out of bounds for {field}")
    return start, end


def _parse_field(text: str, field: str) -> set[int]:
    lo, hi = _BOUNDS[field]
    if not text:
        raise ValueError(f"empty {field} field")
    values: set[int] = set()
    for item in text.split(","):
        if not item:
            raise ValueError(f"empty item in {field} field")
        if "/" in item:
            base, _, step_text = item.partition("/")
            if not _NUM.match(step_text) or int(step_text) < 1:
                raise ValueError(f"bad step {item!r} in {field}")
            step = int(step_text)
            if base == "*":
                start, end = lo, hi
            elif "-" in base:
                start, end = _range(base, field)
            else:
                raise ValueError(f"step needs '*' or a range: {item!r}")
            values.update(range(start, end + 1, step))
            continue
        if item == "*":
            values.update(range(lo, hi + 1))
            continue
        if "-" in item:
            start, end = _range(item, field)
            values.update(range(start, end + 1))
            continue
        number = _value(item, field)
        if not lo <= number <= hi:
            raise ValueError(f"value {number} out of bounds for {field}")
        values.add(number)
    return values


def parse(expr: str) -> _Spec:
    """Parse ``expr`` into a schedule spec; raise ValueError when invalid."""
    text = expr.strip()
    if not text:
        raise ValueError("empty expression")
    if text.startswith("@"):
        macro = text.lower()
        if macro not in _MACROS:
            raise ValueError(f"unknown macro {expr!r}")
        text = _MACROS[macro]
    parts = text.split()
    if len(parts) != 5:
        raise ValueError("expected 5 fields")
    minutes = _parse_field(parts[0], "minute")
    hours = _parse_field(parts[1], "hour")
    doms = _parse_field(parts[2], "dom")
    months = _parse_field(parts[3], "month")
    raw_dows = _parse_field(parts[4], "dow")
    dows = {value % 7 for value in raw_dows}
    return _Spec(
        minutes=tuple(sorted(minutes)),
        hours=tuple(sorted(hours)),
        doms=frozenset(doms),
        months=frozenset(months),
        dows=frozenset(dows),
        dom_star=parts[2] == "*",
        dow_star=parts[4] == "*",
    )


def _day_matches(spec: _Spec, day: date) -> bool:
    dom_ok = day.day in spec.doms
    dow_ok = (day.weekday() + 1) % 7 in spec.dows
    if spec.dom_star and spec.dow_star:
        return True
    if spec.dom_star:
        return dow_ok
    if spec.dow_star:
        return dom_ok
    return dom_ok or dow_ok


def _next_hm(spec: _Spec, floor: tuple[int, int]) -> tuple[int, int] | None:
    floor_hour, floor_minute = floor
    for hour in spec.hours:
        if hour < floor_hour:
            continue
        for minute in spec.minutes:
            if hour == floor_hour and minute < floor_minute:
                continue
            return hour, minute
    return None


def next_run(expr: str, after: datetime) -> datetime:
    """Return the earliest matching datetime strictly after ``after``."""
    spec = parse(expr)
    first = after.replace(second=0, microsecond=0) + timedelta(minutes=1)
    floor = (first.hour, first.minute)
    day = first.date()
    stop = after + timedelta(days=_SEARCH_DAYS)
    while datetime.combine(day, time(0, 0)) <= stop:
        if day.month in spec.months and _day_matches(spec, day):
            found = _next_hm(spec, floor)
            if found is not None:
                candidate = datetime.combine(day, time(*found))
                if candidate > after:
                    return candidate
        day += timedelta(days=1)
        floor = (0, 0)
    raise ValueError(f"no matching time within 5 years: {expr!r}")


def next_runs(expr: str, after: datetime, n: int) -> list[datetime]:
    """Return the first ``n`` matching datetimes after ``after``."""
    if n < 1:
        raise ValueError("n must be >= 1")
    out: list[datetime] = []
    cursor = after
    for _ in range(n):
        cursor = next_run(expr, cursor)
        out.append(cursor)
    return out
