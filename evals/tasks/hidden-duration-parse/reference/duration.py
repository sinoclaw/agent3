"""Duration parsing. See SPEC.md."""

from __future__ import annotations

import re
from decimal import Decimal

_UNITS = {
    "w": Decimal(604800),
    "d": Decimal(86400),
    "h": Decimal(3600),
    "m": Decimal(60),
    "s": Decimal(1),
    "ms": Decimal("0.001"),
}

_TOKEN = re.compile(r"([0-9]+(?:\.[0-9]+)?)([A-Za-z]+)")


def parse_duration(text: str) -> int:
    """Return the total number of whole seconds described by ``text``."""
    if not isinstance(text, str):
        raise ValueError("duration must be a string")
    body = text.strip()
    if not body:
        raise ValueError("empty duration")
    total = Decimal(0)
    fractional_seen = False
    for part in body.split():
        pos = 0
        while pos < len(part):
            m = _TOKEN.match(part, pos)
            if m is None:
                raise ValueError(f"invalid duration component near {part[pos:]!r}")
            number, unit = m.group(1), m.group(2).lower()
            if unit not in _UNITS:
                raise ValueError(f"unknown unit {unit!r}")
            if fractional_seen:
                raise ValueError("a fractional component must be the last component")
            if "." in number:
                fractional_seen = True
            total += Decimal(number) * _UNITS[unit]
            pos = m.end()
    if total != total.to_integral_value():
        raise ValueError("duration is not a whole number of seconds")
    return int(total)
