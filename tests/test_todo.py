"""Task list tools: todo_write / todo_read round-trip and rendering."""

from __future__ import annotations

from pathlib import Path

from agent3.tools import todo as T


def test_parse_accepts_checkboxes_and_bullets() -> None:
    items = "[ ] one\n[x] two\n- three\n- [x] four\n✅ five\n\n* six\nplain seven"
    todos = T._parse(items)
    assert [t["done"] for t in todos] == [False, True, False, True, True, False, False]
    assert [t["text"] for t in todos] == [
        "one",
        "two",
        "three",
        "four",
        "five",
        "six",
        "plain seven",
    ]


def test_write_read_round_trip(tmp_path: Path) -> None:
    ws = tmp_path / "ws"
    out = T.write_todos(ws, "[ ] step one\n[ ] step two")
    assert "task list (0/2 done):" in out and "[ ] step one" in out
    assert T.read_todos(ws) == out

    out2 = T.write_todos(ws, "[x] step one\n[ ] step two")
    assert "task list (1/2 done):" in out2 and "[x] step one" in out2
    assert (ws / ".agent3" / "todo.json").is_file()

    assert "empty" in T.write_todos(ws, "")
    assert "empty" in T.read_todos(ws)


def test_read_without_a_file_is_empty(tmp_path: Path) -> None:
    assert T.read_todos(tmp_path) == "(task list is empty)"


def test_tools_expose_the_two_names(tmp_path: Path) -> None:
    tools = T.make_todo_tools(tmp_path)
    names = [t.name for t in tools]
    assert names == ["todo_write", "todo_read"]
    assert "task list (1/1 done)" in tools[0].invoke({"items": "[x] done"})
    assert "[x] done" in tools[1].invoke({})
