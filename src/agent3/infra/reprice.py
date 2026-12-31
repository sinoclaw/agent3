"""Estimate what the legacy ledger rows really cost, from the cache-hit ratio in traces.

Ledger rows written before ``cache_read_tokens`` existed were billed at list price, so a
multi-day total is ~7x the real bill.  The trace of the same day does record a hit count on
its llm spans: the ratio ``hit price / list price`` measured there is the best available
correction for the rows that predate the field.

Nothing here rewrites the ledger — these are read-only estimates shared by
``agent3 usage --reprice`` and ``agent3 metrics --reprice``.
"""

from __future__ import annotations

import time
from collections.abc import Iterable
from typing import Any

from ..core.llm import cost_cny


def measured_factors(spans: Iterable[dict[str, Any]], *, cutoff: float = 0.0) -> dict[str, dict]:
    """Per-day (and list/hit) totals of the llm spans that reported a cache hit count."""
    days: dict[str, dict[str, Any]] = {}
    for span in spans:
        if span.get("kind") != "llm" or "cache_read_tokens" not in span:
            continue
        ts = float(span.get("ts") or 0)
        if cutoff and ts < cutoff:
            continue
        pt = int(span.get("prompt_tokens") or 0)
        if pt <= 0:
            continue
        hit = int(span.get("cache_read_tokens") or 0)
        model = str(span.get("name") or "")
        ct = int(span.get("completion_tokens") or 0)
        day = time.strftime("%Y-%m-%d", time.localtime(ts))
        b = days.setdefault(
            day,
            {"calls": 0, "prompt_tokens": 0, "cache_read_tokens": 0, "list": 0.0, "hit": 0.0},
        )
        b["calls"] += 1
        b["prompt_tokens"] += pt
        b["cache_read_tokens"] += hit
        b["list"] += cost_cny(model, pt, ct, 0)
        b["hit"] += cost_cny(model, pt, ct, hit)
    for b in days.values():
        b["factor"] = round(b["hit"] / b["list"], 6) if b["list"] else 1.0
        b["hit_share"] = (
            round(b["cache_read_tokens"] / b["prompt_tokens"], 4) if b["prompt_tokens"] else 0.0
        )
        b["list"] = round(b["list"], 6)
        b["hit"] = round(b["hit"], 6)
    return days


def reprice_days(
    rows: Iterable[dict[str, Any]], measured: dict[str, dict[str, Any]]
) -> list[dict[str, Any]]:
    """Re-estimate each day's ledger cost with the measured cache-hit discount.

    Rows that already carry ``cache_read_tokens`` are taken at face value; only the legacy rows
    are scaled.  A day without measured trace data borrows the factor from the nearest measured
    day and says so (``measured`` False, ``factor_day`` names the donor).
    """
    if not measured:
        return []
    measured_days = sorted(measured)
    days: dict[str, dict[str, float]] = {}
    for r in rows:
        day = time.strftime("%Y-%m-%d", time.localtime(float(r.get("ts") or 0)))
        b = days.setdefault(day, {"billed": 0.0, "priced": 0.0, "legacy": 0.0})
        cost = float(r.get("cost_cny") or 0.0)
        b["billed"] += cost
        if "cache_read_tokens" in r:
            b["priced"] += cost
        else:
            b["legacy"] += cost
    out: list[dict[str, Any]] = []
    for day in sorted(days):
        b = days[day]
        if day in measured:
            src = day
        else:
            stamp = int(day.replace("-", ""))
            src = min(measured_days, key=lambda m: abs(int(m.replace("-", "")) - stamp))
        factor = float(measured[src]["factor"])
        est = b["priced"] + b["legacy"] * factor
        out.append(
            {
                "day": day,
                "billed": round(b["billed"], 6),
                "estimate": round(est, 6),
                "legacy_billed": round(b["legacy"], 6),
                "factor": factor,
                "factor_day": src,
                "hit_share": float(measured[src].get("hit_share") or 0.0),
                "measured": src == day,
            }
        )
    return out


def summarize(repriced: list[dict[str, Any]]) -> dict[str, Any]:
    """Total billed vs estimated from the per-day rows :func:`reprice_days` returns."""
    return {
        "billed": round(sum(float(r["billed"]) for r in repriced), 6),
        "estimate": round(sum(float(r["estimate"]) for r in repriced), 6),
        "legacy_billed": round(sum(float(r["legacy_billed"]) for r in repriced), 6),
    }
