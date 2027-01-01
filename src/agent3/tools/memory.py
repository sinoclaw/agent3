"""Hindsight memory layer for agent³ (retain / recall / reflect).

Hindsight runs embedded locally (``infra/hindsight_embed.py``; official
``hindsight-api`` server + embedded PostgreSQL pg0, started on demand, no
separate systemd service, default http://127.0.0.1:18899).  Set
``AGENT3_HINDSIGHT_URL`` to use an external Hindsight service instead.  Memory
is partitioned by ``bank_id``.
"""

from __future__ import annotations

import logging
from typing import Any

from ..infra import config

log = logging.getLogger(__name__)

DEFAULT_URL = "http://127.0.0.1:18899"
DEFAULT_BANK = "agent3"


def base_url() -> str:
    explicit = config.env("AGENT3_HINDSIGHT_URL", "").strip()
    if explicit:
        return explicit
    from ..infra import hindsight_embed

    if hindsight_embed.enabled():
        try:
            return hindsight_embed.ensure_running()
        except Exception:
            log.warning(
                "embedded Hindsight unavailable; falling back to %s", DEFAULT_URL, exc_info=True
            )
    return DEFAULT_URL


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
    query: str,
    bank_id: str | None = None,
    url: str | None = None,
    max_tokens: int = 1024,
    *,
    budget: str | None = None,
    types: list[str] | None = None,
    tags: list[str] | None = None,
    include_entities: bool = False,
) -> str:
    """Recall memories for ``query``, formatted as one bullet per result."""
    c = _client(url)
    try:
        kwargs: dict[str, Any] = {
            "bank_id": bank_id or default_bank(),
            "query": query,
            "max_tokens": max_tokens,
        }
        if budget:
            kwargs["budget"] = budget
        if types:
            kwargs["types"] = types
        if tags:
            kwargs["tags"] = tags
        if include_entities:
            kwargs["include_entities"] = True
        try:
            res = c.recall(**kwargs)
        except Exception as exc:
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
    content: str,
    bank_id: str | None = None,
    url: str | None = None,
    context: str | None = None,
    *,
    tags: list[str] | None = None,
    metadata: dict[str, str] | None = None,
    document_id: str | None = None,
) -> str:
    """Save ``content`` into the Hindsight memory bank. Returns a short status line."""
    from ..core import guard

    content = guard.scrub(content)
    context = guard.scrub(context) if context else context
    c = _client(url)
    try:
        kwargs: dict[str, Any] = {
            "bank_id": bank_id or default_bank(),
            "content": content,
            "context": context,
        }
        if tags:
            kwargs["tags"] = tags
        if metadata:
            kwargs["metadata"] = metadata
        if document_id:
            kwargs["document_id"] = document_id
        try:
            res = c.retain(**kwargs)
        except Exception as exc:
            if not _is_not_found(exc):
                raise
            c.create_bank(bank_id=bank_id or default_bank(), name=bank_id or default_bank())
            res = c.retain(**kwargs)
        usage = getattr(res, "usage", None)
        tok = f" tokens={getattr(usage, 'total_tokens', '?')}" if usage else ""
        return f"retained: ok={getattr(res, 'success', '?')} items={getattr(res, 'items_count', '?')}{tok}"
    finally:
        _close(c)


def reflect_text(
    query: str,
    bank_id: str | None = None,
    url: str | None = None,
    max_tokens: int = 1024,
    *,
    budget: str | None = None,
    tags: list[str] | None = None,
    context: str | None = None,
    response_schema: dict[str, Any] | None = None,
) -> str:
    """Ask Hindsight to synthesise an answer from memory (reflect)."""
    c = _client(url)
    try:
        kwargs: dict[str, Any] = {
            "bank_id": bank_id or default_bank(),
            "query": query,
            "max_tokens": max_tokens,
        }
        if budget:
            kwargs["budget"] = budget
        if tags:
            kwargs["tags"] = tags
        if context:
            kwargs["context"] = context
        if response_schema:
            kwargs["response_schema"] = response_schema
        try:
            res = c.reflect(**kwargs)
        except Exception as exc:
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
    *,
    type: str | None = None,
    tags: list[str] | None = None,
    state: str | None = None,
    document_id: str | None = None,
) -> str:
    """List stored memories (optionally filtered by ``query``) as bullet lines."""
    limit = max(1, min(int(limit or 10), 50))
    c = _client(url)
    try:
        kwargs: dict[str, Any] = {
            "bank_id": bank_id or default_bank(),
            "search_query": query or None,
            "limit": limit,
        }
        if type:
            kwargs["type"] = type
        if tags:
            kwargs["tags"] = tags
        if state:
            kwargs["state"] = state
        if document_id:
            kwargs["document_id"] = document_id
        try:
            res = c.list_memories(**kwargs)
        except Exception as exc:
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


def search_pages_text(
    query: str, bank_id: str | None = None, url: str | None = None, limit: int = 5
) -> str:
    """Search Hindsight pages (hybrid search) and list name/id/snippet."""
    c = _client(url)
    try:
        res = c.search_pages(bank_id=bank_id or default_bank(), q=query, limit=limit)
        rows = list(getattr(res, "results", None) or [])
        lines = []
        for p in rows:
            name = str(getattr(p, "name", "") or "")
            pid = str(getattr(p, "id", "") or "")
            snippet = " ".join(str(getattr(p, "snippet", "") or "").split())[:280]
            lines.append(f"- {name} (id={pid}): {snippet}")
        return "\n".join(lines) if lines else "(no pages found)"
    finally:
        _close(c)


def _page_node_lines(nodes: Any, depth: int = 0) -> list[str]:
    lines: list[str] = []
    for node in nodes or []:
        indent = "  " * depth
        kind = str(getattr(node, "kind", "page") or "page")
        name = str(getattr(node, "name", "") or "")
        nid = str(getattr(node, "id", "") or "")
        desc = " ".join(str(getattr(node, "description", "") or "").split())[:160]
        detail = f" — {desc}" if desc else ""
        lines.append(f"{indent}- [{kind}] {name} (id={nid}){detail}")
        lines.extend(_page_node_lines(getattr(node, "children", None) or [], depth + 1))
    return lines


def list_pages_text(bank_id: str | None = None, url: str | None = None) -> str:
    """List every Hindsight page/folder in the bank as an indented tree."""
    c = _client(url)
    try:
        res = c.get_page_tree(bank_id=bank_id or default_bank())
        lines = _page_node_lines(getattr(res, "roots", None) or [])
        return "\n".join(lines) if lines else "(no pages found)"
    finally:
        _close(c)


def read_page_text(page_id: str, bank_id: str | None = None, url: str | None = None) -> str:
    """Read one Hindsight page as its full markdown document."""
    if not str(page_id or "").strip():
        return "read_page: empty page_id"
    c = _client(url)
    try:
        page = c.get_page(bank_id=bank_id or default_bank(), page_id=page_id)
        md = getattr(page, "markdown", None)
        if md:
            return str(md)
        return str(getattr(page, "body", None) or page)
    finally:
        _close(c)


def create_page_text(
    name: str,
    source_query: str,
    bank_id: str | None = None,
    url: str | None = None,
    parent_id: str | None = None,
) -> str:
    """Create a Hindsight page from a name and a source question (opt-in)."""
    c = _client(url)
    try:
        resp = c.create_page(
            bank_id=bank_id or default_bank(),
            name=name,
            source_query=source_query,
            parent_id=parent_id or None,
        )
        # CreatePageResponse carries page_id (not id); fall back to id for fakes.
        pid = str(getattr(resp, "page_id", "") or getattr(resp, "id", "") or "")
        shown = str(getattr(resp, "name", "") or name)
        return (
            f"created page: {shown} (id={pid}) — content is generated in the "
            "background; read it later with memory_read_page"
        )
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
    except Exception:
        pass


def make_memory_tools(bank_id: str | None = None, url: str | None = None) -> list[Any]:
    """LangChain tool wrappers (recall/save) for ``create_deep_agent(tools=...)``."""
    from langchain_core.tools import tool

    @tool
    def memory_recall(
        query: str,
        budget: str = "",
        types: str = "",
        tags: str = "",
        include_entities: bool = False,
    ) -> str:
        """Search long-term memory for facts about the user, past work and preferences.

        Optional Hindsight filters: budget (low/mid/high), types (comma-separated:
        world/experience/observation), tags (comma-separated), include_entities.
        """
        extra: dict[str, Any] = {}
        if budget:
            extra["budget"] = budget
        if types:
            extra["types"] = [t.strip() for t in types.split(",") if t.strip()]
        if tags:
            extra["tags"] = [t.strip() for t in tags.split(",") if t.strip()]
        if include_entities:
            extra["include_entities"] = True
        if extra:
            return recall_text(query, bank_id=bank_id, url=url, **extra)
        return recall_text(query, bank_id=bank_id, url=url)

    @tool
    def memory_save(
        content: str,
        context: str = "",
        tags: str = "",
        document_id: str = "",
    ) -> str:
        """Save a durable fact or lesson to long-term memory. Optional tags/document_id group it."""
        extra: dict[str, Any] = {}
        if context:
            extra["context"] = context
        if tags:
            extra["tags"] = [t.strip() for t in tags.split(",") if t.strip()]
        if document_id:
            extra["document_id"] = document_id
        if extra:
            return retain_text(content, bank_id=bank_id, url=url, **extra)
        return retain_text(content, bank_id=bank_id, url=url)

    @tool
    def memory_reflect(query: str, budget: str = "", tags: str = "") -> str:
        """Synthesise an answer from long-term memory (when recall bullets are not enough)."""
        extra: dict[str, Any] = {}
        if budget:
            extra["budget"] = budget
        if tags:
            extra["tags"] = [t.strip() for t in tags.split(",") if t.strip()]
        if extra:
            return reflect_text(query, bank_id=bank_id, url=url, **extra)
        return reflect_text(query, bank_id=bank_id, url=url)

    @tool
    def memory_list(
        query: str = "",
        limit: int = 10,
        type: str = "",
        state: str = "",
        tags: str = "",
    ) -> str:
        """List recent long-term memories (optionally filtered) for review."""
        extra: dict[str, Any] = {}
        if type:
            extra["type"] = type
        if state:
            extra["state"] = state
        if tags:
            extra["tags"] = [t.strip() for t in tags.split(",") if t.strip()]
        if extra:
            return list_memories_text(query=query, limit=limit, bank_id=bank_id, url=url, **extra)
        return list_memories_text(query=query, limit=limit, bank_id=bank_id, url=url)

    @tool
    def memory_search_pages(query: str, limit: int = 5) -> str:
        """Search Hindsight pages (durable knowledge pages) and return name/id/snippet."""
        return search_pages_text(query, bank_id=bank_id, url=url, limit=int(limit))

    @tool
    def memory_list_pages() -> str:
        """List all Hindsight pages and folders in the bank."""
        return list_pages_text(bank_id=bank_id, url=url)

    @tool
    def memory_read_page(page_id: str) -> str:
        """Read one Hindsight page in full markdown by its page id."""
        return read_page_text(page_id, bank_id=bank_id, url=url)

    tools: list[Any] = [
        memory_recall,
        memory_save,
        memory_reflect,
        memory_list,
        memory_search_pages,
        memory_list_pages,
        memory_read_page,
    ]
    if str(config.env("AGENT3_HINDSIGHT_PAGE_CREATE", "0")).lower() in {"1", "true", "on", "yes"}:

        @tool
        def memory_create_page(name: str, source_query: str, parent_id: str = "") -> str:
            """Create a Hindsight page from a name and a source question (only when the user asks)."""
            return create_page_text(
                name=name,
                source_query=source_query,
                bank_id=bank_id,
                url=url,
                parent_id=parent_id or None,
            )

        tools.append(memory_create_page)
    return tools
