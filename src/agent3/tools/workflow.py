"""Deterministic staged workflow engine (``cognition.DecisionProcess``) for agent³.

A small, resumable state machine the model can *declare* for multi-stage procedures
(e.g. deploy: precheck → backup → apply → verify → done) and then only advance along
declared transitions.  Illegal skips are rejected by the engine — control flow is
deterministic Python (KADP), not free-form LLM output.

State lives in ``<workspace>/.agent3/workflow.json`` (one active workflow per session
workspace, atomic write + lock).  It is session working state — NOT long-term memory;
Hindsight stays untouched.
"""

from __future__ import annotations

import contextlib
import fcntl
import json
import logging
import re
import threading
import time
from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from ..infra import store

log = logging.getLogger("agent3.workflow")
logging.getLogger("cognition").setLevel(logging.WARNING)

WORKFLOW_RELPATH = Path(".agent3") / "workflow.json"
MAX_STAGES = 40
MAX_HISTORY = 200
MAX_DESC_CHARS = 300
_ID_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_.-]{0,59}$")
_LOCK = threading.RLock()


@contextlib.contextmanager
def _lock(path: Path) -> Iterator[None]:
    with _LOCK:
        lp = path.with_name(path.name + ".lock")
        lp.parent.mkdir(parents=True, exist_ok=True)
        with open(lp, "a+") as fh:
            fcntl.flock(fh.fileno(), fcntl.LOCK_EX)
            try:
                yield
            finally:
                fcntl.flock(fh.fileno(), fcntl.LOCK_UN)


@dataclass
class _FlowState:
    stage: str = ""
    target: str = ""
    history: list = field(default_factory=list)


def workflow_path(workspace: Path | str) -> Path:
    return Path(workspace) / WORKFLOW_RELPATH


def _read(path: Path) -> dict[str, Any] | None:
    if not path.is_file():
        return None
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ValueError(f"corrupt workflow file: {exc}") from exc
    if not isinstance(doc, dict) or not isinstance(doc.get("stages"), list):
        raise ValueError("corrupt workflow file: missing stages")
    return doc


def _save(path: Path, doc: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    store.atomic_write_json(path, doc)


def _clean_stages(stages: Any) -> list[dict[str, Any]]:
    if not isinstance(stages, list) or not stages:
        raise ValueError("stages must be a non-empty list of {id, desc?, next?}")
    out: list[dict[str, Any]] = []
    seen: set[str] = set()
    for i, raw in enumerate(stages):
        if not isinstance(raw, dict) or not raw.get("id"):
            raise ValueError(f"stage #{i} needs an id")
        sid = str(raw["id"]).strip()
        if not _ID_RE.match(sid):
            raise ValueError(f"bad stage id {sid!r} (must match {_ID_RE.pattern})")
        if sid in seen:
            raise ValueError(f"duplicate stage id: {sid}")
        seen.add(sid)
        out.append(
            {
                "id": sid,
                "desc": str(raw.get("desc") or "").strip()[:MAX_DESC_CHARS],
                "raw_next": raw.get("next"),
            }
        )
    if len(out) > MAX_STAGES:
        raise ValueError(f"too many stages (limit {MAX_STAGES})")
    ids = [s["id"] for s in out]
    for i, s in enumerate(out):
        raw_next = s.pop("raw_next")
        if raw_next is None:
            # default: linear order (next stage in the list; last stage terminal)
            nxt = [ids[i + 1]] if i + 1 < len(ids) else []
        else:
            if not isinstance(raw_next, list):
                raise ValueError(f"stage {s['id']}: next must be a list of stage ids")
            nxt = [str(x).strip() for x in raw_next]
        unknown = [x for x in nxt if x not in seen]
        if unknown:
            raise ValueError(f"stage {s['id']} points to unknown next stage(s): {unknown}")
        if s["id"] in nxt:
            raise ValueError(f"stage {s['id']} lists itself in next")
        s["next"] = nxt
    return out


def define_workflow(
    workspace: Path | str, name: str, stages: Any, start: str = ""
) -> dict[str, Any]:
    """Define/replace the session's staged workflow; returns its status."""
    nm = str(name or "").strip()[:80] or "workflow"
    clean = _clean_stages(stages)
    first = clean[0]["id"]
    st = str(start or "").strip() or first
    if st not in {s["id"] for s in clean}:
        raise ValueError(f"start stage {st!r} is not defined")
    doc = {
        "name": nm,
        "stages": clean,
        "start": st,
        "current": st,
        "history": [],
        "done": False,
        "updated_at": round(time.time(), 3),
    }
    path = workflow_path(workspace)
    with _lock(path):
        _save(path, doc)
    return status(workspace)


def _transitions(doc: dict[str, Any]) -> dict[str, list[str]]:
    return {s["id"]: list(s.get("next") or []) for s in doc["stages"]}


def _advance_dp(doc: dict[str, Any], target: str) -> str | None:
    """Run one Deterministic DecisionProcess step; returns the new stage or None if illegal."""
    from cognition import IOContainer, Operator
    from cognition.decision.dp import DecisionProcess

    trans = _transitions(doc)
    cur = str(doc.get("current") or doc.get("start") or "")

    class Move(Operator[_FlowState]):
        def __init__(self, frm: str, to: str) -> None:
            super().__init__(f"{frm}->{to}", terminal=True)
            self.frm, self.to = frm, to

        def can_perform(self, state: _FlowState, io: IOContainer) -> bool:  # noqa: ARG002
            return state.stage == self.frm and state.target == self.to

        def perform(self, state: _FlowState, io: IOContainer) -> _FlowState:  # noqa: ARG002
            state.history.append((self.frm, self.to))
            state.stage = self.to
            return state

    dp = DecisionProcess(lambda: _FlowState(stage=cur, target=target))  # type: ignore[arg-type]
    for frm, tos in trans.items():
        for to in tos:
            dp.add_operator(Move(frm, to))
    result = dp()
    return result.stage if result is not None else None


def advance_workflow(workspace: Path | str, to: str, note: str = "") -> dict[str, Any]:
    """Advance to stage ``to`` if (and only if) it is an allowed next stage."""
    path = workflow_path(workspace)
    target = str(to or "").strip()
    if not target:
        raise ValueError("to must be a non-empty stage id")
    with _lock(path):
        doc = _read(path)
        if doc is None:
            raise ValueError("no workflow defined (call workflow_define first)")
        cur = str(doc.get("current") or "")
        trans = _transitions(doc)
        allowed = trans.get(cur, [])
        if not allowed:
            raise ValueError(f"workflow already finished at {cur!r} (no next stages)")
        if target not in allowed:
            raise ValueError(f"illegal transition {cur} -> {target}; allowed next: {allowed}")
        new_stage = _advance_dp(doc, target)
        if new_stage is None:  # pragma: no cover - guarded by the allowed check above
            raise ValueError(f"illegal transition {cur} -> {target}; allowed next: {allowed}")
        doc["current"] = new_stage
        doc["done"] = not trans.get(new_stage, [])
        hist = list(doc.get("history") or [])
        hist.append(
            {
                "from": cur,
                "to": new_stage,
                "note": str(note or "")[:300],
                "ts": round(time.time(), 3),
            }
        )
        doc["history"] = hist[-MAX_HISTORY:]
        doc["updated_at"] = round(time.time(), 3)
        _save(path, doc)
    return status(workspace)


def status(workspace: Path | str) -> dict[str, Any]:
    """Current workflow stage, allowed next stages (with descriptions) and recent history."""
    path = workflow_path(workspace)
    doc = _read(path)
    if doc is None:
        return {"defined": False}
    stages = {s["id"]: s for s in doc["stages"]}
    cur = str(doc.get("current") or "")
    nxt = [
        {"id": x, "desc": stages.get(x, {}).get("desc", "")}
        for x in (stages.get(cur, {}).get("next") or [])
    ]
    return {
        "defined": True,
        "name": doc.get("name", ""),
        "current": cur,
        "current_desc": stages.get(cur, {}).get("desc", ""),
        "next": nxt,
        "done": bool(doc.get("done")) or not (stages.get(cur, {}).get("next") or []),
        "history": (doc.get("history") or [])[-10:],
    }


def workflow_summary(workspace: Path | str, max_chars: int = 160) -> str:
    """One-line prompt summary; '' when no workflow is defined (never raises)."""
    try:
        st = status(workspace)
    except Exception:  # noqa: BLE001
        return ""
    if not st.get("defined"):
        return ""
    if st.get("done"):
        text = f"workflow {st['name']!r}: done at {st['current']}"
    else:
        nxt = ", ".join(x["id"] for x in st.get("next") or [])
        text = f"workflow {st['name']!r}: stage {st['current']} (next: {nxt})"
    return text[:max_chars]


def make_workflow_tools(workspace: Path | str) -> list[Any]:
    """LangChain tools ``workflow_define`` / ``workflow_advance`` / ``workflow_status``."""
    try:
        import cognition  # noqa: F401
    except Exception as exc:  # noqa: BLE001
        log.warning("workflow tools unavailable: %s", exc)
        return []
    from langchain_core.tools import tool

    ws = Path(workspace)

    @tool
    def workflow_define(name: str, stages: list[dict[str, Any]], start: str = "") -> str:
        """Define a deterministic staged workflow for this session (replaces any previous one).

        stages=[{"id": "precheck", "desc": "...", "next": ["apply"]}, ...]. If `next` is omitted
        a stage advances to the next one in the list (linear); the last is terminal. Once defined,
        only declared transitions are allowed — use workflow_advance to move, never skip stages.
        """
        try:
            out = define_workflow(ws, name, stages, start)
        except Exception as exc:  # noqa: BLE001
            out = {"defined": False, "error": str(exc)}
        return json.dumps(out, ensure_ascii=False)

    @tool
    def workflow_advance(to: str, note: str = "") -> str:
        """Advance the active workflow to stage `to` (only declared next stages are accepted).

        Illegal transitions return {"error": "...allowed next: [...]"} and change nothing.
        """
        try:
            out = advance_workflow(ws, to, note)
        except Exception as exc:  # noqa: BLE001
            out = {"error": str(exc)}
        return json.dumps(out, ensure_ascii=False)

    @tool
    def workflow_status() -> str:
        """Show the active workflow: current stage, allowed next stages, done flag, recent history."""
        try:
            out = status(ws)
        except Exception as exc:  # noqa: BLE001
            out = {"defined": False, "error": str(exc)}
        return json.dumps(out, ensure_ascii=False)

    return [workflow_define, workflow_advance, workflow_status]
