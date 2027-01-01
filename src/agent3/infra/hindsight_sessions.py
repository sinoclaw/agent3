"""Hindsight sessions: conversation turns stored and searched by Hindsight.

This replaces the local SQLite conversation mirror as the searchable session store.
Hindsight's sessions API is the source of truth for session turns; the local JSONL
files remain the append-only human-readable journal/fallback.

The Hindsight ``sessions`` API is async even on the sync ``Hindsight`` client, so
the helpers here run a small asyncio loop.  Calls are best-effort: a Hindsight
failure must not break a chat turn.
"""

from __future__ import annotations

import asyncio
import atexit
import hashlib
import json
import logging
import os
import queue
import threading
import time
import uuid
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

log = logging.getLogger(__name__)


def _default_bank() -> str:
    from ..tools.memory import default_bank

    return default_bank()


def _client():
    from ..tools.memory import _client as _memory_client

    return _memory_client()


def session_id_for(session_dir: Path | str) -> str:
    """Stable Hindsight session id from a session dir (session key if present)."""
    sd = Path(session_dir)
    meta = sd / "session.json"
    if meta.is_file():
        try:
            key = str(json.loads(meta.read_text(encoding="utf-8")).get("session") or "").strip()
            if key:
                return key[:256]
        except Exception:
            pass
    return sd.name[:256]


def _run(coro_factory):
    """Run an async callable in a fresh loop, even when called inside a running loop."""
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(coro_factory())
    # Running inside an event loop (e.g. an async gateway/test): use a worker thread.
    with ThreadPoolExecutor(max_workers=1) as pool:
        return pool.submit(lambda: asyncio.run(coro_factory())).result(timeout=30)


async def _append_async(bank: str, sid: str, messages: list[dict[str, Any]]) -> None:
    from hindsight_client_api.models.content1 import Content1
    from hindsight_client_api.models.session_append_request import SessionAppendRequest
    from hindsight_client_api.models.session_message import SessionMessage

    c = _client()
    try:
        try:
            await c.acreate_bank(bank_id=bank, name=bank)
        except Exception:
            pass  # idempotent ensure; append below validates the bank
        req_messages = []
        for m in messages:
            content = m.get("content")
            if content is None:
                continue
            req_messages.append(
                SessionMessage(
                    id=str(m.get("id") or uuid.uuid4().hex),
                    role=str(m["role"]),
                    content=Content1(actual_instance=str(content)),
                    tool_calls=m.get("tool_calls"),
                    tool_call_id=m.get("tool_call_id"),
                    is_error=bool(m.get("is_error", False)),
                    timestamp=m.get("timestamp"),
                )
            )
        if not req_messages:
            return
        req = SessionAppendRequest(messages=req_messages, turn_end=False)
        await c.sessions.append_session(bank_id=bank, session_id=sid, session_append_request=req)
    finally:
        try:
            await c.aclose()
        except Exception:
            try:
                c.close()
            except Exception:
                pass


def message_id(turn: int, role: str, content: str) -> str:
    """Idempotency key for one mirrored message: the turn number alone is NOT unique.

    A gateway restart restarts the turn counter, so ``transcript.jsonl`` holds several
    turns numbered 94; Hindsight de-duplicates by message id and silently drops a message
    whose id it already has.  Hashing the text keeps re-appends of the same row idempotent
    (same id) while a recycled turn number with new text gets a new id.
    """
    digest = hashlib.sha256(f"{role}\0{content}".encode()).hexdigest()[:10]
    return f"{turn}:{role}:{digest}"


def _messages_for(
    turn: int,
    user: str,
    assistant: str,
    ts: float | None,
    *,
    sides: tuple[str, ...] = ("user", "assistant"),
) -> list[dict[str, Any]]:
    stamp = datetime.fromtimestamp(float(ts or time.time()), tz=UTC)
    out: list[dict[str, Any]] = []
    for role, text in (("user", user), ("assistant", assistant)):
        if role in sides and text:
            out.append(
                {
                    "id": message_id(turn, role, str(text)),
                    "role": role,
                    "content": str(text),
                    "timestamp": stamp,
                }
            )
    return out


def _send(bank: str, sid: str, messages: list[dict[str, Any]]) -> bool:
    try:
        _run(lambda: _append_async(bank, sid, messages))
        return True
    except Exception:
        log.warning("Hindsight session append failed session=%s", sid, exc_info=True)
        return False


def append_turn(
    session_dir: Path | str,
    turn: int,
    user: str,
    assistant: str,
    *,
    ts: float | None = None,
    bank_id: str | None = None,
) -> bool:
    """Append one user/assistant turn to the Hindsight session (best-effort)."""
    bank = bank_id or _default_bank()
    sid = session_id_for(session_dir)
    messages = _messages_for(turn, user, assistant, ts)
    if not messages:
        return False
    return _send(bank, sid, messages)


# --- background turn mirror -------------------------------------------------
#
# The reply path must not wait for Hindsight: a warm append costs ~1s and the embedded
# daemon cold-start (pg0 recovery) ~22s.  Turns are queued to ONE FIFO worker thread so
# per-session order is preserved, and a failed append never breaks a chat turn.  The
# JSONL transcript stays the synchronous fallback.  ``flush()`` drains what is queued
# (used by tests and once at process exit).

_QUEUE: queue.Queue[Callable[[], None]] = queue.Queue()
_WORKER_LOCK = threading.Lock()
_COND = threading.Condition()


class _MirrorState:
    """Worker handle + queue depth (attributes, so no module-level ``global``)."""

    worker: threading.Thread | None = None
    pending: int = 0


_STATE = _MirrorState()


def _worker_loop() -> None:
    while True:
        job = _QUEUE.get()
        try:
            job()
        except Exception:  # pragma: no cover - jobs already guard their own errors
            log.warning("Hindsight session mirror job failed", exc_info=True)
        finally:
            with _COND:
                _STATE.pending -= 1
                _COND.notify_all()
            _QUEUE.task_done()


def _ensure_worker() -> None:
    with _WORKER_LOCK:
        if _STATE.worker is None or not _STATE.worker.is_alive():
            _STATE.worker = threading.Thread(
                target=_worker_loop, name="agent3-session-mirror", daemon=True
            )
            _STATE.worker.start()


def submit_turn(
    session_dir: Path | str,
    turn: int,
    user: str,
    assistant: str,
    *,
    ts: float | None = None,
    bank_id: str | None = None,
    on_done: Callable[[bool], None] | None = None,
) -> bool:
    """Queue one turn mirror for the background worker (FIFO → per-session order kept).

    Returns True when the turn was queued; False for an empty turn (nothing to append).
    """
    if not user and not assistant:
        return False
    _ensure_worker()

    def _job() -> None:
        ok = append_turn(session_dir, turn, user, assistant, ts=ts, bank_id=bank_id)
        if on_done is not None:
            try:
                on_done(ok)
            except Exception:
                log.debug("session mirror callback failed", exc_info=True)

    with _COND:
        _STATE.pending += 1
    _QUEUE.put(_job)
    return True


def flush(timeout: float | None = None) -> bool:
    """Wait until every queued mirror ran (True) or ``timeout`` elapsed (False)."""
    with _COND:
        return bool(_COND.wait_for(lambda: _STATE.pending == 0, timeout))


def _flush_at_exit() -> None:
    """Drain queued mirrors at process exit (bounded: a cold daemon must not hang exit)."""
    try:
        limit = float(os.environ.get("AGENT3_HINDSIGHT_MIRROR_FLUSH", "5") or 5)
    except ValueError:
        limit = 5.0
    try:
        flush(timeout=max(0.0, limit))
    except Exception:  # pragma: no cover - never raise from atexit
        pass


atexit.register(_flush_at_exit)


async def _search_async(bank: str, query: str, limit: int) -> list[dict[str, Any]]:
    c = _client()
    try:
        res = await c.sessions.search_sessions(
            bank_id=bank, q=query, limit=max(1, min(int(limit or 5), 100))
        )
        out: list[dict[str, Any]] = [
            {
                "session_id": str(getattr(hit, "session_id", "") or ""),
                "seq": int(getattr(hit, "seq", 0) or 0),
                "role": str(getattr(hit, "role", "") or ""),
                "snippet": str(getattr(hit, "snippet", "") or ""),
                "score": float(getattr(hit, "score", 0.0) or 0.0),
                "at": getattr(hit, "at", None),
            }
            for hit in res.hits or []
        ]
        return out
    finally:
        try:
            await c.aclose()
        except Exception:
            try:
                c.close()
            except Exception:
                pass


def search(query: str, *, limit: int = 5, bank_id: str | None = None) -> list[dict[str, Any]]:
    """Search turns in the Hindsight bank; returns [] on failure/no hits."""
    bank = bank_id or _default_bank()
    terms = [t.lower() for t in str(query or "").split() if t.strip()]
    try:
        rows = _run(lambda: _search_async(bank, str(query or ""), int(limit or 5)))
    except Exception as exc:
        if "not found" in str(exc).lower() or "(404)" in str(exc):
            log.debug("Hindsight session search: bank %s not found", bank)
        else:
            log.warning("Hindsight session search failed bank=%s", bank, exc_info=True)
        return []
    # Hindsight's search endpoint can return low-score fallback rows from this bank even
    # when the query has no lexical match.  Keep the session_search contract (all terms
    # must appear) so callers fall back to local transcript scan instead of showing
    # unrelated conversations as "hits".
    if terms:
        rows = [
            r for r in rows if all(term in str(r.get("snippet") or "").lower() for term in terms)
        ]
    return rows


_PAGE_TURNS = 1000
_MAX_TURN_PAGES = 20


def _turn_row(item: Any) -> dict[str, Any]:
    turn = getattr(item, "actual_instance", item)
    return {
        "seq": int(getattr(turn, "seq", 0) or 0),
        "id": str(getattr(turn, "id", "") or ""),
        "at": getattr(turn, "at", None),
        "content": str(getattr(turn, "content", "") or ""),
        "role": str(getattr(turn, "role", "") or ""),
        "tool_calls": getattr(turn, "tool_calls", None) or [],
    }


async def _turns_async(bank: str, session_id: str, limit: int) -> list[dict[str, Any]]:
    """Read the session's turns in ``seq`` order, paging forward to reach the tail.

    ``list_session_turns`` has no offset and its ``limit`` truncates from the *start* of
    the session, so a single limited call returns the OLDEST turns -- i.e. ``session_read``
    showed the beginning of a long chat instead of its last turns.  Page forward (1000 per
    page, bounded) until the server says ``more`` is false; the caller keeps the tail.
    """
    c = _client()
    try:
        out: list[dict[str, Any]] = []
        from_seq: int | None = None
        for page in range(_MAX_TURN_PAGES):
            res = await c.sessions.list_session_turns(
                bank_id=bank,
                session_id=session_id,
                limit=_PAGE_TURNS,
                from_seq=from_seq,
            )
            items = res.items or []
            out.extend(_turn_row(item) for item in items)
            if not items or not getattr(res, "more", False) or page == _MAX_TURN_PAGES - 1:
                break
            last_seq = int(out[-1].get("seq") or 0)
            if last_seq <= 0:
                break
            from_seq = last_seq + 1
        return out
    finally:
        try:
            await c.aclose()
        except Exception:
            try:
                c.close()
            except Exception:
                pass


def read_turns(
    session_id: str, *, limit: int = 10, bank_id: str | None = None
) -> list[dict[str, Any]]:
    """Read the last ``limit`` turns of a Hindsight session; [] on failure."""
    bank = bank_id or _default_bank()
    if not str(session_id or "").strip():
        return []
    try:
        turns = _run(lambda: _turns_async(bank, str(session_id), int(limit or 10)))
    except Exception:
        log.warning("Hindsight session read failed session=%s", session_id, exc_info=True)
        return []
    # Turns come back in seq order (oldest first), so keep the tail requested.
    return turns[-max(1, int(limit or 10)) :]


_BACKFILL_SCAN = 20_000


def backfill_session(
    session_dir: Path | str,
    *,
    bank_id: str | None = None,
    dry_run: bool = False,
) -> dict[str, Any]:
    """Append transcript messages the Hindsight session is missing (a lost best-effort mirror).

    The mirror is best-effort: a crash, a timeout or a daemon hiccup drops a turn and nothing
    repaired it afterwards.  This walks ``transcript.jsonl`` in order and appends the messages
    the Hindsight session does not hold, oldest first and side by side (a row whose user line
    landed but whose reply did not is repaired too).  Matching is a multiset over
    ``(role, text)`` rather than over ids: the ids older messages were stored under were the
    bare turn number, which collides whenever a gateway restart resets the turn counter -- the
    very loss this repairs.
    """
    from . import store

    bank = bank_id or _default_bank()
    sd = Path(session_dir)
    rows = [r for r in store.read_jsonl(sd / store.TRANSCRIPT_FILE) if isinstance(r, dict)]
    sid = session_id_for(sd)
    # Presence, not counts: the question is whether Hindsight holds this text at all (the
    # same "继续" appears in dozens of turns, and identical text shares one message id).
    stored = {
        (str(t.get("role") or ""), str(t.get("content") or "").strip())
        for t in read_turns(sid, limit=_BACKFILL_SCAN, bank_id=bank)
    }
    missing: list[int] = []
    pending: list[tuple[int, list[str], dict[str, Any]]] = []
    for row in rows:
        try:
            turn = int(row.get("turn") or 0)
        except (TypeError, ValueError):
            continue
        if turn <= 0:
            continue
        sides = [
            role
            for role in ("user", "assistant")
            if str(row.get(role) or "").strip()
            and (role, str(row.get(role) or "").strip()) not in stored
        ]
        if sides:
            missing.append(turn)
            pending.append((turn, sides, row))
    appended = 0
    if not dry_run:
        for turn, sides, row in pending:
            # Use the row itself: turn numbers repeat across restarts, so a lookup by
            # number would repair the wrong (already mirrored) row.
            messages = _messages_for(
                turn,
                str(row.get("user") or ""),
                str(row.get("assistant") or ""),
                row.get("ts"),
                sides=tuple(sides),
            )
            appended += int(_send(bank, sid, messages))
    return {
        "session": sid,
        "dir": str(sd),
        "rows": len(rows),
        "missing": missing,
        "appended": appended,
        "dry_run": dry_run,
    }


def delete_session(session_id: str, *, bank_id: str | None = None) -> bool:
    """Best-effort delete of one Hindsight session (for tests/cleanup)."""
    bank = bank_id or _default_bank()

    async def _inner() -> None:
        c = _client()
        try:
            await c.sessions.delete_session(bank_id=bank, session_id=session_id)
        finally:
            try:
                await c.aclose()
            except Exception:
                pass

    try:
        _run(_inner)
        return True
    except Exception:
        log.warning("Hindsight session delete failed session=%s", session_id, exc_info=True)
        return False
