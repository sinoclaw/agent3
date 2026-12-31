"""SQLite mirror for agent³ conversation persistence.

JSONL files (``messages.jsonl`` / ``transcript.jsonl`` / ``messages.archive.jsonl``)
stay the primary, human-readable record; every append is also mirrored into a
per-session SQLite database (``messages.db``, WAL mode) with FTS5 trigram index
so long conversations can be searched without scanning/growing JSONL files.

The mirror is best-effort: a failing DB write logs a warning but never breaks
the JSONL write path. ``load_messages`` can use the DB as a fallback when the
JSONL file is missing. Existing sessions can be backfilled with
``agent3 sessions reindex``.
"""

from __future__ import annotations

import json
import logging
import sqlite3
import time
from pathlib import Path
from typing import Any, Iterable

log = logging.getLogger(__name__)

DB_FILE = "messages.db"
SCHEMA = """
CREATE TABLE IF NOT EXISTS turns (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts REAL NOT NULL,
    turn INTEGER NOT NULL,
    user TEXT NOT NULL,
    assistant TEXT NOT NULL
);
CREATE VIRTUAL TABLE IF NOT EXISTS turns_fts USING fts5(
    user, assistant, content='turns', content_rowid='id', tokenize='trigram'
);
CREATE TRIGGER IF NOT EXISTS turns_ai AFTER INSERT ON turns BEGIN
    INSERT INTO turns_fts(rowid, user, assistant) VALUES (new.id, new.user, new.assistant);
END;
CREATE TRIGGER IF NOT EXISTS turns_ad AFTER DELETE ON turns BEGIN
    INSERT INTO turns_fts(turns_fts, rowid, user, assistant) VALUES('delete', old.id, old.user, old.assistant);
END;
CREATE TRIGGER IF NOT EXISTS turns_au AFTER UPDATE ON turns BEGIN
    INSERT INTO turns_fts(turns_fts, rowid, user, assistant) VALUES('delete', old.id, old.user, old.assistant);
    INSERT INTO turns_fts(rowid, user, assistant) VALUES (new.id, new.user, new.assistant);
END;
CREATE TABLE IF NOT EXISTS message_batches (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts REAL NOT NULL,
    payload TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS archives (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts REAL NOT NULL,
    payload TEXT NOT NULL
);
"""


def db_path(session_dir: Path | str) -> Path:
    return Path(session_dir) / DB_FILE


def connect(session_dir: Path | str) -> sqlite3.Connection:
    """Open (creating schema if needed) the session's SQLite mirror."""
    path = db_path(session_dir)
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path), timeout=5.0)
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA synchronous=NORMAL")
    conn.executescript(SCHEMA)
    try:
        path.chmod(0o600)
    except OSError:
        pass
    return conn


def _safe(session_dir: Path | str, fn) -> None:
    try:
        conn = connect(session_dir)
        try:
            fn(conn)
            conn.commit()
        finally:
            conn.close()
    except Exception:  # noqa: BLE001
        log.warning("conversation sqlite mirror failed dir=%s", session_dir, exc_info=True)


def append_turn(session_dir: Path | str, turn: int, user: str, assistant: str, ts: float) -> None:
    def _run(conn: sqlite3.Connection) -> None:
        conn.execute(
            "INSERT INTO turns(ts, turn, user, assistant) VALUES(?,?,?,?)",
            (float(ts), int(turn), str(user or ""), str(assistant or "")),
        )

    _safe(session_dir, _run)


def append_message_batch(session_dir: Path | str, payload: dict[str, Any]) -> None:
    ts = float(payload.get("ts") or time.time())

    def _run(conn: sqlite3.Connection) -> None:
        conn.execute(
            "INSERT INTO message_batches(ts, payload) VALUES(?,?)",
            (ts, json.dumps(payload, ensure_ascii=False, default=str)),
        )

    _safe(session_dir, _run)


def replace_message_batches(session_dir: Path | str, payload: dict[str, Any]) -> None:
    ts = float(payload.get("ts") or time.time())

    def _run(conn: sqlite3.Connection) -> None:
        conn.execute("DELETE FROM message_batches")
        conn.execute(
            "INSERT INTO message_batches(ts, payload) VALUES(?,?)",
            (ts, json.dumps(payload, ensure_ascii=False, default=str)),
        )

    _safe(session_dir, _run)


def append_archive(session_dir: Path | str, payload: dict[str, Any]) -> None:
    ts = float(payload.get("ts") or time.time())

    def _run(conn: sqlite3.Connection) -> None:
        conn.execute(
            "INSERT INTO archives(ts, payload) VALUES(?,?)",
            (ts, json.dumps(payload, ensure_ascii=False, default=str)),
        )

    _safe(session_dir, _run)


def load_latest_messages_payload(session_dir: Path | str) -> dict[str, Any] | None:
    """Latest message batch from the SQLite mirror (fallback when JSONL is absent)."""
    path = db_path(session_dir)
    if not path.is_file():
        return None
    try:
        conn = sqlite3.connect(str(path), timeout=2.0)
        try:
            row = conn.execute(
                "SELECT payload FROM message_batches ORDER BY id DESC LIMIT 1"
            ).fetchone()
        finally:
            conn.close()
    except Exception:  # noqa: BLE001
        return None
    if not row:
        return None
    try:
        data = json.loads(row[0])
    except ValueError:
        return None
    return data if isinstance(data, dict) else None


def read_turns_from_db(session_dir: Path | str) -> list[dict[str, Any]]:
    path = db_path(session_dir)
    if not path.is_file():
        return []
    try:
        conn = sqlite3.connect(str(path), timeout=2.0)
        try:
            rows = conn.execute(
                "SELECT turn, user, assistant, ts FROM turns ORDER BY id"
            ).fetchall()
        finally:
            conn.close()
    except Exception:  # noqa: BLE001
        return []
    return [
        {"turn": r[0], "user": r[1], "assistant": r[2], "ts": r[3]} for r in rows
    ]


def reindex_session(session_dir: Path | str, *, force: bool = False) -> dict[str, int]:
    """Rebuild ``messages.db`` from the JSONL files of one session."""
    from . import store

    sd = Path(session_dir)
    db = db_path(sd)
    if db.exists():
        if not force:
            return {"turns": 0, "batches": 0, "archives": 0, "skipped": 1}
        db.unlink()
    for suffix in ("-wal", "-shm"):
        p = sd / (DB_FILE + suffix)
        if p.exists():
            p.unlink()
    turns = store.read_jsonl(sd / store.TRANSCRIPT_FILE)
    batches = store.read_jsonl(sd / store.HISTORY_FILE)
    archives = store.read_jsonl(sd / store.ARCHIVE_FILE)
    if not (turns or batches or archives):
        return {"turns": 0, "batches": 0, "archives": 0, "skipped": 0}
    conn = connect(sd)
    try:
        for row in turns:
            try:
                conn.execute(
                    "INSERT INTO turns(ts, turn, user, assistant) VALUES(?,?,?,?)",
                    (
                        float(row.get("ts") or 0),
                        int(row.get("turn") or 0),
                        str(row.get("user") or ""),
                        str(row.get("assistant") or ""),
                    ),
                )
            except (ValueError, TypeError):
                continue
        for row in batches:
            conn.execute(
                "INSERT INTO message_batches(ts, payload) VALUES(?,?)",
                (float(row.get("ts") or 0), json.dumps(row, ensure_ascii=False, default=str)),
            )
        for row in archives:
            conn.execute(
                "INSERT INTO archives(ts, payload) VALUES(?,?)",
                (float(row.get("ts") or 0), json.dumps(row, ensure_ascii=False, default=str)),
            )
        conn.commit()
    finally:
        conn.close()
    return {"turns": len(turns), "batches": len(batches), "archives": len(archives), "skipped": 0}


def _session_key(sd: Path) -> str:
    meta = sd / "session.json"
    if meta.is_file():
        try:
            key = str(json.loads(meta.read_text(encoding="utf-8")).get("session") or "")
            if key:
                return key
        except Exception:  # noqa: BLE001
            pass
    return sd.name


def iter_session_dirs(dirs: Iterable[Path | str]) -> list[Path]:
    out: list[Path] = []
    for base in dirs:
        base = Path(base)
        if not base.is_dir():
            continue
        for sd in sorted(base.iterdir()):
            if sd.is_dir() and (
                db_path(sd).is_file()
                or (sd / "transcript.jsonl").is_file()
            ):
                out.append(sd)
    return out


def search_turns(dirs: Iterable[Path | str], query: str, limit: int = 5) -> list[dict[str, Any]]:
    """Search all mirrored turns; returns newest-first matches across sessions."""
    terms = [t for t in str(query or "").split() if t.strip()]
    if not terms:
        return []
    hits: list[dict[str, Any]] = []
    for sd in iter_session_dirs(dirs):
        key = _session_key(sd)
        db = db_path(sd)
        rows: list[tuple[int, str, str, float]] = []
        if db.is_file():
            try:
                conn = sqlite3.connect(str(db), timeout=2.0)
                try:
                    if all(len(t) >= 3 for t in terms):
                        match = " AND ".join('"' + t.replace('"', '""') + '"' for t in terms)
                        try:
                            rows = conn.execute(
                                "SELECT t.turn, t.user, t.assistant, t.ts FROM turns_fts f "
                                "JOIN turns t ON t.id = f.rowid WHERE turns_fts MATCH ? "
                                "ORDER BY t.id DESC LIMIT ?",
                                (match, max(limit, 1)),
                            ).fetchall()
                        except sqlite3.OperationalError:
                            rows = []
                    if not rows:
                        cond = " AND ".join(
                            ["(instr(lower(user), ?) > 0 OR instr(lower(assistant), ?) > 0)" for _ in terms]
                        )
                        params: list[Any] = []
                        for t in terms:
                            params.extend([t.lower(), t.lower()])
                        params.append(max(limit * 2, 10))
                        rows = conn.execute(
                            f"SELECT turn, user, assistant, ts FROM turns WHERE {cond} "
                            "ORDER BY id DESC LIMIT ?",
                            params,
                        ).fetchall()
                finally:
                    conn.close()
            except Exception:  # noqa: BLE001
                log.warning("sqlite search failed session=%s", key, exc_info=True)
        if not rows:
            # fall back to JSONL transcript
            transcript = sd / "transcript.jsonl"
            if transcript.is_file():
                try:
                    for line in transcript.read_text(encoding="utf-8", errors="replace").splitlines():
                        line = line.strip()
                        if not line:
                            continue
                        try:
                            row = json.loads(line)
                        except ValueError:
                            continue
                        if not isinstance(row, dict):
                            continue
                        blob = f"{row.get('user', '')}\n{row.get('assistant', '')}".lower()
                        if all(t.lower() in blob for t in terms):
                            rows.append(
                                (
                                    int(row.get("turn") or 0),
                                    str(row.get("user") or ""),
                                    str(row.get("assistant") or ""),
                                    float(row.get("ts") or 0),
                                )
                            )
                    rows = list(reversed(rows))
                except Exception:  # noqa: BLE001
                    rows = []
        for turn, user, assistant, ts in rows[: max(0, limit - len(hits))]:
            hits.append(
                {
                    "session": key,
                    "turn": int(turn or 0),
                    "user": str(user or ""),
                    "assistant": str(assistant or ""),
                    "ts": float(ts or 0.0),
                }
            )
            if len(hits) >= limit:
                return hits
    return hits


def stats(dirs: Iterable[Path | str]) -> dict[str, Any]:
    dirs_list = list(dirs)
    sessions = iter_session_dirs(dirs_list)
    total_turns = total_batches = 0
    db_sessions = 0
    db_bytes = 0
    for sd in sessions:
        db = db_path(sd)
        if db.is_file():
            db_sessions += 1
            try:
                db_bytes += db.stat().st_size
                conn = sqlite3.connect(str(db), timeout=2.0)
                try:
                    total_turns += conn.execute("SELECT COUNT(*) FROM turns").fetchone()[0]
                    total_batches += conn.execute("SELECT COUNT(*) FROM message_batches").fetchone()[0]
                finally:
                    conn.close()
                continue
            except Exception:  # noqa: BLE001
                pass
        from . import store

        total_turns += len(store.read_jsonl(sd / store.TRANSCRIPT_FILE))
    return {
        "sessions": len(sessions),
        "db_sessions": db_sessions,
        "turns": total_turns,
        "message_batches": total_batches,
        "db_bytes": db_bytes,
    }
