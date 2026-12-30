"""Per-session typed world state — working memory powered by ``cognition.WorldGraph``.

This is **not** long-term memory.  Hindsight (``tools/memory.py``) remains the single
durable store for facts about the user, past work and preferences (``memory_recall`` /
``memory_save`` + the per-turn 768-token prefetch).  This module only keeps the
*current session's derived working state* — task entities, constraints, decisions and
relations — in ``<workspace>/.agent3/world.json`` so it can be discarded with the
session without losing anything durable.

The graph is a real ``cognition.WorldGraph``: entities are ``WorldNode(Entity)`` with
``name`` / ``kind`` / ``attrs`` (attrs is a JSON object stored as a hashable string),
relations are per-predicate ``BinaryRelation`` subclasses.  Every operation reloads
from disk, mutates through the WorldGraph API and writes back atomically.
"""

from __future__ import annotations

import contextlib
import fcntl
import json
import logging
import re
import threading
from collections.abc import Iterator
from pathlib import Path
from typing import Any

from ..infra import store

log = logging.getLogger("agent3.worldgraph")
logging.getLogger("cognition").setLevel(logging.WARNING)

WORLD_RELPATH = Path(".agent3") / "world.json"
MAX_ENTITIES = 200
MAX_RELATIONS = 400
MAX_ATTRS_CHARS = 2000
MAX_NAME_CHARS = 120
_PREDICATE_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,40}$")
_TYPES: dict[str, Any] = {}
_LOCKS: dict[str, threading.RLock] = {}
_LOCKS_GUARD = threading.Lock()


@contextlib.contextmanager
def _world_lock(path: Path) -> Iterator[None]:
    """Serialize read-modify-write cycles per state file (threads + processes).

    Parallel tool calls in one model step run in separate threads; without this lock two
    ``world_upsert`` calls read the same old file and the last write silently drops the other.
    """
    key = str(path.resolve())
    with _LOCKS_GUARD:
        lock = _LOCKS.get(key)
        if lock is None:
            lock = _LOCKS[key] = threading.RLock()
    with lock:
        lock_path = path.with_name(path.name + ".lock")
        lock_path.parent.mkdir(parents=True, exist_ok=True)
        with open(lock_path, "a+") as fh:
            fcntl.flock(fh.fileno(), fcntl.LOCK_EX)
            try:
                yield
            finally:
                fcntl.flock(fh.fileno(), fcntl.LOCK_UN)


def _types() -> dict[str, Any]:
    """Build (once) the WorldNode entity class and the relation-class factory."""
    if _TYPES:
        return _TYPES
    from cognition import BinaryRelation, Entity
    from pydantic import create_model

    class WorldNode(Entity):
        kind: str = ""
        attrs: str = "{}"

    def relation_cls(predicate: str) -> type:
        # edge key in cognition.WorldGraph is the relation class name
        return create_model(f"rel_{predicate}", __base__=BinaryRelation)

    _TYPES["node"] = WorldNode
    _TYPES["relation_cls"] = relation_cls
    return _TYPES


def world_path(workspace: Path | str) -> Path:
    return Path(workspace) / WORLD_RELPATH


def _clean_name(value: Any, field: str) -> str:
    name = str(value or "").strip()
    if not name:
        raise ValueError(f"{field} must be a non-empty string")
    if len(name) > MAX_NAME_CHARS:
        raise ValueError(f"{field} too long (>{MAX_NAME_CHARS} chars)")
    return name


def _clean_predicate(value: Any) -> str:
    pred = str(value or "").strip()
    if not _PREDICATE_RE.match(pred):
        raise ValueError("predicate must match ^[A-Za-z_][A-Za-z0-9_]{0,40}$")
    return pred


def _clean_attrs(attrs: Any) -> str:
    from ..core import guard

    if attrs is None:
        attrs = {}
    if isinstance(attrs, str):
        attrs = json.loads(attrs or "{}")
    if not isinstance(attrs, dict):
        raise ValueError("attrs must be a JSON object (dict)")
    cleaned = guard.scrub_value(attrs, pii=False)
    text = json.dumps(cleaned, ensure_ascii=False, sort_keys=True)
    if len(text) > MAX_ATTRS_CHARS:
        raise ValueError(f"attrs too large ({len(text)} chars > {MAX_ATTRS_CHARS})")
    return text


def _empty_doc() -> dict[str, Any]:
    return {"entities": [], "relations": []}


def _read_doc(path: Path) -> dict[str, Any]:
    if not path.is_file():
        return _empty_doc()
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ValueError(f"corrupt world state file: {exc}") from exc
    if not isinstance(doc, dict):
        raise ValueError("corrupt world state file: not an object")
    ents = doc.get("entities")
    rels = doc.get("relations")
    if not isinstance(ents, list) or not isinstance(rels, list):
        raise ValueError("corrupt world state file: missing entities/relations lists")
    return doc


def _build(doc: dict[str, Any]) -> Any:
    from cognition import WorldGraph

    t = _types()
    wg = WorldGraph()
    nodes: dict[str, Any] = {}
    for row in doc.get("entities") or []:
        if not isinstance(row, dict):
            continue
        name = str(row.get("name") or "").strip()
        if not name:
            continue
        raw_attrs = row.get("attrs")
        if isinstance(raw_attrs, dict):
            attrs_str = json.dumps(raw_attrs, ensure_ascii=False, sort_keys=True)
        else:
            attrs_str = str(raw_attrs or "{}")
        e = t["node"](name=name, kind=str(row.get("kind") or ""), attrs=attrs_str)
        nodes[name] = wg.add_entity(e).e
    for row in doc.get("relations") or []:
        if not isinstance(row, dict):
            continue
        src, dst, pred = (
            str(row.get("from") or ""),
            str(row.get("to") or ""),
            str(row.get("predicate") or ""),
        )
        if src not in nodes or dst not in nodes or not _PREDICATE_RE.match(pred):
            continue
        wg.add_relation(t["relation_cls"](pred)(entity1=nodes[src], entity2=nodes[dst]))
    return wg


def _dump(wg: Any) -> dict[str, Any]:
    entities = sorted(
        (
            {"name": str(e.name), "kind": str(e.kind), "attrs": _attrs_dict(str(e.attrs))}
            for e in wg.entities
        ),
        key=lambda r: r["name"],
    )
    rels = []
    for r in wg.relations:
        cls_name = type(r).__name__
        pred = cls_name[4:] if cls_name.startswith("rel_") else cls_name
        rels.append({"from": str(r.entity1.name), "predicate": pred, "to": str(r.entity2.name)})
    rels.sort(key=lambda r: (r["from"], r["predicate"], r["to"]))
    return {"entities": entities, "relations": rels}


def _attrs_dict(raw: str) -> dict[str, Any]:
    try:
        val = json.loads(raw or "{}")
    except ValueError:
        return {}
    return val if isinstance(val, dict) else {}


def _save(path: Path, doc: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    store.atomic_write_json(path, doc)


def read_world(
    workspace: Path | str, kind: str = "", name: str = "", predicate: str = ""
) -> dict[str, Any]:
    """Return the session's world state (optionally filtered by kind / entity name / predicate)."""
    path = world_path(workspace)
    doc = _read_doc(path)
    ents, rels = doc["entities"], doc["relations"]
    if name:
        keep = {r.get("name") for r in ents if r.get("name") == name}
        ents = [r for r in ents if r.get("name") == name]
        rels = [r for r in rels if r.get("from") in keep or r.get("to") in keep]
    if kind:
        ents = [r for r in ents if r.get("kind") == kind]
    if predicate:
        rels = [r for r in rels if r.get("predicate") == predicate]
    return {
        "entities": ents,
        "relations": rels,
        "counts": {"entities": len(ents), "relations": len(rels)},
    }


def upsert_entity(
    workspace: Path | str, name: str, kind: str = "", attrs: Any = None
) -> dict[str, Any]:
    """Create or replace one entity (same name keeps its relations; attrs replaces the old dict)."""
    nm = _clean_name(name, "name")
    kd = str(kind or "").strip()[:60]
    attr_json = _clean_attrs(attrs)
    path = world_path(workspace)
    t = _types()
    with _world_lock(path):
        doc = _read_doc(path)
        wg = _build(doc)
        if nm not in {str(e.name) for e in wg.entities} and len(doc["entities"]) >= MAX_ENTITIES:
            raise ValueError(f"too many entities (limit {MAX_ENTITIES})")
        wg.add_entity(t["node"](name=nm, kind=kd, attrs=attr_json))
        _save(path, _dump(wg))
    return {"ok": True, "entity": {"name": nm, "kind": kd, "attrs": _attrs_dict(attr_json)}}


def relate(workspace: Path | str, source: str, predicate: str, target: str) -> dict[str, Any]:
    """Add a directed relation ``source -predicate-> target`` (both entities must exist)."""
    src = _clean_name(source, "source")
    dst = _clean_name(target, "target")
    pred = _clean_predicate(predicate)
    path = world_path(workspace)
    t = _types()
    with _world_lock(path):
        doc = _read_doc(path)
        names = {str(r.get("name")) for r in doc["entities"]}
        missing = [n for n in (src, dst) if n not in names]
        if missing:
            raise ValueError(f"unknown entity: {', '.join(missing)} (call world_upsert first)")
        wg = _build(doc)
        if len(list(wg.relations)) >= MAX_RELATIONS:
            raise ValueError(f"too many relations (limit {MAX_RELATIONS})")
        nodes = {str(e.name): e for e in wg.entities}
        wg.add_relation(t["relation_cls"](pred)(entity1=nodes[src], entity2=nodes[dst]))
        _save(path, _dump(wg))
    return {"ok": True, "relation": {"from": src, "predicate": pred, "to": dst}}


def clear_world(workspace: Path | str) -> dict[str, Any]:
    """Drop the whole per-session world state (nothing durable is lost — Hindsight untouched)."""
    path = world_path(workspace)
    with _world_lock(path):
        if path.is_file():
            path.unlink()
    return {"ok": True, "cleared": True}


def world_summary(workspace: Path | str, max_chars: int = 400) -> str:
    """Compact one-block rendering of the session world for the system prompt (never raises)."""
    try:
        doc = _read_doc(world_path(workspace))
    except Exception:  # noqa: BLE001  (a corrupt state file must not break the turn)
        return ""
    ents, rels = doc["entities"], doc["relations"]
    if not ents and not rels:
        return ""
    ent_parts: list[str] = []
    for e in ents:
        name = str(e.get("name") or "")
        if not name:
            continue
        kind = str(e.get("kind") or "").strip()
        attrs = e.get("attrs") if isinstance(e.get("attrs"), dict) else {}
        label = f"{name}({kind})" if kind else name
        if attrs:
            label += " " + json.dumps(attrs, ensure_ascii=False, sort_keys=True)
        ent_parts.append(label)
    rel_parts = [f"{r.get('from')} -{r.get('predicate')}-> {r.get('to')}" for r in rels]
    text = "entities: " + "; ".join(ent_parts)
    if rel_parts:
        text += "\nrelations: " + "; ".join(rel_parts)
    if len(text) > max_chars:
        cut = text[: max(0, max_chars - 24)].rstrip()
        text = cut + f" …(+{len(ent_parts)} entities, {len(rel_parts)} relations)"
    return text


def make_worldgraph_tools(workspace: Path | str) -> list[Any]:
    """LangChain tools ``world_read`` / ``world_upsert`` / ``world_relate`` / ``world_clear``."""
    try:
        import cognition  # noqa: F401
    except Exception as exc:  # noqa: BLE001
        log.warning("worldgraph tools unavailable: %s", exc)
        return []
    from langchain_core.tools import tool

    ws = Path(workspace)

    @tool
    def world_read(kind: str = "", name: str = "", predicate: str = "") -> str:
        """Read this session's typed working state (entities + relations), optionally filtered.

        This is short-lived session working memory (current-task entities/constraints/relations),
        NOT long-term memory: for facts about the user or past work use memory_recall instead.
        """
        try:
            out = read_world(ws, kind=kind, name=name, predicate=predicate)
        except Exception as exc:  # noqa: BLE001
            out = {"error": str(exc)}
        return json.dumps(out, ensure_ascii=False)

    @tool
    def world_upsert(name: str, kind: str = "", attrs: dict[str, Any] | None = None) -> str:
        """Create or replace one entity in session working state (name, kind, attrs JSON object).

        Use for current-task facts (constraints, decisions, options, intermediate results).
        Do NOT use for durable user facts/preferences — those go to memory_save (Hindsight).
        Same name updates the entity and keeps its relations.
        """
        try:
            out = upsert_entity(ws, name, kind=kind, attrs=attrs)
        except Exception as exc:  # noqa: BLE001
            out = {"ok": False, "error": str(exc)}
        return json.dumps(out, ensure_ascii=False)

    @tool
    def world_relate(source: str, predicate: str, target: str) -> str:
        """Add a directed relation source -predicate-> target between two existing entities.

        predicate must be an identifier-like word (e.g. depends_on, blocks, owns). Both entities
        must already exist (world_upsert first). Relation is part of session working state only.
        """
        try:
            out = relate(ws, source, predicate, target)
        except Exception as exc:  # noqa: BLE001
            out = {"ok": False, "error": str(exc)}
        return json.dumps(out, ensure_ascii=False)

    @tool
    def world_clear() -> str:
        """Clear this session's working state (Hindsight long-term memory is unaffected)."""
        try:
            out = clear_world(ws)
        except Exception as exc:  # noqa: BLE001
            out = {"ok": False, "error": str(exc)}
        return json.dumps(out, ensure_ascii=False)

    return [world_read, world_upsert, world_relate, world_clear]
