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
    if not user and not assistant:
        return False
    stamp = datetime.fromtimestamp(float(ts or time.time()), tz=UTC)
    messages: list[dict[str, Any]] = []
    if user:
        messages.append(
            {
                "id": f"{turn}:user",
                "role": "user",
                "content": str(user),
                "timestamp": stamp,
            }
        )
    if assistant:
        messages.append(
            {
                "id": f"{turn}:assistant",
                "role": "assistant",
                "content": str(assistant),
                "timestamp": stamp,
            }
        )
    try:
        _run(lambda: _append_async(bank, sid, messages))
        return True
    except Exception:
        log.warning("Hindsight session append failed session=%s", sid, exc_info=True)
        return False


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
    try:
        return _run(lambda: _search_async(bank, str(query or ""), int(limit or 5)))
    except Exception:
        log.warning("Hindsight session search failed bank=%s", bank, exc_info=True)
        return []


async def _turns_async(bank: str, session_id: str, limit: int) -> list[dict[str, Any]]:
    c = _client()
    try:
        res = await c.sessions.list_session_turns(
            bank_id=bank, session_id=session_id, limit=max(1, min(int(limit or 10), 1000))
        )
        out: list[dict[str, Any]] = []
        for item in res.items or []:
            turn = getattr(item, "actual_instance", item)
            out.append(
                {
                    "seq": int(getattr(turn, "seq", 0) or 0),
                    "id": str(getattr(turn, "id", "") or ""),
                    "at": getattr(turn, "at", None),
                    "content": str(getattr(turn, "content", "") or ""),
                    "role": str(getattr(turn, "role", "") or ""),
                    "tool_calls": getattr(turn, "tool_calls", None) or [],
                }
            )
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
    # list_session_turns returns in seq order; keep the tail requested.
    return turns[-max(1, int(limit or 10)) :]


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
