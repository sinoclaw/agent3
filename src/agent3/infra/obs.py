"""Structured per-session observability events.

A turn binds its session directory to a context variable; anything that wants
to report (turn timings, token usage, tool decisions, hook blocks, approvals)
calls :func:`record` and the row lands in ``<session>/events.jsonl``.

Observability must never break a turn: every failure is swallowed.
"""

from __future__ import annotations

import contextvars
import json
import time
from pathlib import Path
from typing import Any

EVENTS_FILE = "events.jsonl"

_session_dir: contextvars.ContextVar[Path | None] = contextvars.ContextVar(
    "agent3_obs_session_dir", default=None
)


def set_session_dir(path: Path | str | None):  # noqa: ANN201
    """Bind the current context to a session dir (returns a token for :func:`reset`)."""
    return _session_dir.set(Path(path) if path else None)


def reset(token: Any) -> None:
    try:
        _session_dir.reset(token)
    except (ValueError, LookupError):
        pass


def current_session_dir() -> Path | None:
    return _session_dir.get()


def record(kind: str, **fields: Any) -> None:
    """Append one structured event to the bound session's ``events.jsonl``."""
    d = _session_dir.get()
    if d is None:
        return
    try:  # never let a secret/PII reach the on-disk event log
        from ..core import guard

        fields = guard.scrub_value(fields)
    except Exception:  # noqa: BLE001
        pass
    row = {"ts": round(time.time(), 3), "kind": kind, **fields}
    try:
        d.mkdir(parents=True, exist_ok=True)
        with (d / EVENTS_FILE).open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(row, ensure_ascii=False, default=str) + "\n")
    except Exception:  # noqa: BLE001
        return


def read_events(session_dir: Path | str) -> list[dict[str, Any]]:
    """Parse a session's events (tolerant of partial lines)."""
    path = Path(session_dir) / EVENTS_FILE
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


def summarize(session_dir: Path | str) -> dict[str, Any]:
    """Cheap roll-up for status endpoints / docs: counts by kind + token totals."""
    events = read_events(session_dir)
    counts: dict[str, int] = {}
    tokens = {"prompt_tokens": 0, "completion_tokens": 0}
    for row in events:
        kind = str(row.get("kind") or "?")
        counts[kind] = counts.get(kind, 0) + 1
        if kind == "turn":
            tokens["prompt_tokens"] += int(row.get("prompt_tokens") or 0)
            tokens["completion_tokens"] += int(row.get("completion_tokens") or 0)
    return {"counts": counts, "tokens": tokens, "events": len(events)}
