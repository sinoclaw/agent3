"""A small kanban board the model can run in one workspace (todo → doing → review → done).

Hermes ships a 14-tool kanban with a dispatcher that spawns worker sessions.  This is
the deliberate minimal core: a JSON board at ``<workspace>/.agent3/kanban.json`` (0600,
atomic write, flock) with five tools — add / list / show / update / comment.  Cards
carry an id (``k1``, ``k2``…), status, priority, tags, an assignee, a comment thread
and a status history, so multi-step work survives compaction and session restarts.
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
from pathlib import Path
from typing import Any

from ..infra import store

log = logging.getLogger("agent3.kanban")

BOARD_RELPATH = Path(".agent3") / "kanban.json"
STATUSES = ("todo", "doing", "review", "done", "blocked")
PRIORITIES = ("low", "normal", "high")
MAX_TITLE = 200
MAX_DESC = 4000
MAX_COMMENT = 2000
MAX_TAGS = 10
MAX_TASKS = 500
MAX_HISTORY = 50
_LOCK = threading.RLock()
_ID_RE = re.compile(r"^k\d+$")


@contextlib.contextmanager
def _file_lock(path: Path) -> Iterator[None]:
    with _LOCK:
        lock_path = path.with_name(path.name + ".lock")
        lock_path.parent.mkdir(parents=True, exist_ok=True)
        with open(lock_path, "a+") as fh:
            fcntl.flock(fh.fileno(), fcntl.LOCK_EX)
            try:
                yield
            finally:
                fcntl.flock(fh.fileno(), fcntl.LOCK_UN)


def board_path(workspace: Path | str) -> Path:
    return Path(workspace) / BOARD_RELPATH


def _now() -> str:
    return time.strftime("%Y-%m-%d %H:%M:%S")


def _clean_tags(raw: str | list[str] | tuple[str, ...] | None) -> list[str]:
    if raw is None:
        return []
    items = raw.split(",") if isinstance(raw, str) else list(raw)
    out: list[str] = []
    for item in items:
        tag = str(item).strip().lstrip("#")[:32]
        if tag and tag not in out:
            out.append(tag)
    return out[:MAX_TAGS]


def _normalise(status: str, field: str = "status") -> str:
    value = str(status or "").strip().lower()
    allowed = STATUSES if field == "status" else PRIORITIES
    if value not in allowed:
        raise ValueError(f"unknown {field} {status!r}; expected one of {', '.join(allowed)}")
    return value


def _load(path: Path) -> dict[str, Any]:
    if not path.is_file():
        return {"next_id": 1, "tasks": []}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        log.warning("kanban board unreadable at %s — starting an empty board", path)
        return {"next_id": 1, "tasks": []}
    if not isinstance(data, dict) or not isinstance(data.get("tasks"), list):
        return {"next_id": 1, "tasks": []}
    data.setdefault("next_id", len(data["tasks"]) + 1)
    return data


def _save(path: Path, data: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    store.atomic_write_json(path, data)
    try:
        path.chmod(0o600)
    except OSError:
        pass


def _find(data: dict[str, Any], task_id: str) -> dict[str, Any]:
    tid = str(task_id or "").strip()
    if not _ID_RE.match(tid):
        raise ValueError(f"bad task id {task_id!r} (expected k<N>)")
    for task in data["tasks"]:
        if task.get("id") == tid:
            return task
    raise KeyError(f"no task {tid!r}")


def add_task(
    workspace: Path | str,
    title: str,
    description: str = "",
    status: str = "todo",
    priority: str = "normal",
    tags: str | list[str] = "",
    assignee: str = "",
) -> dict[str, Any]:
    """Create a card; returns the stored task."""
    title = " ".join(str(title or "").split())[:MAX_TITLE]
    if not title:
        raise ValueError("title is required")
    status = _normalise(status)
    priority = _normalise(priority, "priority")
    path = board_path(workspace)
    with _file_lock(path):
        data = _load(path)
        if len(data["tasks"]) >= MAX_TASKS:
            raise ValueError(f"board is full ({MAX_TASKS} tasks) — archive or remove some first")
        task = {
            "id": f"k{int(data.get('next_id') or 1)}",
            "title": title,
            "description": str(description or "")[:MAX_DESC],
            "status": status,
            "priority": priority,
            "tags": _clean_tags(tags),
            "assignee": str(assignee or "").strip()[:60],
            "created_at": _now(),
            "updated_at": _now(),
            "comments": [],
            "history": [{"ts": _now(), "from": "", "to": status}],
        }
        data["tasks"].append(task)
        data["next_id"] = int(task["id"][1:]) + 1
        _save(path, data)
    return task


def list_tasks(workspace: Path | str, status: str = "", limit: int = 30) -> dict[str, Any]:
    """Cards grouped by status (optionally only one status), newest update first."""
    path = board_path(workspace)
    data = _load(path)
    want = _normalise(status) if str(status or "").strip() else ""
    tasks = [t for t in data["tasks"] if not want or t.get("status") == want]
    order = {s: i for i, s in enumerate(STATUSES)}
    priority_order = {"high": 0, "normal": 1, "low": 2}
    tasks.sort(
        key=lambda t: (
            order.get(str(t.get("status")), 99),
            priority_order.get(str(t.get("priority")), 9),
            str(t.get("updated_at") or ""),
        )
    )
    limit = max(1, min(int(limit or 30), MAX_TASKS))
    shown = tasks[:limit]
    counts = {s: sum(1 for t in data["tasks"] if t.get("status") == s) for s in STATUSES}
    return {
        "counts": counts,
        "total": len(data["tasks"]),
        "shown": len(shown),
        "tasks": [
            {
                "id": t.get("id"),
                "title": t.get("title"),
                "status": t.get("status"),
                "priority": t.get("priority"),
                "tags": t.get("tags") or [],
                "assignee": t.get("assignee") or "",
                "comments": len(t.get("comments") or []),
                "updated_at": t.get("updated_at"),
            }
            for t in shown
        ],
    }


def show_task(workspace: Path | str, task_id: str) -> dict[str, Any]:
    """One card with description, comments and status history."""
    data = _load(board_path(workspace))
    task = _find(data, task_id)
    return {
        **task,
        "history": (task.get("history") or [])[-MAX_HISTORY:],
    }


def update_task(
    workspace: Path | str,
    task_id: str,
    *,
    status: str | None = None,
    title: str | None = None,
    description: str | None = None,
    priority: str | None = None,
    tags: str | list[str] | None = None,
    assignee: str | None = None,
) -> dict[str, Any]:
    """Move / edit a card.  A status change is recorded in the card's history."""
    path = board_path(workspace)
    with _file_lock(path):
        data = _load(path)
        task = _find(data, task_id)
        if status is not None and str(status).strip():
            new_status = _normalise(status)
            if new_status != task.get("status"):
                task.setdefault("history", []).append(
                    {"ts": _now(), "from": task.get("status", ""), "to": new_status}
                )
                task["status"] = new_status
        if title is not None and str(title).strip():
            task["title"] = " ".join(str(title).split())[:MAX_TITLE]
        if description is not None:
            task["description"] = str(description)[:MAX_DESC]
        if priority is not None and str(priority).strip():
            task["priority"] = _normalise(priority, "priority")
        if tags is not None:
            task["tags"] = _clean_tags(tags)
        if assignee is not None:
            task["assignee"] = str(assignee).strip()[:60]
        task["updated_at"] = _now()
        task["history"] = (task.get("history") or [])[-MAX_HISTORY:]
        _save(path, data)
    return task


def comment_task(workspace: Path | str, task_id: str, text: str) -> dict[str, Any]:
    """Append a comment to a card."""
    body = str(text or "").strip()[:MAX_COMMENT]
    if not body:
        raise ValueError("comment text is required")
    path = board_path(workspace)
    with _file_lock(path):
        data = _load(path)
        task = _find(data, task_id)
        task.setdefault("comments", []).append({"ts": _now(), "text": body})
        task["updated_at"] = _now()
        _save(path, data)
    return task


def board_summary(workspace: Path | str) -> str:
    """One-line board state for the system prompt (empty when there is no board)."""
    data = _load(board_path(workspace))
    tasks = data.get("tasks") or []
    if not tasks:
        return ""
    counts = {s: sum(1 for t in tasks if t.get("status") == s) for s in STATUSES}
    line = " ".join(f"{s}={n}" for s, n in counts.items() if n)
    open_tasks = [t for t in tasks if t.get("status") not in ("done",)]
    heads = "; ".join(
        f"{t['id']} {t.get('status')} {str(t.get('title'))[:40]}" for t in open_tasks[:5]
    )
    return f"Kanban board ({len(tasks)} cards): {line}" + (f"\nOpen: {heads}" if heads else "")


def make_kanban_tools(workspace: Path | str) -> list[Any]:
    """Build the five kanban tools bound to ``workspace``'s board."""
    from langchain_core.tools import tool

    ws = Path(workspace)

    @tool
    def kanban_add(
        title: str,
        description: str = "",
        status: str = "todo",
        priority: str = "normal",
        tags: str = "",
        assignee: str = "",
    ) -> str:
        """Create a kanban card in this session's board (status: todo|doing|review|done|blocked).

        priority: low|normal|high; tags: comma separated. Returns the new card as JSON.
        """
        try:
            out: Any = add_task(ws, title, description, status, priority, tags, assignee)
        except Exception as exc:  # noqa: BLE001
            out = {"error": str(exc)}
        return json.dumps(out, ensure_ascii=False)

    @tool
    def kanban_list(status: str = "", limit: int = 30) -> str:
        """List kanban cards (grouped by status; counts per status + compact rows as JSON)."""
        try:
            out: Any = list_tasks(ws, status, limit)
        except Exception as exc:  # noqa: BLE001
            out = {"error": str(exc)}
        return json.dumps(out, ensure_ascii=False)

    @tool
    def kanban_show(task_id: str) -> str:
        """Show one kanban card: description, tags, assignee, comments and status history."""
        try:
            out: Any = show_task(ws, task_id)
        except Exception as exc:  # noqa: BLE001
            out = {"error": str(exc)}
        return json.dumps(out, ensure_ascii=False)

    @tool
    def kanban_update(
        task_id: str,
        status: str = "",
        title: str = "",
        description: str = "",
        priority: str = "",
        tags: str = "",
        assignee: str = "",
    ) -> str:
        """Move a card (status: todo|doing|review|done|blocked) and/or edit it. Empty args are ignored."""
        try:
            out: Any = update_task(
                ws,
                task_id,
                status=status or None,
                title=title or None,
                description=description or None,
                priority=priority or None,
                tags=tags or None,
                assignee=assignee or None,
            )
        except Exception as exc:  # noqa: BLE001
            out = {"error": str(exc)}
        return json.dumps(out, ensure_ascii=False)

    @tool
    def kanban_comment(task_id: str, text: str) -> str:
        """Append a comment to a kanban card (progress notes, blockers, decisions)."""
        try:
            out: Any = comment_task(ws, task_id, text)
        except Exception as exc:  # noqa: BLE001
            out = {"error": str(exc)}
        return json.dumps(out, ensure_ascii=False)

    return [kanban_add, kanban_list, kanban_show, kanban_update, kanban_comment]
