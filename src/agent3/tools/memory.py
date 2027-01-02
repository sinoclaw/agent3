"""Hindsight memory layer for agent³ (retain / recall / reflect).

Hindsight runs embedded locally (``infra/hindsight_embed.py``; official
``hindsight-api`` server + embedded PostgreSQL pg0, started on demand, no
separate systemd service, default http://127.0.0.1:18899).  Set
``AGENT3_HINDSIGHT_URL`` to use an external Hindsight service instead.  Memory
is partitioned by ``bank_id``.
"""

from __future__ import annotations

import json
import logging
from pathlib import Path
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


def recall_text(  # noqa: PLR0913
    query: str,
    bank_id: str | None = None,
    url: str | None = None,
    max_tokens: int = 1024,
    *,
    budget: str | None = None,
    types: list[str] | None = None,
    tags: list[str] | None = None,
    include_entities: bool = False,
    tags_match: str | None = None,
    tag_groups: list[dict[str, Any]] | None = None,
    temporal_window: dict[str, Any] | None = None,
    rerank: dict[str, bool | None] | None = None,
    min_scores: dict[str, float] | None = None,
    trace: bool = False,
    include_chunks: bool = False,
    max_chunk_tokens: int | None = None,
    include_source_facts: bool = False,
    max_source_facts_tokens: int | None = None,
    prefer_observations: bool | None = None,
    max_entity_tokens: int | None = None,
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
        if tags_match:
            kwargs["tags_match"] = tags_match
        if tag_groups:
            kwargs["tag_groups"] = tag_groups
        if temporal_window:
            kwargs["temporal_window"] = temporal_window
        if rerank:
            kwargs["rerank"] = rerank
        if min_scores:
            kwargs["min_scores"] = min_scores
        if trace:
            kwargs["trace"] = True
        if include_chunks:
            kwargs["include_chunks"] = True
        if max_chunk_tokens:
            kwargs["max_chunk_tokens"] = max_chunk_tokens
        if include_source_facts:
            kwargs["include_source_facts"] = True
        if max_source_facts_tokens:
            kwargs["max_source_facts_tokens"] = max_source_facts_tokens
        if prefer_observations is not None:
            kwargs["prefer_observations"] = prefer_observations
        if max_entity_tokens:
            kwargs["max_entity_tokens"] = max_entity_tokens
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


def retain_text(  # noqa: PLR0913
    content: str,
    bank_id: str | None = None,
    url: str | None = None,
    context: str | None = None,
    *,
    tags: list[str] | None = None,
    metadata: dict[str, str] | None = None,
    document_id: str | None = None,
    timestamp: str | None = None,
    entities: list[dict[str, str]] | None = None,
    resolve_entities: bool | None = None,
    update_mode: str | None = None,
    retain_async: bool = False,
    strategy: str | None = None,
    observation_scopes: Any | None = None,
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
        if timestamp:
            kwargs["timestamp"] = timestamp
        if entities:
            kwargs["entities"] = entities
        if resolve_entities is not None:
            kwargs["resolve_entities"] = resolve_entities
        if update_mode:
            kwargs["update_mode"] = update_mode
        if retain_async:
            kwargs["retain_async"] = True
        if strategy:
            kwargs["strategy"] = strategy
        if observation_scopes:
            kwargs["observation_scopes"] = observation_scopes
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


def reflect_text(  # noqa: PLR0913
    query: str,
    bank_id: str | None = None,
    url: str | None = None,
    max_tokens: int = 1024,
    *,
    budget: str | None = None,
    tags: list[str] | None = None,
    context: str | None = None,
    response_schema: dict[str, Any] | None = None,
    tags_match: str | None = None,
    include_facts: bool = False,
    exclude_mental_models: bool = False,
    fact_types: list[str] | None = None,
    apply_all_directives: bool = False,
    abstain: bool = False,
    include_tool_calls: bool = False,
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
        if tags_match:
            kwargs["tags_match"] = tags_match
        if include_facts:
            kwargs["include_facts"] = True
        if exclude_mental_models:
            kwargs["exclude_mental_models"] = True
        if fact_types:
            kwargs["fact_types"] = fact_types
        if apply_all_directives:
            kwargs["apply_all_directives"] = True
        if abstain:
            kwargs["abstain"] = True
        if include_tool_calls:
            kwargs["include_tool_calls"] = True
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


def list_memories_text(  # noqa: PLR0913
    query: str = "",
    limit: int = 10,
    bank_id: str | None = None,
    url: str | None = None,
    *,
    type: str | None = None,
    tags: list[str] | None = None,
    state: str | None = None,
    document_id: str | None = None,
    tags_match: str | None = None,
    entity_id: str | None = None,
    time_field: str | None = None,
    start_date: str | None = None,
    end_date: str | None = None,
    offset: int = 0,
    consolidation_state: str | None = None,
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
        if tags_match:
            kwargs["tags_match"] = tags_match
        if entity_id:
            kwargs["entity_id"] = entity_id
        if time_field:
            kwargs["time_field"] = time_field
        if start_date:
            kwargs["start_date"] = start_date
        if end_date:
            kwargs["end_date"] = end_date
        if offset:
            kwargs["offset"] = offset
        if consolidation_state:
            kwargs["consolidation_state"] = consolidation_state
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


def update_page_text(
    page_id: str,
    *,
    name: str = "",
    source_query: str = "",
    parent_id: str = "",
    tags: list[str] | None = None,
    max_tokens: int | None = None,
    bank_id: str | None = None,
    url: str | None = None,
) -> str:
    """Rename/move a page node and/or change its options."""
    if not str(page_id or "").strip():
        return "update_page: empty page_id"
    c = _client(url)
    try:
        kwargs: dict[str, Any] = {
            "bank_id": bank_id or default_bank(),
            "node_id": page_id,
        }
        if name:
            kwargs["name"] = name
        if source_query:
            kwargs["source_query"] = source_query
        if parent_id:
            kwargs["parent_id"] = parent_id
        if tags:
            kwargs["tags"] = tags
        if max_tokens:
            kwargs["max_tokens"] = int(max_tokens)
        c.update_page_node(**kwargs)
        return f"updated page: {page_id}"
    finally:
        _close(c)


def delete_page_text(page_id: str, bank_id: str | None = None, url: str | None = None) -> str:
    """Delete a page/folder and its whole subtree."""
    if not str(page_id or "").strip():
        return "delete_page: empty page_id"
    c = _client(url)
    try:
        c.delete_page_node(bank_id=bank_id or default_bank(), node_id=page_id)
        return f"deleted page: {page_id}"
    finally:
        _close(c)


def create_page_folder_text(
    name: str,
    parent_id: str | None = None,
    bank_id: str | None = None,
    url: str | None = None,
) -> str:
    """Create a folder in the Hindsight page tree."""
    if not str(name or "").strip():
        return "create_page_folder: empty name"
    c = _client(url)
    try:
        resp = c.create_page_folder(
            bank_id=bank_id or default_bank(), name=name, parent_id=parent_id or None
        )
        fid = str(
            getattr(resp, "folder_id", "")
            or getattr(resp, "page_id", "")
            or getattr(resp, "id", "")
            or ""
        )
        return f"created page folder: {name}" + (f" (id={fid})" if fid else "")
    finally:
        _close(c)


def export_pages_bytes(bank_id: str | None = None, url: str | None = None) -> bytes:
    """Export the bank's pages as a portable markdown bundle."""
    c = _client(url)
    try:
        res = c.export_pages(bank_id=bank_id or default_bank())
        if isinstance(res, (bytes, bytearray)):
            return bytes(res)
        if isinstance(res, str):
            return res.encode("utf-8")
        if isinstance(res, dict):
            return json.dumps(res, ensure_ascii=False).encode("utf-8")
        return str(res).encode("utf-8")
    finally:
        _close(c)


def _workspace_root(workspace: Any) -> Path:
    return Path(workspace).expanduser().resolve() if workspace else Path.cwd().resolve()


def _safe_workspace_path(workspace: Any, raw: str, *, must_exist: bool = False) -> Path:
    root = _workspace_root(workspace)
    p = Path(str(raw)).expanduser()
    if not p.is_absolute():
        p = root / p
    p = p.resolve()
    if p != root and root not in p.parents:
        raise ValueError(f"path outside workspace: {raw}")
    if must_exist and not p.exists():
        raise FileNotFoundError(str(p))
    return p


def _ingest_paths(workspace: Any, raw_paths: str | list[str]) -> list[Path]:
    items = [raw_paths] if isinstance(raw_paths, str) else list(raw_paths)
    out: list[Path] = []
    for raw in items:
        for piece in str(raw).split(","):
            part = piece.strip()
            if not part:
                continue
            p = _safe_workspace_path(workspace, part, must_exist=True)
            if p.is_dir():
                out.extend(sorted(x for x in p.rglob("*") if x.is_file()))
            else:
                out.append(p)
    seen: set[Path] = set()
    unique = []
    for x in out:
        if x not in seen:
            seen.add(x)
            unique.append(x)
    return unique


def default_knowledge_bank_id(bank_id: str | None = None) -> str:
    """Default Hindsight knowledge-bank id: env override or ``<memory-bank>-kb``."""
    explicit = config.env("AGENT3_HINDSIGHT_KNOWLEDGE_BANK", "").strip()
    return explicit or f"{bank_id or default_bank()}-kb"


def search_knowledge_text(
    query: str,
    *,
    bank_id: str | None = None,
    url: str | None = None,
    max_tokens: int = 4096,
    tags: list[str] | None = None,
    budget: str = "mid",
) -> str:
    """Search a Hindsight knowledge bank and return cited passages (document + text)."""
    kb = default_knowledge_bank_id(bank_id)
    c = _client(url)
    try:
        try:
            res = c.search_knowledge_bank(
                bank_id=kb,
                query=query,
                budget=budget,
                max_tokens=int(max_tokens),
                tags=tags or None,
            )
        except Exception as exc:
            if _is_not_found(exc):
                return (
                    f"knowledge bank {kb} not found; ingest a file with "
                    "memory_ingest_knowledge_file first"
                )
            raise
    finally:
        _close(c)
    results = list(getattr(res, "results", None) or [])
    if not results:
        return f"no knowledge hits (knowledge_bank={kb})"
    lines = [f"knowledge_bank={kb} results={len(results)}"]
    for i, item in enumerate(results, start=1):
        filename = str(getattr(item, "filename", "") or "")
        doc_id = str(getattr(item, "document_id", "") or "")
        tags_v = getattr(item, "tags", None) or []
        head = f"[{i}] {filename}"
        if doc_id:
            head += f" (document_id={doc_id})"
        if tags_v:
            head += " tags=" + ",".join(str(x) for x in tags_v)
        text = str(getattr(item, "text", "") or "").strip()
        lines.append(head)
        lines.append(text)
    return "\n".join(lines)


def list_knowledge_documents_text(
    *,
    bank_id: str | None = None,
    url: str | None = None,
    query: str = "",
    limit: int = 50,
) -> str:
    """List documents in the Hindsight knowledge bank (id, filename, status, passages)."""
    kb = default_knowledge_bank_id(bank_id)
    c = _client(url)
    try:
        try:
            res = c.list_knowledge_documents(bank_id=kb, q=query or None, limit=int(limit))
        except Exception as exc:
            if _is_not_found(exc):
                return f"knowledge bank {kb} not found"
            raise
    finally:
        _close(c)
    docs = list(getattr(res, "documents", None) or [])
    total = getattr(res, "total", len(docs))
    if not docs:
        return f"knowledge_bank={kb} total={total} (no documents)"
    lines = [f"knowledge_bank={kb} total={total} shown={len(docs)}"]
    for d in docs:
        filename = str(getattr(d, "filename", "") or "")
        doc_id = str(getattr(d, "document_id", "") or "")
        status = str(getattr(d, "status", "") or "")
        passages = getattr(d, "passage_count", None)
        lines.append(
            f"- {filename} (document_id={doc_id} status={status}"
            + (f" passages={passages}" if passages is not None else "")
            + ")"
        )
    return "\n".join(lines)


def ingest_files_text(
    paths: str | list[str],
    *,
    bank_id: str | None = None,
    url: str | None = None,
    context: str | None = None,
    workspace: Any = None,
    knowledge: bool = False,
    knowledge_bank_id: str | None = None,
) -> str:
    """Upload workspace files into Hindsight (documents or a knowledge bank)."""
    files = _ingest_paths(workspace, paths)
    if not files:
        return "ingest: no files matched"
    c = _client(url)
    try:
        if knowledge:
            kb = knowledge_bank_id or default_knowledge_bank_id(bank_id)
            try:
                res = c.ingest_knowledge_files(bank_id=kb, files=[str(f) for f in files])
            except Exception as exc:
                if not _is_not_found(exc):
                    raise
                try:
                    c.create_knowledge_bank(bank_id=kb)
                except Exception as create_exc:
                    # 409: knowledge bank already exists (e.g. concurrent creation)
                    if "409" not in str(create_exc) and "Conflict" not in str(create_exc):
                        raise
                res = c.ingest_knowledge_files(bank_id=kb, files=[str(f) for f in files])
            docs = list(getattr(res, "document_ids", None) or [])
            ops = list(getattr(res, "operation_ids", None) or [])
            return (
                f"ingested knowledge files: files={len(files)} knowledge_bank={kb} "
                f"documents={len(docs)} operations={len(ops)}"
            )
        bid = bank_id or default_bank()
        try:
            res = c.retain_files(
                bank_id=bid, files=[str(f) for f in files], context=context or None
            )
        except Exception as exc:
            if not _is_not_found(exc):
                raise
            c.create_bank(bank_id=bid, name=bid)
            res = c.retain_files(
                bank_id=bid, files=[str(f) for f in files], context=context or None
            )
        ops = list(getattr(res, "operation_ids", None) or [])
        return f"retained files: files={len(files)} operations={len(ops)}"
    finally:
        _close(c)


def export_pages_to_file(
    path: str,
    *,
    bank_id: str | None = None,
    url: str | None = None,
    workspace: Any = None,
) -> str:
    target = _safe_workspace_path(workspace, path)
    target.parent.mkdir(parents=True, exist_ok=True)
    data = export_pages_bytes(bank_id=bank_id, url=url)
    target.write_bytes(data)
    return f"exported pages: {len(data)} bytes -> {target.name}"


def export_bank_to_file(
    path: str,
    *,
    bank_id: str | None = None,
    url: str | None = None,
    workspace: Any = None,
    include_history: bool = False,
) -> str:
    """Export the whole memory bank as a transfer ZIP into the workspace."""
    target = _safe_workspace_path(workspace, path)
    target.parent.mkdir(parents=True, exist_ok=True)
    c = _client(url)
    try:
        data = c.export_bank(
            bank_id=bank_id or default_bank(), include_history=bool(include_history)
        )
        raw = data if isinstance(data, (bytes, bytearray)) else str(data).encode("utf-8")
        target.write_bytes(bytes(raw))
        return f"exported bank: {len(raw)} bytes -> {target.name}"
    finally:
        _close(c)


def import_bank_from_file(
    path: str,
    *,
    bank_id: str | None = None,
    url: str | None = None,
    workspace: Any = None,
    target_bank_id: str | None = None,
) -> str:
    """Import a bank export ZIP from the workspace into a (new) bank."""
    src = _safe_workspace_path(workspace, path, must_exist=True)
    archive = src.read_bytes()
    c = _client(url)
    try:
        res = c.import_bank(
            bank_id=bank_id or default_bank(),
            archive=archive,
            target_bank_id=target_bank_id or None,
        )
        return f"imported bank: {len(archive)} bytes ({res})"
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


def _json_arg(value: str, expected: type | tuple[type, ...], name: str) -> Any:
    raw = str(value or "").strip()
    if not raw:
        return None
    try:
        parsed = json.loads(raw)
    except Exception as exc:
        raise ValueError(f"{name}: invalid JSON ({exc})") from exc
    if not isinstance(parsed, expected):
        raise ValueError(f"{name}: JSON must be {getattr(expected, '__name__', expected)}")
    return parsed


def _csv(value: str) -> list[str]:
    return [x.strip() for x in str(value or "").split(",") if x.strip()]


def make_memory_tools(  # noqa: PLR0915
    bank_id: str | None = None, url: str | None = None, workspace: Any = None
) -> list[Any]:
    """LangChain tool wrappers for ``create_deep_agent(tools=...)``."""
    from langchain_core.tools import tool

    @tool
    def memory_recall(  # noqa: PLR0913, PLR0917
        query: str,
        budget: str = "",
        types: str = "",
        tags: str = "",
        include_entities: bool = False,
        tags_match: str = "",
        tag_groups: str = "",
        temporal_window: str = "",
        rerank: str = "",
        min_scores: str = "",
        trace: bool = False,
        include_chunks: bool = False,
        include_source_facts: bool = False,
        prefer_observations: bool | None = None,
        max_chunk_tokens: int = 0,
        max_source_facts_tokens: int = 0,
        max_entity_tokens: int = 0,
    ) -> str:
        """Search long-term memory for facts about the user, past work and preferences.

        Optional Hindsight filters: budget (low/mid/high), types (comma-separated:
        world/experience/observation), tags (comma-separated), include_entities,
        tags_match, tag_groups (JSON), temporal_window (JSON), rerank (JSON),
        min_scores (JSON), trace, include_chunks, include_source_facts,
        prefer_observations.
        """
        extra: dict[str, Any] = {}
        if budget:
            extra["budget"] = budget
        if types:
            extra["types"] = _csv(types)
        if tags:
            extra["tags"] = _csv(tags)
        if include_entities:
            extra["include_entities"] = True
        if tags_match:
            extra["tags_match"] = tags_match
        for key, raw in (
            ("tag_groups", tag_groups),
            ("temporal_window", temporal_window),
            ("rerank", rerank),
            ("min_scores", min_scores),
        ):
            parsed = _json_arg(raw, (list, dict), key)
            if parsed is not None:
                extra[key] = parsed
        for key, flag in (
            ("trace", trace),
            ("include_chunks", include_chunks),
            ("include_source_facts", include_source_facts),
        ):
            if flag:
                extra[key] = True
        for key, num in (
            ("max_chunk_tokens", max_chunk_tokens),
            ("max_source_facts_tokens", max_source_facts_tokens),
            ("max_entity_tokens", max_entity_tokens),
        ):
            if num:
                extra[key] = int(num)
        if prefer_observations is not None:
            extra["prefer_observations"] = bool(prefer_observations)
        if extra:
            return recall_text(query, bank_id=bank_id, url=url, **extra)
        return recall_text(query, bank_id=bank_id, url=url)

    @tool
    def memory_save(
        content: str,
        context: str = "",
        tags: str = "",
        document_id: str = "",
        metadata: str = "",
        timestamp: str = "",
        entities: str = "",
        update_mode: str = "",
        retain_async: bool = False,
        strategy: str = "",
        resolve_entities: bool | None = None,
        observation_scopes: str = "",
    ) -> str:
        """Save a durable fact or lesson to long-term memory. Optional tags/document_id group it.

        Advanced Hindsight fields: metadata/entities/observation_scopes are JSON strings;
        timestamp is ISO-8601; update_mode/strategy are upstream options.
        """
        extra: dict[str, Any] = {}
        if context:
            extra["context"] = context
        if tags:
            extra["tags"] = _csv(tags)
        if document_id:
            extra["document_id"] = document_id
        meta = _json_arg(metadata, dict, "metadata")
        if meta is not None:
            extra["metadata"] = {str(k): str(v) for k, v in meta.items()}
        ents = _json_arg(entities, list, "entities")
        if ents is not None:
            extra["entities"] = ents
        scopes = _json_arg(observation_scopes, (list, str), "observation_scopes")
        if scopes is not None:
            extra["observation_scopes"] = scopes
        if timestamp:
            extra["timestamp"] = timestamp
        if update_mode:
            extra["update_mode"] = update_mode
        if retain_async:
            extra["retain_async"] = True
        if strategy:
            extra["strategy"] = strategy
        if resolve_entities is not None:
            extra["resolve_entities"] = bool(resolve_entities)
        if extra:
            return retain_text(content, bank_id=bank_id, url=url, **extra)
        return retain_text(content, bank_id=bank_id, url=url)

    @tool
    def memory_reflect(
        query: str,
        budget: str = "",
        tags: str = "",
        response_schema: str = "",
        tags_match: str = "",
        include_facts: bool = False,
        exclude_mental_models: bool = False,
        fact_types: str = "",
        apply_all_directives: bool = False,
        abstain: bool = False,
        include_tool_calls: bool = False,
    ) -> str:
        """Synthesise an answer from long-term memory (when recall bullets are not enough)."""
        extra: dict[str, Any] = {}
        if budget:
            extra["budget"] = budget
        if tags:
            extra["tags"] = _csv(tags)
        schema = _json_arg(response_schema, dict, "response_schema")
        if schema is not None:
            extra["response_schema"] = schema
        if tags_match:
            extra["tags_match"] = tags_match
        if include_facts:
            extra["include_facts"] = True
        if exclude_mental_models:
            extra["exclude_mental_models"] = True
        if fact_types:
            extra["fact_types"] = _csv(fact_types)
        if apply_all_directives:
            extra["apply_all_directives"] = True
        if abstain:
            extra["abstain"] = True
        if include_tool_calls:
            extra["include_tool_calls"] = True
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
        tags_match: str = "",
        entity_id: str = "",
        time_field: str = "",
        start_date: str = "",
        end_date: str = "",
        offset: int = 0,
        consolidation_state: str = "",
    ) -> str:
        """List recent long-term memories (optionally filtered) for review."""
        extra: dict[str, Any] = {}
        if type:
            extra["type"] = type
        if state:
            extra["state"] = state
        if tags:
            extra["tags"] = _csv(tags)
        if tags_match:
            extra["tags_match"] = tags_match
        if entity_id:
            extra["entity_id"] = entity_id
        if time_field:
            extra["time_field"] = time_field
        if start_date:
            extra["start_date"] = start_date
        if end_date:
            extra["end_date"] = end_date
        if offset:
            extra["offset"] = int(offset)
        if consolidation_state:
            extra["consolidation_state"] = consolidation_state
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

    @tool
    def memory_export_pages(path: str = "memory-pages-export.md") -> str:
        """Export all Hindsight pages as a markdown bundle into a workspace file."""
        return export_pages_to_file(path, bank_id=bank_id, url=url, workspace=workspace)

    @tool
    def memory_ingest_file(path: str, context: str = "") -> str:
        """Retain a workspace file (or directory) as Hindsight memories."""
        return ingest_files_text(
            path, bank_id=bank_id, url=url, context=context, workspace=workspace
        )

    @tool
    def memory_ingest_knowledge_file(path: str, knowledge_bank_id: str = "") -> str:
        """Upload a workspace file into a Hindsight knowledge bank (default <bank>-kb)."""
        return ingest_files_text(
            path,
            bank_id=bank_id,
            url=url,
            workspace=workspace,
            knowledge=True,
            knowledge_bank_id=knowledge_bank_id or None,
        )

    @tool
    def memory_search_knowledge(
        query: str,
        knowledge_bank_id: str = "",
        max_tokens: int = 4096,
        budget: str = "mid",
        tags: str = "",
    ) -> str:
        """Search ingested Hindsight knowledge-base documents; returns cited passages with document_id."""
        return search_knowledge_text(
            query,
            bank_id=knowledge_bank_id or None,
            url=url,
            max_tokens=int(max_tokens),
            budget=budget,
            tags=_csv(tags) or None,
        )

    @tool
    def memory_list_knowledge_files(
        knowledge_bank_id: str = "", query: str = "", limit: int = 50
    ) -> str:
        """List documents in the Hindsight knowledge bank (filename, document_id, status)."""
        return list_knowledge_documents_text(
            bank_id=knowledge_bank_id or None,
            url=url,
            query=query,
            limit=int(limit),
        )

    @tool
    def memory_export_bank(
        path: str = "memory-bank-export.zip", include_history: bool = False
    ) -> str:
        """Export the whole Hindsight bank as a ZIP into a workspace file (backup)."""
        return export_bank_to_file(
            path,
            bank_id=bank_id,
            url=url,
            workspace=workspace,
            include_history=bool(include_history),
        )

    @tool
    def memory_import_bank(path: str, target_bank_id: str = "") -> str:
        """Import a Hindsight bank export ZIP from the workspace into a (new) bank."""
        return import_bank_from_file(
            path,
            bank_id=bank_id,
            url=url,
            workspace=workspace,
            target_bank_id=target_bank_id or None,
        )

    tools: list[Any] = [
        memory_recall,
        memory_save,
        memory_reflect,
        memory_list,
        memory_search_pages,
        memory_list_pages,
        memory_read_page,
        memory_export_pages,
        memory_ingest_file,
        memory_ingest_knowledge_file,
        memory_search_knowledge,
        memory_list_knowledge_files,
        memory_export_bank,
        memory_import_bank,
    ]
    page_writes = any(
        str(config.env(name, "0")).lower() in {"1", "true", "on", "yes"}
        for name in ("AGENT3_HINDSIGHT_PAGE_CREATE", "AGENT3_HINDSIGHT_PAGE_WRITE")
    )
    if page_writes:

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

        @tool
        def memory_update_page(
            page_id: str,
            name: str = "",
            source_query: str = "",
            parent_id: str = "",
            tags: str = "",
            max_tokens: int = 0,
        ) -> str:
            """Rename/move a Hindsight page or folder and/or update its options."""
            return update_page_text(
                page_id,
                name=name,
                source_query=source_query,
                parent_id=parent_id,
                tags=_csv(tags) or None,
                max_tokens=int(max_tokens) or None,
                bank_id=bank_id,
                url=url,
            )

        @tool
        def memory_delete_page(page_id: str) -> str:
            """Delete a Hindsight page or folder and its whole subtree."""
            return delete_page_text(page_id, bank_id=bank_id, url=url)

        @tool
        def memory_create_page_folder(name: str, parent_id: str = "") -> str:
            """Create a folder in the Hindsight page tree."""
            return create_page_folder_text(
                name, parent_id=parent_id or None, bank_id=bank_id, url=url
            )

        tools.extend(
            [memory_create_page, memory_update_page, memory_delete_page, memory_create_page_folder]
        )
    return tools
