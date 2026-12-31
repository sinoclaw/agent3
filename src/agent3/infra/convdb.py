"""Central SQLite conversation store for agent³.

JSONL files (``messages.jsonl`` / ``transcript.jsonl`` / ``messages.archive.jsonl``)
stay the per-session human-readable record; every append is also mirrored into ONE
SQLite database per runs directory (``<runs>/conversations.db``, WAL mode) with
FTS5 trigram index, similar to Hermes' central ``state.db``.

Tables carry ``session`` (session directory name) and ``session_dir`` so one file
serves all sessions. The mirror is best-effort: a failing DB write logs a warning
but never breaks the JSONL write path. ``load_messages`` can fall back to the DB
when JSONL is missing. Existing sessions can be backfilled with
``agent3 sessions reindex``.
"""

from __future__ import annotations

import json
import logging
import sqlite3
import time
from collections.abc import Iterable
from pathlib import Path
from typing import Any

log = logging.getLogger(__name__)

DB_NAME = "conversations.db"
DB_FILE = DB_NAME  # backward-compatible alias
SCHEMA = """
CREATE TABLE IF NOT EXISTS sessions (
    sid TEXT PRIMARY KEY,
    dir TEXT NOT NULL,
    key TEXT NOT NULL DEFAULT '',
    updated_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS turns (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts REAL NOT NULL,
    turn INTEGER NOT NULL,
    session TEXT NOT NULL,
    session_dir TEXT NOT NULL,
    user TEXT NOT NULL,
    assistant TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS turns_session ON turns(session);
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
    session TEXT NOT NULL,
    session_dir TEXT NOT NULL,
    payload TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS batches_session ON message_batches(session);
CREATE TABLE IF NOT EXISTS archives (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts REAL NOT NULL,
    session TEXT NOT NULL,
    session_dir TEXT NOT NULL,
    payload TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS archives_session ON archives(session);
"""


def db_path(session_dir_or_runs: Path | str) -> Path:
    """Central DB path: ``<runs>/conversations.db`` for a session dir under ``<runs>/sessions/``."""
    p = Path(session_dir_or_runs)
    if p.name == "sessions":
        return p.parent / DB_NAME
    if p.parent.name == "sessions":
        return p.parent.parent / DB_NAME
    return p / DB_NAME


def _sid(session_dir: Path | str) -> str:
    return Path(session_dir).name


def _session_key(sd: Path) -> str:
    meta = sd / "session.json"
    if meta.is_file():
        try:
            key = str(json.loads(meta.read_text(encoding="utf-8")).get("session") or "")
            if key:
                return key
        except Exception:
            pass
    return sd.name


def connect(session_dir_or_runs: Path | str) -> sqlite3.Connection:
    """Open (creating schema if needed) the central conversations DB."""
    path = db_path(session_dir_or_runs)
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path), timeout=10.0)
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA synchronous=NORMAL")
    conn.executescript(SCHEMA)
    try:
        path.chmod(0o600)
    except OSError:
        pass
    return conn


def _touch_session(conn: sqlite3.Connection, session_dir: Path | str) -> None:
    sd = Path(session_dir)
    conn.execute(
        "INSERT INTO sessions(sid, dir, key, updated_at) VALUES(?,?,?,?) "
        "ON CONFLICT(sid) DO UPDATE SET dir=excluded.dir, key=excluded.key, updated_at=excluded.updated_at",
        (_sid(sd), str(sd), _session_key(sd), time.time()),
    )


def _safe(session_dir: Path | str, fn) -> None:
    try:
        conn = connect(session_dir)
        try:
            _touch_session(conn, session_dir)
            fn(conn)
            conn.commit()
        finally:
            conn.close()
    except Exception:
        log.warning("conversation sqlite mirror failed dir=%s", session_dir, exc_info=True)


def append_turn(session_dir: Path | str, turn: int, user: str, assistant: str, ts: float) -> None:
    sd = Path(session_dir)

    def _run(conn: sqlite3.Connection) -> None:
        conn.execute(
            "INSERT INTO turns(ts, turn, session, session_dir, user, assistant) VALUES(?,?,?,?,?,?)",
            (float(ts), int(turn), _sid(sd), str(sd), str(user or ""), str(assistant or "")),
        )

    _safe(sd, _run)


def append_message_batch(session_dir: Path | str, payload: dict[str, Any]) -> None:
    sd = Path(session_dir)
    ts = float(payload.get("ts") or time.time())

    def _run(conn: sqlite3.Connection) -> None:
        conn.execute(
            "INSERT INTO message_batches(ts, session, session_dir, payload) VALUES(?,?,?,?)",
            (ts, _sid(sd), str(sd), json.dumps(payload, ensure_ascii=False, default=str)),
        )

    _safe(sd, _run)


def replace_message_batches(session_dir: Path | str, payload: dict[str, Any]) -> None:
    sd = Path(session_dir)
    ts = float(payload.get("ts") or time.time())

    def _run(conn: sqlite3.Connection) -> None:
        conn.execute("DELETE FROM message_batches WHERE session=?", (_sid(sd),))
        conn.execute(
            "INSERT INTO message_batches(ts, session, session_dir, payload) VALUES(?,?,?,?)",
            (ts, _sid(sd), str(sd), json.dumps(payload, ensure_ascii=False, default=str)),
        )

    _safe(sd, _run)


def append_archive(session_dir: Path | str, payload: dict[str, Any]) -> None:
    sd = Path(session_dir)
    ts = float(payload.get("ts") or time.time())

    def _run(conn: sqlite3.Connection) -> None:
        conn.execute(
            "INSERT INTO archives(ts, session, session_dir, payload) VALUES(?,?,?,?)",
            (ts, _sid(sd), str(sd), json.dumps(payload, ensure_ascii=False, default=str)),
        )

    _safe(sd, _run)


def load_latest_messages_payload(session_dir: Path | str) -> dict[str, Any] | None:
    """Latest message batch for this session from the central DB (JSONL fallback)."""
    path = db_path(session_dir)
    if not path.is_file():
        return None
    try:
        conn = sqlite3.connect(str(path), timeout=2.0)
        try:
            row = conn.execute(
                "SELECT payload FROM message_batches WHERE session=? ORDER BY id DESC LIMIT 1",
                (_sid(session_dir),),
            ).fetchone()
        finally:
            conn.close()
    except Exception:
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
                "SELECT turn, user, assistant, ts FROM turns WHERE session=? ORDER BY id",
                (_sid(session_dir),),
            ).fetchall()
        finally:
            conn.close()
    except Exception:
        return []
    return [{"turn": r[0], "user": r[1], "assistant": r[2], "ts": r[3]} for r in rows]


def reindex_session(session_dir: Path | str, *, force: bool = False) -> dict[str, int]:
    """(Re)build this session's rows in the central DB from its JSONL files."""
    from . import store

    sd = Path(session_dir)
    sid = _sid(sd)
    path = db_path(sd)
    if path.is_file() and not force:
        try:
            conn = sqlite3.connect(str(path), timeout=5.0)
            try:
                found = conn.execute(
                    "SELECT 1 FROM turns WHERE session=? LIMIT 1", (sid,)
                ).fetchone()
                found_b = conn.execute(
                    "SELECT 1 FROM message_batches WHERE session=? LIMIT 1", (sid,)
                ).fetchone()
            finally:
                conn.close()
            if found or found_b:
                return {"turns": 0, "batches": 0, "archives": 0, "skipped": 1}
        except Exception:
            pass
    turns = store.read_jsonl(sd / store.TRANSCRIPT_FILE)
    batches = store.read_jsonl(sd / store.HISTORY_FILE)
    archives = store.read_jsonl(sd / store.ARCHIVE_FILE)
    if not (turns or batches or archives):
        return {"turns": 0, "batches": 0, "archives": 0, "skipped": 0}
    conn = connect(sd)
    try:
        _touch_session(conn, sd)
        conn.execute("DELETE FROM turns WHERE session=?", (sid,))
        conn.execute("DELETE FROM message_batches WHERE session=?", (sid,))
        conn.execute("DELETE FROM archives WHERE session=?", (sid,))
        for row in turns:
            try:
                conn.execute(
                    "INSERT INTO turns(ts, turn, session, session_dir, user, assistant) VALUES(?,?,?,?,?,?)",
                    (
                        float(row.get("ts") or 0),
                        int(row.get("turn") or 0),
                        sid,
                        str(sd),
                        str(row.get("user") or ""),
                        str(row.get("assistant") or ""),
                    ),
                )
            except (ValueError, TypeError):
                continue
        for row in batches:
            conn.execute(
                "INSERT INTO message_batches(ts, session, session_dir, payload) VALUES(?,?,?,?)",
                (
                    float(row.get("ts") or 0),
                    sid,
                    str(sd),
                    json.dumps(row, ensure_ascii=False, default=str),
                ),
            )
        for row in archives:
            conn.execute(
                "INSERT INTO archives(ts, session, session_dir, payload) VALUES(?,?,?,?)",
                (
                    float(row.get("ts") or 0),
                    sid,
                    str(sd),
                    json.dumps(row, ensure_ascii=False, default=str),
                ),
            )
        conn.commit()
    finally:
        conn.close()
    return {"turns": len(turns), "batches": len(batches), "archives": len(archives), "skipped": 0}


def iter_session_dirs(dirs: Iterable[Path | str]) -> list[Path]:
    out: list[Path] = []
    for raw_base in dirs:
        base = Path(raw_base)
        if not base.is_dir():
            continue
        out.extend(
            sd
            for sd in sorted(base.iterdir())
            if sd.is_dir() and (db_path(sd).is_file() or (sd / "transcript.jsonl").is_file())
        )
    return out


def search_turns(dirs: Iterable[Path | str], query: str, limit: int = 5) -> list[dict[str, Any]]:
    """Search mirrored turns across sessions; returns newest-first matches across sessions."""
    terms = [t for t in str(query or "").split() if t.strip()]
    if not terms:
        return []
    hits: list[dict[str, Any]] = []
    for sd in iter_session_dirs(dirs):
        key = _session_key(sd)
        sid = _sid(sd)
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
                                "JOIN turns t ON t.id = f.rowid "
                                "WHERE turns_fts MATCH ? AND t.session=? "
                                "ORDER BY t.id DESC LIMIT ?",
                                (match, sid, max(limit, 1)),
                            ).fetchall()
                        except sqlite3.OperationalError:
                            rows = []
                    if not rows:
                        cond = " AND ".join(
                            [
                                "(instr(lower(user), ?) > 0 OR instr(lower(assistant), ?) > 0)"
                                for _ in terms
                            ]
                        )
                        params: list[Any] = [sid]
                        for t in terms:
                            params.extend([t.lower(), t.lower()])
                        params.append(max(limit * 2, 10))
                        rows = conn.execute(
                            f"SELECT turn, user, assistant, ts FROM turns WHERE session=? AND {cond} "  # noqa: S608  (cond is fixed SQL, values are bound params)
                            "ORDER BY id DESC LIMIT ?",
                            params,
                        ).fetchall()
                finally:
                    conn.close()
            except Exception:
                log.warning("sqlite search failed session=%s", key, exc_info=True)
        if not rows:
            transcript = sd / "transcript.jsonl"
            if transcript.is_file():
                try:
                    for raw in transcript.read_text(
                        encoding="utf-8", errors="replace"
                    ).splitlines():
                        line = raw.strip()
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
                except Exception:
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
    dbs: set[Path] = set()
    for sd in sessions:
        db = db_path(sd)
        if db.is_file():
            try:
                conn = sqlite3.connect(str(db), timeout=2.0)
                try:
                    nt = conn.execute(
                        "SELECT COUNT(*) FROM turns WHERE session=?", (_sid(sd),)
                    ).fetchone()[0]
                    nb = conn.execute(
                        "SELECT COUNT(*) FROM message_batches WHERE session=?", (_sid(sd),)
                    ).fetchone()[0]
                finally:
                    conn.close()
                if nt or nb:
                    db_sessions += 1
                    total_turns += nt
                    total_batches += nb
                    dbs.add(db)
                    continue
            except Exception:
                pass
        from . import store

        total_turns += len(store.read_jsonl(sd / store.TRANSCRIPT_FILE))
    db_bytes = 0
    for db in dbs:
        try:
            db_bytes += db.stat().st_size
        except OSError:
            pass
    return {
        "sessions": len(sessions),
        "db_sessions": db_sessions,
        "turns": total_turns,
        "message_batches": total_batches,
        "db_bytes": db_bytes,
        "db_files": len(dbs),
    }
