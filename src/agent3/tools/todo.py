"""Task list for agent³ — the ``todo_write`` / ``todo_read`` pair (Hermes: ``todo_list``).

A long turn benefits from writing down the plan before acting: it survives a
context squeeze, makes progress visible in the transcript, and gives the user
something concrete to read when the turn hits its budget.  The list is one JSON
file per session workspace (``<workspace>/.agent3/todo.json``), so it is
inspectable and does not depend on any external service.

Items are plain lines: ``[ ] fix the test`` / ``[x] shipped``.  ``todo_write``
replaces the whole list (pass ``""`` to clear it); ``todo_read`` renders it.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

TODO_RELPATH = Path(".agent3") / "todo.json"


def _todo_file(workspace: Path | str) -> Path:
    return Path(workspace) / TODO_RELPATH


def _parse(items: str) -> list[dict[str, Any]]:
    """One item per line → ``[{"done": bool, "text": str}]``."""
    out: list[dict[str, Any]] = []
    for raw in str(items or "").splitlines():
        line = raw.strip()
        if not line:
            continue
        done = False
        for prefix in ("[x]", "[X]", "x ", "X ", "- [x]", "- [X]", "✅"):
            if line.startswith(prefix):
                done = True
                line = line[len(prefix) :].strip()
                break
        for prefix in ("[ ]", "- [ ]", "-", "*"):
            if line.startswith(prefix):
                line = line[len(prefix) :].strip()
                break
        if line:
            out.append({"done": done, "text": line})
    return out


def render(todos: list[dict[str, Any]]) -> str:
    if not todos:
        return "(task list is empty)"
    done = sum(1 for t in todos if t["done"])
    lines = [f"task list ({done}/{len(todos)} done):"]
    lines += [f"{'[x]' if t['done'] else '[ ]'} {t['text']}" for t in todos]
    return "\n".join(lines)


def write_todos(workspace: Path | str, items: str) -> str:
    """Replace the task list; returns the rendered list."""
    todos = _parse(items)
    path = _todo_file(workspace)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(todos, ensure_ascii=False, indent=2), encoding="utf-8")
    return render(todos)


def read_todos(workspace: Path | str) -> str:
    """Read the task list back (empty file → the canned empty notice)."""
    path = _todo_file(workspace)
    try:
        todos = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return "(task list is empty)"
    return render([t for t in todos if isinstance(t, dict)] if isinstance(todos, list) else [])


def make_todo_tools(workspace: Path | str) -> list[Any]:
    """LangChain tools ``todo_write`` / ``todo_read`` for one workspace."""
    from langchain_core.tools import tool

    ws = Path(workspace)

    @tool
    def todo_write(items: str) -> str:
        """Replace the task list for this session. One item per line; prefix finished items with [x]."""
        return write_todos(ws, items)

    @tool
    def todo_read() -> str:
        """Show the current task list."""
        return read_todos(ws)

    return [todo_write, todo_read]
