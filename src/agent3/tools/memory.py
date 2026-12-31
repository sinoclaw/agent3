"""Hindsight memory layer for agent³ (retain / recall / reflect).

Hindsight runs as a local HTTP service (``agent3/scripts/hindsight_up.sh``,
default http://127.0.0.1:18899) backed by PostgreSQL + pgvector.  Memory is
partitioned by ``bank_id``.
"""

from __future__ import annotations

from typing import Any

from ..infra import config

DEFAULT_URL = "http://127.0.0.1:18899"
DEFAULT_BANK = "agent3"


def base_url() -> str:
    return config.env("AGENT3_HINDSIGHT_URL", DEFAULT_URL)


def default_bank() -> str:
    return config.env("AGENT3_MEMORY_BANK", DEFAULT_BANK)


class MemoryError(RuntimeError):
    pass


def _client(url: str | None = None):
    from hindsight_client import Hindsight

    return Hindsight(base_url=url or base_url(), timeout=180)


def _is_not_found(exc: BaseException) -> bool:
    return (
        type(exc).__name__ == "NotFoundException"
        or "(404)" in str(exc)
        or "not found" in str(exc).lower()
    )


def ensure_bank(bank_id: str | None = None, url: str | None = None) -> str:
    """Create the Hindsight memory bank if it does not exist yet (idempotent)."""
    bid = bank_id or default_bank()
    c = _client(url)
    try:
        c.create_bank(bank_id=bid, name=bid)
        return bid
    finally:
        _close(c)


def recall_text(
    query: str, bank_id: str | None = None, url: str | None = None, max_tokens: int = 1024
) -> str:
    """Recall memories for ``query``, formatted as one bullet per result."""
    c = _client(url)
    try:
        try:
            res = c.recall(bank_id=bank_id or default_bank(), query=query, max_tokens=max_tokens)
        except Exception as exc:  # noqa: BLE001
            if _is_not_found(exc):
                return "(no memories yet: memory bank not created)"
            raise
        lines = []
        for r in res.results or []:
            text = str(getattr(r, "text", r)).strip()
            if text:
                lines.append(f"- {text}")
        return "\n".join(lines) if lines else "(no memories found)"
    finally:
        _close(c)


def retain_text(
    content: str, bank_id: str | None = None, url: str | None = None, context: str | None = None
) -> str:
    """Save ``content`` into the Hindsight memory bank. Returns a short status line."""
    from ..core import guard

    content = guard.scrub(content)
    context = guard.scrub(context) if context else context
    c = _client(url)
    try:
        try:
            res = c.retain(bank_id=bank_id or default_bank(), content=content, context=context)
        except Exception as exc:  # noqa: BLE001
            if not _is_not_found(exc):
                raise
            c.create_bank(bank_id=bank_id or default_bank(), name=bank_id or default_bank())
            res = c.retain(bank_id=bank_id or default_bank(), content=content, context=context)
        usage = getattr(res, "usage", None)
        tok = f" tokens={getattr(usage, 'total_tokens', '?')}" if usage else ""
        return f"retained: ok={getattr(res, 'success', '?')} items={getattr(res, 'items_count', '?')}{tok}"
    finally:
        _close(c)


def reflect_text(
    query: str, bank_id: str | None = None, url: str | None = None, max_tokens: int = 1024
) -> str:
    """Ask Hindsight to synthesise an answer from memory (reflect)."""
    c = _client(url)
    try:
        try:
            res = c.reflect(bank_id=bank_id or default_bank(), query=query, max_tokens=max_tokens)
        except Exception as exc:  # noqa: BLE001
            if _is_not_found(exc):
                return "(no memories yet: memory bank not created)"
            raise
        text = getattr(res, "answer", None) or getattr(res, "text", None) or str(res)
        return str(text)
    finally:
        _close(c)


def list_memories_text(
    query: str = "",
    limit: int = 10,
    bank_id: str | None = None,
    url: str | None = None,
) -> str:
    """List stored memories (optionally filtered by ``query``) as bullet lines."""
    limit = max(1, min(int(limit or 10), 50))
    c = _client()
    try:
        try:
            res = c.list_memories(
                bank_id=bank_id or default_bank(),
                search_query=query or None,
                limit=limit,
            )
        except Exception as exc:  # noqa: BLE001
            if _is_not_found(exc):
                return "(no memories yet: memory bank not created)"
            raise
        items = list(getattr(res, "items", None) or getattr(res, "memories", None) or [])
        lines: list[str] = []
        for item in items:
            text = str(getattr(item, "text", item) or "").strip()
            if not text:
                continue
            ftype = str(getattr(item, "fact_type", "") or "memory")
            mid = str(getattr(item, "id", "") or "")[:8]
            suffix = f" (id={mid})" if mid else ""
            lines.append(f"- [{ftype}] {text}{suffix}")
        return "\n".join(lines) if lines else "(no memories found)"
    finally:
        _close(c)


def seed_path(path: Any, bank_id: str | None = None, url: str | None = None) -> list[str]:
    """Retain every text file under ``path`` (or the file itself) into the bank.

    One ``retain`` per file, so each file becomes its own memory item; returns the
    per-file status lines (``"<rel>: retained: ok=True items=1"``).
    """
    import pathlib

    p = pathlib.Path(path)
    files = [p] if p.is_file() else sorted(x for x in p.rglob("*") if x.is_file())
    files = [f for f in files if f.suffix.lower() in {".md", ".txt", ".json", ".csv", ""}]
    out: list[str] = []
    for f in files:
        text = f.read_text(encoding="utf-8", errors="replace").strip()
        if not text:
            continue
        status = retain_text(text, bank_id=bank_id, url=url, context=f"seed:{f.name}")
        out.append(f"{f.name}: {status}")
    return out


def _close(c: Any) -> None:
    try:
        c.close()
    except Exception:  # noqa: BLE001
        pass


def make_memory_tools(bank_id: str | None = None, url: str | None = None) -> list[Any]:
    """LangChain tool wrappers (recall/save) for ``create_deep_agent(tools=...)``."""
    from langchain_core.tools import tool

    @tool
    def memory_recall(query: str) -> str:
        """Search long-term memory for facts about the user, past work and preferences."""
        return recall_text(query, bank_id=bank_id, url=url)

    @tool
    def memory_save(content: str) -> str:
        """Save a durable fact or lesson to long-term memory."""
        return retain_text(content, bank_id=bank_id, url=url)

    @tool
    def memory_reflect(query: str) -> str:
        """Synthesise an answer from long-term memory (when recall bullets are not enough)."""
        return reflect_text(query, bank_id=bank_id, url=url)

    @tool
    def memory_list(query: str = "", limit: int = 10) -> str:
        """List recent long-term memories (optionally filtered by query) for review."""
        return list_memories_text(query=query, limit=limit, bank_id=bank_id, url=url)

    return [memory_recall, memory_save, memory_reflect, memory_list]
