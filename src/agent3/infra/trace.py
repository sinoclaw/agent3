"""Per-call trace: one row per model call and per tool call.

``obs.py`` records *what happened* at the turn level (turn totals, decisions, hook
blocks, fallbacks); ``ledger.py`` writes the per-turn manifest.  Neither can answer
"which call inside this turn cost what" — a 60-second turn with 22 model calls and 30
tool calls is one row there.

This module is the span log: every LLM call and every tool call appends a row to
``<session>/trace.jsonl`` with its own duration, tokens, cost and status:

    {"ts":…, "kind": "llm"|"tool"|"turn", "name": …, "duration_ms": …,
     "prompt_tokens": …, "completion_tokens": …, "cost_cny": …,
     "status": "ok"|"error", "error": …, "turn": …}

The directory is taken from :func:`current_dir` — an explicit
:func:`set_dir` binding wins (bench rollouts bind their run dir), otherwise the
``obs`` session dir bound by the turn engine is used.  Failures are swallowed:
observability never breaks a turn.
"""

from __future__ import annotations

import contextvars
import hashlib
import json
import time
from pathlib import Path
from typing import Any

TRACE_FILE = "trace.jsonl"

_dir: contextvars.ContextVar[Path | None] = contextvars.ContextVar("agent3_trace_dir", default=None)


def set_dir(path: Path | str | None):
    """Bind the current context to a trace dir (returns a token for :func:`reset`)."""
    return _dir.set(Path(path) if path else None)


def reset(token: Any) -> None:
    try:
        _dir.reset(token)
    except (ValueError, LookupError):
        pass


def current_dir() -> Path | None:
    """Explicit binding first, else the session dir the ``obs`` layer is bound to."""
    d = _dir.get()
    if d is not None:
        return d
    from . import obs

    return obs.current_session_dir()


def digest_args(args: Any, *, limit: int = 12) -> str:
    """Short stable digest of tool arguments (never the raw args: they may hold secrets)."""
    text = json.dumps(args, sort_keys=True, default=str, ensure_ascii=False)
    return hashlib.sha1(text.encode("utf-8"), usedforsecurity=False).hexdigest()[:limit]


def record_span(kind: str, name: str, **fields: Any) -> None:
    """Append one span row to ``current_dir()/trace.jsonl`` (never raises)."""
    d = current_dir()
    if d is None:
        return
    try:  # never let a secret / PII reach the on-disk trace
        from ..core import guard

        fields = guard.scrub_value(fields)
    except Exception:
        pass
    row = {"ts": round(time.time(), 3), "kind": kind, "name": name, **fields}
    try:
        d.mkdir(parents=True, exist_ok=True)
        with (d / TRACE_FILE).open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(row, ensure_ascii=False, default=str) + "\n")
    except Exception:
        return


class span:
    """``with span("llm", model) as rec:`` — records duration + error status on exit."""

    def __init__(self, kind: str, name: str, **fields: Any) -> None:
        self.kind, self.name, self.fields = kind, name, fields
        self._t0 = 0.0
        self.fields.setdefault("status", "ok")

    def __enter__(self) -> span:
        self._t0 = time.perf_counter()
        return self

    def fail(self, exc: BaseException) -> None:
        self.fields["status"] = "error"
        self.fields["error"] = f"{type(exc).__name__}: {str(exc)[:300]}"

    def __exit__(self, exc_type, exc, _tb) -> bool:
        if exc is not None:
            self.fail(exc)
        self.fields["duration_ms"] = round((time.perf_counter() - self._t0) * 1000)
        record_span(self.kind, self.name, **self.fields)
        return False


def read_spans(session_dir: Path | str) -> list[dict[str, Any]]:
    """Parse one session's spans (tolerant of partial lines)."""
    path = Path(session_dir) / TRACE_FILE
    if not path.is_file():
        return []
    out: list[dict[str, Any]] = []
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        try:
            row = json.loads(line)
        except ValueError:
            continue
        if isinstance(row, dict):
            out.append(row)
    return out


def _label(d: Path, root: Path) -> str:
    """Session label for a trace dir: session.json key for gateway sessions, else its path."""
    from . import store

    meta = store.load_session_meta(d) or {}
    if meta.get("session"):
        return str(meta["session"])
    return d.relative_to(root).as_posix()


def read_all(output_dir: Path | str) -> list[dict[str, Any]]:
    """Every span under an output dir, oldest first.

    Looks in ``<dir>/trace.jsonl``, ``<dir>/sessions/*/trace.jsonl`` (gateway), ``<dir>/*/``
    (``agent3 ask`` / ``chat`` run dirs) and ``<dir>/executions/**/trace.jsonl`` (eval / bench).  Each row is tagged with
    ``session`` — the session key from ``session.json``, else the trace dir's relative path.
    """
    root = Path(output_dir)
    dirs: list[Path] = []
    if (root / TRACE_FILE).is_file():
        dirs.append(root)
    for pattern in ("sessions/*", "executions/**", "*"):
        dirs.extend(
            d for d in sorted(root.glob(pattern)) if d.is_dir() and (d / TRACE_FILE).is_file()
        )
    rows: list[dict[str, Any]] = []
    for d in dirs:
        key = _label(d, root)
        rows.extend({**r, "session": key} for r in read_spans(d))
    rows.sort(key=lambda r: float(r.get("ts") or 0))
    return rows


def _pct(values: list[float], q: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    idx = min(len(ordered) - 1, max(0, round(q * (len(ordered) - 1))))
    return ordered[idx]


def _ms(row: dict[str, Any]) -> float:
    return float(row.get("duration_ms") or 0.0)


def summarize(spans: list[dict[str, Any]]) -> dict[str, Any]:
    """Roll spans up: call counts, latency percentiles, tokens, cost, per-tool table."""
    llm = [r for r in spans if r.get("kind") == "llm"]
    tools = [r for r in spans if r.get("kind") == "tool"]
    llm_ms = [_ms(r) for r in llm]
    per_tool: dict[str, dict[str, Any]] = {}
    for r in tools:
        name = str(r.get("name") or "?")
        t = per_tool.setdefault(name, {"calls": 0, "errors": 0, "total_ms": 0.0})
        t["calls"] += 1
        t["errors"] += 1 if r.get("status") == "error" else 0
        t["total_ms"] = round(t["total_ms"] + _ms(r), 1)
    per_model: dict[str, dict[str, Any]] = {}
    for r in llm:
        name = str(r.get("name") or "?")
        m = per_model.setdefault(
            name,
            {
                "calls": 0,
                "prompt_tokens": 0,
                "completion_tokens": 0,
                "cache_read_tokens": 0,
                "cost_cny": 0.0,
            },
        )
        m["calls"] += 1
        m["prompt_tokens"] += int(r.get("prompt_tokens") or 0)
        m["completion_tokens"] += int(r.get("completion_tokens") or 0)
        m["cache_read_tokens"] += int(r.get("cache_read_tokens") or 0)
        m["cost_cny"] = round(m["cost_cny"] + float(r.get("cost_cny") or 0.0), 6)
    per_purpose: dict[str, dict[str, Any]] = {}
    for r in llm:
        purpose = str(r.get("purpose") or "chat")
        pur = per_purpose.setdefault(
            purpose,
            {
                "calls": 0,
                "prompt_tokens": 0,
                "completion_tokens": 0,
                "cost_cny": 0.0,
                "total_ms": 0.0,
            },
        )
        pur["calls"] += 1
        pur["prompt_tokens"] += int(r.get("prompt_tokens") or 0)
        pur["completion_tokens"] += int(r.get("completion_tokens") or 0)
        pur["cost_cny"] = round(pur["cost_cny"] + float(r.get("cost_cny") or 0.0), 6)
        pur["total_ms"] = round(pur["total_ms"] + _ms(r), 1)
    compacts = [r for r in spans if r.get("kind") == "compact"]
    slowest = sorted(spans, key=_ms, reverse=True)[:5]
    return {
        "llm_calls": len(llm),
        "tool_calls": len(tools),
        "errors": sum(1 for r in spans if r.get("status") == "error"),
        "prompt_tokens": sum(int(r.get("prompt_tokens") or 0) for r in llm),
        "completion_tokens": sum(int(r.get("completion_tokens") or 0) for r in llm),
        "cache_read_tokens": sum(int(r.get("cache_read_tokens") or 0) for r in llm),
        "cost_cny": round(sum(float(r.get("cost_cny") or 0.0) for r in llm), 6),
        "llm_ms": round(sum(llm_ms), 1),
        "tool_ms": round(sum(_ms(r) for r in tools), 1),
        "llm_ms_p50": round(_pct(llm_ms, 0.5), 1),
        "llm_ms_p95": round(_pct(llm_ms, 0.95), 1),
        "tools": dict(sorted(per_tool.items(), key=lambda kv: (-kv[1]["calls"], kv[0]))),
        "models": per_model,
        "purposes": dict(sorted(per_purpose.items(), key=lambda kv: (-kv[1]["cost_cny"], kv[0]))),
        "compact_calls": len(compacts),
        "compact_saved_chars": sum(
            max(0, int(r.get("chars_before") or 0) - int(r.get("chars_after") or 0))
            for r in compacts
        ),
        "slowest": [
            {
                "kind": r.get("kind"),
                "name": r.get("name"),
                "duration_ms": round(_ms(r), 1),
                "status": r.get("status"),
            }
            for r in slowest
        ],
        "spans": len(spans),
    }


def format_text(summary: dict[str, Any], spans: list[dict[str, Any]], limit: int = 20) -> str:
    """Human-readable trace roll-up + the most recent ``limit`` spans, one per line."""
    lines = [
        f"spans={summary['spans']} llm_calls={summary['llm_calls']} "
        f"tool_calls={summary['tool_calls']} errors={summary['errors']} "
        f"tokens={summary['prompt_tokens']}+{summary['completion_tokens']} "
        f"cost=¥{summary['cost_cny']:.4f}",
        f"llm_ms: total={summary['llm_ms']:.0f} p50={summary['llm_ms_p50']:.0f} "
        f"p95={summary['llm_ms_p95']:.0f}  tool_ms={summary['tool_ms']:.0f}",
    ]
    for name, t in list(summary["tools"].items())[:12]:
        errs = f" errors={t['errors']}" if t["errors"] else ""
        lines.append(f"  tool {name:24s} calls={t['calls']:3d} total={t['total_ms']:8.0f}ms{errs}")
    for name, m in summary["models"].items():
        lines.append(
            f"  llm  {name:24s} calls={m['calls']:3d} "
            f"tokens={m['prompt_tokens']}+{m['completion_tokens']} ¥{m['cost_cny']:.4f}"
        )
    purposes = summary.get("purposes") or {}
    if len(purposes) > 1 or (purposes and "chat" not in purposes):
        for purpose, pur in purposes.items():
            lines.append(
                f"  purpose {purpose:20s} calls={pur['calls']:3d} "
                f"tokens={pur['prompt_tokens']}+{pur['completion_tokens']} "
                f"¥{pur['cost_cny']:.4f} {pur['total_ms']:.0f}ms"
            )
    lines.extend(
        f"  compact dropped={int(r.get('dropped_messages') or 0):3d} "
        f"chars {int(r.get('chars_before') or 0)}→{int(r.get('chars_after') or 0)} "
        f"summary={int(r.get('summary_chars') or 0)} chunks={int(r.get('chunks') or 0)}"
        for r in [x for x in spans if x.get("kind") == "compact"][-5:]
    )
    for r in spans[-limit:]:
        when = time.strftime("%H:%M:%S", time.localtime(float(r.get("ts") or 0)))
        sess = f" {str(r['session'])[-26:]}" if r.get("session") else ""
        extra = ""
        if r.get("kind") == "llm":
            if r.get("purpose"):
                extra += f" [{r.get('purpose')}]"
            extra += (
                f" tok={int(r.get('prompt_tokens') or 0)}+{int(r.get('completion_tokens') or 0)}"
                f" ¥{float(r.get('cost_cny') or 0):.4f}"
            )
        if r.get("status") == "error":
            extra += f" ERROR={str(r.get('error') or '')[:60]}"
        lines.append(
            f"  {when}{sess} {r.get('kind')!s:4s} {str(r.get('name'))[:28]:28s} "
            f"{_ms(r):7.0f}ms{extra}"
        )
    return "\n".join(lines)
