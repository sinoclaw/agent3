"""Aggregated runtime metrics across every session under an output dir.

``usage`` answers "how many tokens/cost per day"; ``trace`` answers "what happened
inside this run".  This module is the single dashboard roll-up an operator looks at:
turn health (errors, latency percentiles), cost/token totals, per-model split, the
top tools by calls and time, and the lifecycle events (timeouts, aborts, fallbacks,
hook blocks, resumes) that only live in ``events.jsonl``.

Everything is read from disk; nothing here mutates state and a missing file is just
an empty bucket.
"""

from __future__ import annotations

import time
from pathlib import Path
from typing import Any

from . import ledger, obs, reprice, trace

#: event kinds worth surfacing on the dashboard
EVENT_ROLLUP = (
    "turn_timeout",
    "turn_aborted",
    "turn_resume",
    "fallback",
    "fallback_skipped",
    "hook",
    "code_guard_block",
    "memory_autosave",
    "session_mirror",
    "self_review",
)


def _pct(values: list[float], q: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    idx = min(len(ordered) - 1, max(0, round(q * (len(ordered) - 1))))
    return ordered[idx]


def _channel_of(session: str) -> str:
    """Group a session key by its channel: ``qq-main:<subject>`` -> ``qq-main``.

    A2A keys carry the peer right after the prefix (``a2a:<peer>:<context>``), so
    keep ``a2a:<peer>`` as its own bucket instead of lumping every peer together.
    """
    raw = str(session or "?").strip() or "?"
    parts = raw.split(":")
    if parts[0] == "a2a" and len(parts) > 1 and parts[1]:
        return f"a2a:{parts[1]}"
    return parts[0]


def _latency_block(rows: list[dict[str, Any]]) -> dict[str, float]:
    values = [float(r.get("elapsed_s") or 0.0) for r in rows]
    return {
        "avg": round(sum(values) / len(values), 2) if values else 0.0,
        "p50": round(_pct(values, 0.5), 2),
        "p95": round(_pct(values, 0.95), 2),
        "max": round(max(values), 2) if values else 0.0,
    }


def _session_dirs(output_dir: Path) -> list[Path]:
    root = Path(output_dir)
    dirs: list[Path] = [root] if (root / obs.EVENTS_FILE).is_file() else []
    sessions = root / "sessions"
    if sessions.is_dir():
        dirs.extend(d for d in sorted(sessions.iterdir()) if d.is_dir())
    dirs.extend(
        d
        for d in sorted(root.glob("*"))
        if d.is_dir() and d.name != "sessions" and (d / obs.EVENTS_FILE).is_file()
    )
    return dirs


def aggregate(
    output_dirs: list[Path] | list[str],
    *,
    days: float = 0.0,
    now: float | None = None,
    reprice: bool = False,
) -> dict[str, Any]:
    """Roll up ledger rows, trace spans and obs events from every output dir.

    ``reprice=True`` adds an ``reprice`` block: the cache-hit discount measured on the trace
    spans of the window, applied to the legacy list-price ledger rows (read-only estimate).
    """
    now = time.time() if now is None else float(now)
    since = now - days * 86400 if days and days > 0 else None
    rows: list[dict[str, Any]] = []
    spans: list[dict[str, Any]] = []
    events: dict[str, int] = {}
    for d in output_dirs:
        rows.extend(
            r for r in ledger.read_ledger(d) if since is None or float(r.get("ts") or 0) >= since
        )
        spans.extend(
            s for s in trace.read_all(d) if since is None or float(s.get("ts") or 0) >= since
        )
        for sdir in _session_dirs(Path(d)):
            for ev in obs.read_events(sdir):
                if since is not None and float(ev.get("ts") or 0) < since:
                    continue
                kind = str(ev.get("kind") or "?")
                events[kind] = events.get(kind, 0) + 1

    rows.sort(key=lambda r: float(r.get("ts") or 0))
    summary = ledger.summarize(rows)
    total = summary["total"]
    turn_s = [float(r.get("elapsed_s") or 0.0) for r in rows]
    errors = int(total.get("errors") or 0)
    turns = len(rows)

    by_model: dict[str, dict[str, Any]] = {}
    by_day: dict[str, dict[str, Any]] = {}
    channel_rows: dict[str, list[dict[str, Any]]] = {}
    for r in rows:
        model = str(r.get("model") or "?")
        day = time.strftime("%Y-%m-%d", time.localtime(float(r.get("ts") or 0)))
        channel_rows.setdefault(_channel_of(str(r.get("session") or "?")), []).append(r)
        for bucket in (
            by_model.setdefault(model, _empty_bucket()),
            by_day.setdefault(day, _empty_bucket()),
        ):
            bucket["turns"] += 1
            bucket["prompt_tokens"] += int(r.get("prompt_tokens") or 0)
            bucket["completion_tokens"] += int(r.get("completion_tokens") or 0)
            bucket["cache_read_tokens"] += int(r.get("cache_read_tokens") or 0)
            # rows written before cache_read_tokens existed carry no key: only count the ones
            # that actually reported a hit figure, so a mixed day does not look like a 0% hit
            if "cache_read_tokens" in r:
                bucket["priced_rows"] += 1
                bucket["priced_prompt_tokens"] += int(r.get("prompt_tokens") or 0)
            bucket["cost_cny"] = round(bucket["cost_cny"] + float(r.get("cost_cny") or 0.0), 6)
            bucket["errors"] += 1 if r.get("error") else 0

    by_channel: dict[str, dict[str, Any]] = {}
    for channel, channel_rs in channel_rows.items():
        bucket = _empty_bucket()
        for r in channel_rs:
            bucket["turns"] += 1
            bucket["prompt_tokens"] += int(r.get("prompt_tokens") or 0)
            bucket["completion_tokens"] += int(r.get("completion_tokens") or 0)
            bucket["cache_read_tokens"] += int(r.get("cache_read_tokens") or 0)
            if "cache_read_tokens" in r:
                bucket["priced_rows"] += 1
                bucket["priced_prompt_tokens"] += int(r.get("prompt_tokens") or 0)
            bucket["cost_cny"] = round(bucket["cost_cny"] + float(r.get("cost_cny") or 0.0), 6)
            bucket["errors"] += 1 if r.get("error") else 0
        bucket["tool_calls"] = sum(int(r.get("tool_calls") or 0) for r in channel_rs)
        bucket["turn_s"] = _latency_block(channel_rs)
        if bucket["priced_prompt_tokens"]:
            bucket["hit_share"] = round(
                bucket["cache_read_tokens"] / bucket["priced_prompt_tokens"], 4
            )
        by_channel[channel] = bucket
    by_channel = dict(sorted(by_channel.items(), key=lambda kv: (-kv[1]["turns"], kv[0])))

    for bucket in list(by_model.values()) + list(by_day.values()):
        if bucket["priced_prompt_tokens"]:
            bucket["hit_share"] = round(
                bucket["cache_read_tokens"] / bucket["priced_prompt_tokens"], 4
            )

    trace_summary = trace.summarize(spans)
    priced = [r for r in rows if "cache_read_tokens" in r]
    priced_pt = sum(int(r.get("prompt_tokens") or 0) for r in priced)
    priced_hit = sum(int(r.get("cache_read_tokens") or 0) for r in priced)
    cache_hit = {
        "priced_rows": len(priced),
        "legacy_rows": turns - len(priced),
        "hit_share": round(priced_hit / priced_pt, 4) if priced_pt else None,
        # days on which no row reported a hit count — their cost is list price, not a 0% hit
        "unknown_days": sorted(day for day, b in by_day.items() if b["hit_share"] is None),
    }
    return {
        "dirs": len(list(output_dirs)),
        "days": days,
        "turns": turns,
        "errors": errors,
        "error_rate": round(errors / turns, 4) if turns else 0.0,
        "cost_cny": round(float(total.get("cost_cny") or 0.0), 6),
        "prompt_tokens": int(total.get("prompt_tokens") or 0),
        "completion_tokens": int(total.get("completion_tokens") or 0),
        "tool_calls": int(total.get("tool_calls") or 0),
        "turn_s": {
            "avg": round(sum(turn_s) / len(turn_s), 2) if turn_s else 0.0,
            "p50": round(_pct(turn_s, 0.5), 2),
            "p95": round(_pct(turn_s, 0.95), 2),
            "max": round(max(turn_s), 2) if turn_s else 0.0,
        },
        "by_model": dict(sorted(by_model.items(), key=lambda kv: (-kv[1]["cost_cny"], kv[0]))),
        "by_day": dict(sorted(by_day.items())),
        "by_channel": by_channel,
        "cache_hit": cache_hit,
        "reprice": _reprice_block(rows, spans) if reprice else None,
        "tools": trace_summary["tools"],
        "llm": {
            "calls": trace_summary["llm_calls"],
            "ms_p50": trace_summary["llm_ms_p50"],
            "ms_p95": trace_summary["llm_ms_p95"],
            "span_errors": trace_summary["errors"],
        },
        "events": dict(sorted(events.items())),
        "event_rollup": {k: events.get(k, 0) for k in EVENT_ROLLUP},
    }


def _reprice_block(
    rows: list[dict[str, Any]], spans: list[dict[str, Any]]
) -> dict[str, Any] | None:
    measured = reprice.measured_factors(spans)
    days = reprice.reprice_days(rows, measured)
    if not days:
        return None
    return {"measured": measured, "days": days, "total": reprice.summarize(days)}


def _empty_bucket() -> dict[str, Any]:
    return {
        "turns": 0,
        "prompt_tokens": 0,
        "completion_tokens": 0,
        "cache_read_tokens": 0,
        "priced_rows": 0,
        "priced_prompt_tokens": 0,
        "hit_share": None,
        "cost_cny": 0.0,
        "errors": 0,
    }


def render_text(data: dict[str, Any], *, top_tools: int = 8) -> str:
    """Compact human-readable dashboard for :func:`aggregate` output."""
    window = f"{data['days']:.0f}d" if data.get("days") else "all"
    ts = data["turn_s"]
    lines = [
        f"agent³ metrics — {data['dirs']} dir(s), window={window}",
        f"turns {data['turns']} | errors {data['errors']} ({data['error_rate'] * 100:.1f}%) "
        f"| cost ¥{data['cost_cny']:.4f} "
        f"| tokens {data['prompt_tokens']}+{data['completion_tokens']} "
        f"| tool_calls {data['tool_calls']}",
        f"turn latency: avg {ts['avg']:.1f}s p50 {ts['p50']:.1f}s p95 {ts['p95']:.1f}s "
        f"max {ts['max']:.1f}s | llm calls {data['llm']['calls']} "
        f"(p50 {data['llm']['ms_p50']:.0f}ms p95 {data['llm']['ms_p95']:.0f}ms)",
        "events: "
        + " ".join(f"{k}={v}" for k, v in data["event_rollup"].items() if v)
        + ("" if any(data["event_rollup"].values()) else "none"),
    ]
    ch = data.get("cache_hit") or {}
    if ch.get("priced_rows") or ch.get("legacy_rows"):
        hit_txt = (
            f"cache-hit {ch['hit_share'] * 100:.0f}% of {ch['priced_rows']} rows"
            if ch.get("hit_share") is not None
            else f"cache-hit n/a ({ch['priced_rows']} rows)"
        )
        if ch.get("legacy_rows"):
            hit_txt += f"; {ch['legacy_rows']} older rows predate cache_read_tokens (list price)"
            if data.get("reprice") is None:
                hit_txt += " — --reprice estimates the real bill"
        lines.append(hit_txt)
    if data["by_model"]:
        lines.append("by model:")
        for model, b in data["by_model"].items():
            lines.append(
                f"  {model:<24} turns={b['turns']:<4} err={b['errors']:<3} "
                f"tokens={b['prompt_tokens']}+{b['completion_tokens']} "
                f"cost=¥{b['cost_cny']:.4f}"
            )
    tools = list(data["tools"].items())[:top_tools]
    if tools:
        lines.append("tools:")
        for name, t in tools:
            avg = (t["total_ms"] / t["calls"]) if t["calls"] else 0.0
            lines.append(
                f"  {name:<24} calls={t['calls']:<4} err={t['errors']:<3} "
                f"avg={avg:.0f}ms total={t['total_ms']:.0f}ms"
            )
    if data.get("by_channel"):
        lines.append("by channel:")
        for channel, b in data["by_channel"].items():
            ts_ch = b["turn_s"]
            lines.append(
                f"  {channel:<18} turns={b['turns']:<4} err={b['errors']:<3} "
                f"p50={ts_ch['p50']:.1f}s p95={ts_ch['p95']:.1f}s "
                f"tools={b.get('tool_calls', 0):<4} cost=¥{b['cost_cny']:.4f}"
            )
    if data["by_day"]:
        lines.append("by day:")
        for day, b in list(data["by_day"].items())[-7:]:
            hit = f"{b['hit_share'] * 100:.0f}%" if b.get("hit_share") is not None else "n/a"
            lines.append(
                f"  {day} turns={b['turns']:<4} err={b['errors']:<3} cost=¥{b['cost_cny']:.4f} "
                f"hit={hit}"
            )
        unknown = list(ch.get("unknown_days") or [])
        if unknown:
            lines.append(
                f"  cache-hit n/a on {len(unknown)} day(s): {', '.join(unknown)} "
                "(their rows predate cache_read_tokens; cost shown is list price)"
            )
    rep = data.get("reprice")
    if rep:
        lines.append("reprice (legacy rows scaled by the cache-hit ratio measured in traces):")
        for row in rep["days"]:
            src = "measured" if row["measured"] else f"factor from {row['factor_day']}"
            lines.append(
                f"  {row['day']} billed ¥{row['billed']:.4f} → est ¥{row['estimate']:.4f} "
                f"· x{row['factor']:.3f} @ hit {row['hit_share'] * 100:.0f}% ({src}) "
                f"· legacy ¥{row['legacy_billed']:.4f}"
            )
        tot = rep["total"]
        lines.append(
            f"  total billed ¥{tot['billed']:.4f} → est ¥{tot['estimate']:.4f} "
            f"(legacy ¥{tot['legacy_billed']:.4f})"
        )
    return "\n".join(lines)
