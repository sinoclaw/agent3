"""Search past agent³ conversations (IM gateway + A2A transcripts).

Every session writes ``sessions/<sid>/transcript.jsonl`` (one JSON object per
turn: ``{turn, user, assistant}``) and ``session.json`` (``{session, turns,
usage, ...}``).  These tools grep those transcripts so the agent can recall
what was said in other chats (Hermes calls this ``session_search``).
"""

from __future__ import annotations

import json
from collections.abc import Iterable
from pathlib import Path
from typing import Any


def _iter_sessions(dirs: Iterable[Path]):
    for raw_base in dirs:
        base = Path(raw_base)
        if not base.is_dir():
            continue
        for sd in sorted(base.iterdir()):
            if not sd.is_dir():
                continue
            transcript = sd / "transcript.jsonl"
            if not transcript.is_file():
                continue
            key = ""
            meta = sd / "session.json"
            if meta.is_file():
                try:
                    key = str(json.loads(meta.read_text(encoding="utf-8")).get("session") or "")
                except Exception:
                    key = ""
            yield sd, key or sd.name, transcript


def _read_turns(transcript: Path) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    try:
        for raw in transcript.read_text(encoding="utf-8", errors="replace").splitlines():
            line = raw.strip()
            if not line:
                continue
            try:
                rows.append(json.loads(line))
            except ValueError:
                continue
    except OSError:
        return []
    return rows


def _snippet(text: str, limit: int = 300) -> str:
    t = " ".join(str(text or "").split())
    return t if len(t) <= limit else t[:limit] + "…"


def _format_hindsight_hits(rows: list[dict[str, Any]]) -> str:
    return "\n---\n".join(
        f"session={r.get('session_id', '')} turn={r.get('seq', '?')}\n"
        f"  {r.get('role', '?')}: {_snippet(r.get('snippet', ''))}"
        for r in rows
    )


def _format_hindsight_turns(session_id: str, turns: list[dict[str, Any]]) -> str:
    if not turns:
        return ""
    out = [f"session={session_id} ({len(turns)} turns, showing last {len(turns)})"]
    out.extend(
        f"turn {row.get('seq', '?')} ({row.get('role', '?')})\n  {_snippet(row.get('content', ''), 800)}"
        for row in turns
    )
    return "\n".join(out)


def search_sessions(
    query: str, dirs: Iterable[Path], limit: int = 5, bank_id: str | None = None
) -> str:
    """Case-insensitive search over all turns; every whitespace-separated term must appear."""
    terms = [t.lower() for t in str(query or "").split() if t.strip()]
    if not terms:
        return "session_search: empty query"
    if bank_id:
        try:
            from ..infra import hindsight_sessions

            rows = hindsight_sessions.search(query, limit=limit, bank_id=bank_id)
            if rows:
                return _format_hindsight_hits(rows)
        except Exception:
            pass
    from ..infra import convdb

    try:
        rows = convdb.search_turns(dirs, query, limit=limit)
        if rows:
            return "\n---\n".join(
                f"session={r['session']} turn={r['turn']}\n"
                f"  user: {_snippet(r['user'])}\n"
                f"  assistant: {_snippet(r['assistant'])}"
                for r in rows
            )
        # fall through to transcript scan when the legacy mirror has no hits
    except Exception:
        pass
    hits: list[str] = []
    for _sd, key, transcript in _iter_sessions(dirs):
        for row in reversed(_read_turns(transcript)):
            blob = f"{row.get('user', '')}\n{row.get('assistant', '')}".lower()
            if all(t in blob for t in terms):
                hits.append(
                    f"session={key} turn={row.get('turn', '?')}\n"
                    f"  user: {_snippet(row.get('user', ''))}\n"
                    f"  assistant: {_snippet(row.get('assistant', ''))}"
                )
                if len(hits) >= limit:
                    return "\n---\n".join(hits)
    return "\n---\n".join(hits) if hits else f"(no past conversation matches {query!r})"


def read_session(
    session: str, dirs: Iterable[Path], limit: int = 10, bank_id: str | None = None
) -> str:
    """Return the last ``limit`` turns of a session (match by full/partial session key or sid)."""
    needle = str(session or "").strip()
    if not needle:
        return "read_session: empty session"
    if bank_id:
        try:
            from ..infra import hindsight_sessions

            candidates = [needle]
            for sd, key, _transcript in _iter_sessions(dirs):
                if (
                    (needle == key or needle in key or needle == sd.name)
                    and key not in candidates
                ):
                    candidates.append(key)
            for cand in candidates:
                turns = hindsight_sessions.read_turns(cand, limit=limit, bank_id=bank_id)
                if turns:
                    return _format_hindsight_turns(cand, turns)
        except Exception:
            pass
    for sd, key, transcript in _iter_sessions(dirs):
        if needle != key and needle not in key and needle != sd.name:
            continue
        rows = _read_turns(transcript)
        if not rows:
            from ..infra import convdb

            rows = convdb.read_turns_from_db(sd)
        tail = rows[-limit:]
        out = [f"session={key} (sid={sd.name}, {len(rows)} turns, showing last {len(tail)})"]
        out.extend(
            f"turn {row.get('turn', '?')}\n  user: {_snippet(row.get('user', ''), 500)}\n"
            f"  assistant: {_snippet(row.get('assistant', ''), 800)}"
            for row in tail
        )
        return "\n".join(out)
    return f"(no session matching {session!r})"


def make_session_tools(
    dirs: Iterable[Path], default_session: str = "", bank_id: str | None = None
) -> list[Any]:
    """LangChain tools ``session_search`` and ``session_read`` over the given session dirs."""
    from langchain_core.tools import tool

    search_dirs = [Path(d) for d in dirs]

    @tool
    def session_search(query: str, limit: int = 5) -> str:
        """Search past conversations (other chats/A2A) for keywords. All space-separated terms must match."""
        return search_sessions(query, search_dirs, limit=int(limit), bank_id=bank_id)

    @tool
    def session_read(session: str = "", limit: int = 10) -> str:
        """Read the last turns of a past session; empty session = the current conversation."""
        return read_session(session or default_session, search_dirs, limit=int(limit), bank_id=bank_id)

    return [session_search, session_read]
