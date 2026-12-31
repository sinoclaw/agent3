"""Kanban board: card lifecycle, persistence, tool wrappers, substrate wiring."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from agent3.core import substrate as S
from agent3.tools import kanban as K


def test_card_lifecycle_and_history(tmp_path: Path) -> None:
    task = K.add_task(tmp_path, "  write the  report ", "draft §1", tags="docs, writing,#docs")
    assert task["id"] == "k1" and task["title"] == "write the report"
    assert task["status"] == "todo" and task["tags"] == ["docs", "writing"]
    assert task["history"] == [{"ts": task["created_at"], "from": "", "to": "todo"}]

    moved = K.update_task(tmp_path, "k1", status="doing", priority="high", assignee="ann")
    assert moved["status"] == "doing" and moved["priority"] == "high" and moved["assignee"] == "ann"
    assert [h["to"] for h in moved["history"]] == ["todo", "doing"]
    # a no-op status keep the history clean
    assert len(K.update_task(tmp_path, "k1", status="doing")["history"]) == 2

    commented = K.comment_task(tmp_path, "k1", "blocked on numbers")
    assert commented["comments"][-1]["text"] == "blocked on numbers"
    shown = K.show_task(tmp_path, "k1")
    assert shown["description"] == "draft §1" and shown["comments"][0]["ts"]

    second = K.add_task(tmp_path, "second card", status="review", priority="low")
    assert second["id"] == "k2"
    board = K.list_tasks(tmp_path)
    assert board["counts"]["doing"] == 1 and board["counts"]["review"] == 1 and board["total"] == 2
    # priority breaks ties inside a status; status groups follow the workflow order
    assert [t["id"] for t in board["tasks"]] == ["k1", "k2"]
    assert K.list_tasks(tmp_path, status="review")["tasks"][0]["id"] == "k2"


def test_board_file_is_private_and_recoverable(tmp_path: Path) -> None:
    K.add_task(tmp_path, "a")
    path = K.board_path(tmp_path)
    assert path.is_file() and (path.stat().st_mode & 0o777) == 0o600
    path.write_text("{broken", encoding="utf-8")
    assert K.list_tasks(tmp_path)["total"] == 0  # corrupt board → empty, never a crash
    assert K.add_task(tmp_path, "b")["id"] == "k1"  # and it can be written again


def test_validation_errors(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="title is required"):
        K.add_task(tmp_path, "   ")
    with pytest.raises(ValueError, match="unknown status"):
        K.add_task(tmp_path, "x", status="someday")
    with pytest.raises(ValueError, match="unknown priority"):
        K.add_task(tmp_path, "x", priority="urgent")
    K.add_task(tmp_path, "x")
    with pytest.raises(ValueError, match="bad task id"):
        K.show_task(tmp_path, "../../etc/passwd")
    with pytest.raises(KeyError, match="no task"):
        K.show_task(tmp_path, "k9")
    with pytest.raises(ValueError, match="comment text is required"):
        K.comment_task(tmp_path, "k1", "  ")


def test_tools_return_json_and_errors(tmp_path: Path) -> None:
    add, ls, show, upd, comment = K.make_kanban_tools(tmp_path)
    created = json.loads(add.invoke({"title": "T", "tags": "a,b"}))
    assert created["id"] == "k1" and created["tags"] == ["a", "b"]
    assert json.loads(ls.invoke({}))["total"] == 1
    assert json.loads(show.invoke({"task_id": "k1"}))["title"] == "T"
    assert json.loads(upd.invoke({"task_id": "k1", "status": "done"}))["status"] == "done"
    assert (
        json.loads(comment.invoke({"task_id": "k1", "text": "ok"}))["comments"][0]["text"] == "ok"
    )
    assert "error" in json.loads(show.invoke({"task_id": "k7"}))
    assert "error" in json.loads(add.invoke({"title": "x", "status": "nope"}))


def test_board_summary_feeds_the_system_prompt(tmp_path: Path) -> None:
    assert K.board_summary(tmp_path) == ""
    K.add_task(tmp_path, "ship v1", status="doing", priority="high")
    K.add_task(tmp_path, "done thing", status="done")
    summary = K.board_summary(tmp_path)
    assert "2 cards" in summary and "doing=1 done=1" in summary
    assert "k1 doing ship v1" in summary
    prompt = S.build_system_prompt(tmp_path, board_context=summary)
    assert "## Kanban board right now" in prompt and "ship v1" in prompt
    assert "## Kanban board right now" not in S.build_system_prompt(tmp_path)


def test_substrate_registers_and_hides_kanban_tools(tmp_path: Path, monkeypatch) -> None:
    cap: dict = {}

    def fake_build_agent(**kw):  # noqa: ANN003, ANN202
        cap.update(kw)
        return None

    monkeypatch.setattr(S, "build_agent", fake_build_agent)
    ws = tmp_path / "ws"
    sub = S.DeepAgentsSubstrate(model=object(), memory_bank=None, security="off")
    sub.build(ws)
    names = {getattr(t, "name", "") for t in cap["tools"]}
    assert {"kanban_add", "kanban_list", "kanban_show", "kanban_update", "kanban_comment"} <= names
    assert "kanban_add" in sub.last_deferred_tools  # hidden behind tool_search (kanban_ prefix)
    assert cap["board_context"] is None  # no board yet → no prompt section

    K.add_task(ws, "first", status="todo")
    sub.build(ws)
    assert "first" in str(cap["board_context"])

    off = S.DeepAgentsSubstrate(model=object(), memory_bank=None, security="off", kanban=False)
    off.build(ws)
    assert not any(getattr(t, "name", "").startswith("kanban_") for t in cap["tools"])
