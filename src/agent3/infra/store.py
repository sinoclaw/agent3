"""Session persistence for agent³.

Layout of one session directory (``<output>/sessions/<sha1(key)[:12]>/``)::

    workspace/          the agent's editable harness + files
    transcript.jsonl    {v, turn, user, assistant, ts} — human-readable log
    messages.jsonl      {v, ts, messages:[…]}          — full message history
                        (LangChain serialised, tool calls included) for restart
    session.json        counters / usage / cost snapshot (atomic rewrite)
    events.jsonl        structured observability events (see obs.py)
    images/ tts/ …      session media

Writes are atomic or fcntl-locked appends so a crash or a concurrent reader
never sees a half-written line; ``load_messages`` falls back to the old
text-only transcript for sessions created before messages.jsonl existed.
"""

from __future__ import annotations

import fcntl
import json
import os
import tempfile
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator

from . import convdb

SCHEMA_VERSION = 2
HISTORY_FILE = "messages.jsonl"
TRANSCRIPT_FILE = "transcript.jsonl"
SESSION_FILE = "session.json"
INFLIGHT_FILE = "inflight.json"


@contextmanager
def _locked(path: Path) -> Iterator[Any]:
    """Exclusive advisory lock on ``path`` (creating it if needed)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a+", encoding="utf-8") as fh:
        fcntl.flock(fh.fileno(), fcntl.LOCK_EX)
        try:
            yield fh
        finally:
            fcntl.flock(fh.fileno(), fcntl.LOCK_UN)


def append_jsonl(path: Path, record: dict[str, Any]) -> None:
    """Append one JSON line under an exclusive lock, flushed and fsynced."""
    path = Path(path)
    line = json.dumps(record, ensure_ascii=False, default=str) + "\n"
    with _locked(path) as fh:
        fh.seek(0, os.SEEK_END)
        fh.write(line)
        fh.flush()
        os.fsync(fh.fileno())


def read_jsonl(path: Path | str) -> list[dict[str, Any]]:
    """Read JSON lines, skipping malformed/truncated ones."""
    p = Path(path)
    if not p.is_file():
        return []
    rows: list[dict[str, Any]] = []
    for line in p.read_text(encoding="utf-8", errors="replace").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            row = json.loads(line)
        except ValueError:
            continue
        if isinstance(row, dict):
            rows.append(row)
    return rows


def atomic_write_text(path: Path | str, text: str) -> None:
    """Write via a unique temp file in the same directory + ``os.replace``.

    The temp name must be unique per call: concurrent writers in one process used to share
    ``<name>.tmp<pid>`` and could rename/truncate each other's file (FileNotFoundError or
    interleaved JSON).
    """
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{p.name}.tmp", dir=str(p.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(text)
        os.replace(tmp_name, p)
    except BaseException:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


def atomic_write_json(path: Path | str, data: Any) -> None:
    atomic_write_text(path, json.dumps(data, ensure_ascii=False, indent=2) + "\n")


def append_transcript(session_dir: Path | str, turn: int, user: str, assistant: str) -> None:
    from ..core import guard

    # never persist credentials at rest (chat text may quote tokens/keys)
    row = {
        "v": SCHEMA_VERSION,
        "turn": turn,
        "user": guard.redact_secrets(user),
        "assistant": guard.redact_secrets(assistant),
        "ts": round(time.time(), 3),
    }
    append_jsonl(Path(session_dir) / TRANSCRIPT_FILE, row)
    convdb.append_turn(session_dir, turn, row["user"], row["assistant"], row["ts"])


def write_inflight(session_dir: Path | str, record: dict[str, Any]) -> None:
    """Write-ahead marker for a turn that is about to run (crash recovery).

    Written (atomically) *before* the agent invoke and removed when the turn has
    finished.  A marker that is still there at boot means the process died in the
    middle of that turn — :func:`agent3.core.turn_engine.TurnEngine.recover_interrupted`
    turns it into a transcript row plus a user-facing notice.
    """
    from ..core import guard

    data = dict(record)
    data["user"] = guard.redact_secrets(str(data.get("user") or ""))
    data.setdefault("ts", round(time.time(), 3))
    data.setdefault("pid", os.getpid())
    try:
        atomic_write_json(Path(session_dir) / INFLIGHT_FILE, data)
    except Exception:  # noqa: BLE001  (a failed marker must never block the turn)
        pass


def read_inflight(session_dir: Path | str) -> dict[str, Any] | None:
    p = Path(session_dir) / INFLIGHT_FILE
    try:
        doc = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return doc if isinstance(doc, dict) and doc else None


def clear_inflight(session_dir: Path | str) -> None:
    try:
        (Path(session_dir) / INFLIGHT_FILE).unlink(missing_ok=True)
    except OSError:
        pass


def append_messages(session_dir: Path | str, messages: list[Any]) -> None:
    """Persist one turn's LangChain messages (tool calls, tool results included)."""
    from langchain_core.messages import messages_to_dict

    from ..core import guard

    serialised = guard.scrub_value(messages_to_dict(list(messages)), pii=False)
    row = {"v": SCHEMA_VERSION, "ts": round(time.time(), 3), "messages": serialised}
    append_jsonl(Path(session_dir) / HISTORY_FILE, row)
    convdb.append_message_batch(session_dir, row)


def rewrite_messages(session_dir: Path | str, messages: list[Any]) -> None:
    """Replace the persisted history with ``messages`` (used after context compaction).

    ``messages.jsonl`` becomes a single row holding the whole (compacted) history, so
    later ``append_messages`` calls simply add to it and ``load_messages`` keeps working.
    """
    from langchain_core.messages import messages_to_dict

    from ..core import guard

    serialised = guard.scrub_value(messages_to_dict(list(messages)), pii=False)
    row = {"v": SCHEMA_VERSION, "ts": round(time.time(), 3), "messages": serialised}
    # one JSON line (read_jsonl reads the file line by line; pretty-printed JSON would be skipped)
    atomic_write_text(
        Path(session_dir) / HISTORY_FILE, json.dumps(row, ensure_ascii=False, default=str) + "\n"
    )
    convdb.replace_message_batches(session_dir, row)


ARCHIVE_FILE = "messages.archive.jsonl"


def archive_messages(session_dir: Path | str, messages: list[Any]) -> None:
    """Keep the pre-compaction messages in ``messages.archive.jsonl`` (never dropped silently)."""
    if not messages:
        return
    from langchain_core.messages import messages_to_dict

    from ..core import guard

    serialised = guard.scrub_value(messages_to_dict(list(messages)), pii=False)
    row = {"v": SCHEMA_VERSION, "ts": round(time.time(), 3), "messages": serialised}
    append_jsonl(Path(session_dir) / ARCHIVE_FILE, row)
    convdb.append_archive(session_dir, row)


def load_messages(session_dir: Path | str) -> list[Any] | None:
    """Full message history from ``messages.jsonl`` (None when the file is absent/empty)."""
    path = Path(session_dir) / HISTORY_FILE
    rows = read_jsonl(path)
    if not rows:
        # fallback: SQLite mirror (only when JSONL is missing/empty)
        payload = convdb.load_latest_messages_payload(session_dir)
        rows = [payload] if payload else []
    if not rows:
        return None
    from langchain_core.messages import messages_from_dict

    messages: list[Any] = []
    for row in rows:
        raw = row.get("messages")
        if not isinstance(raw, list):
            continue
        try:
            messages.extend(messages_from_dict(raw))
        except Exception:  # noqa: BLE001  (skip a corrupt row, keep the rest)
            continue
    return messages or None


def load_transcript_history(session_dir: Path | str) -> list[Any]:
    """Legacy fallback: rebuild a text-only history from ``transcript.jsonl``."""
    history: list[Any] = []
    for row in read_jsonl(Path(session_dir) / TRANSCRIPT_FILE):
        if row.get("user"):
            history.append({"role": "user", "content": row["user"]})
        if row.get("assistant"):
            history.append({"role": "assistant", "content": row["assistant"]})
    return history


def load_history(session_dir: Path | str) -> list[Any]:
    """Best available history: full messages first, transcript fallback."""
    msgs = load_messages(session_dir)
    if msgs:
        return msgs
    return load_transcript_history(session_dir)


def save_session_meta(session_dir: Path | str, meta: dict[str, Any]) -> None:
    atomic_write_json(Path(session_dir) / SESSION_FILE, meta)


def load_session_meta(session_dir: Path | str) -> dict[str, Any]:
    path = Path(session_dir) / SESSION_FILE
    if not path.is_file():
        return {}
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return doc if isinstance(doc, dict) else {}


def prune_sessions(sessions_root: Path | str, older_than_days: float) -> list[Path]:
    """Delete session dirs untouched for more than ``older_than_days`` days.

    Returns the removed paths.  ``older_than_days <= 0`` disables pruning.
    """
    root = Path(sessions_root)
    removed: list[Path] = []
    if older_than_days <= 0 or not root.is_dir():
        return removed
    cutoff = time.time() - float(older_than_days) * 86400
    import shutil

    for d in sorted(root.iterdir()):
        if not d.is_dir():
            continue
        newest = 0.0
        for p in d.rglob("*"):
            try:
                newest = max(newest, p.stat().st_mtime)
            except OSError:
                continue
        if newest and newest < cutoff:
            shutil.rmtree(d, ignore_errors=True)
            removed.append(d)
    return removed
