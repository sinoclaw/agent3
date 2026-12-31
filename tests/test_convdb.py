from __future__ import annotations

import json
from pathlib import Path

from langchain_core.messages import AIMessage, HumanMessage

from agent3.infra import convdb, store


def _session(tmp_path: Path) -> Path:
    sd = tmp_path / "sessions" / "s1"
    sd.mkdir(parents=True)
    (sd / "session.json").write_text(json.dumps({"session": "qq:test"}), encoding="utf-8")
    return sd


def test_mirror_turns_messages_archive_and_rewrite(tmp_path: Path) -> None:
    sd = _session(tmp_path)
    store.append_transcript(sd, 1, "今天看看订单系统", "好的，先看日志")
    store.append_transcript(sd, 2, "顺便查一下猫", "收到")
    assert convdb.db_path(sd).is_file() and convdb.db_path(sd).name == "conversations.db"
    turns = convdb.read_turns_from_db(sd)
    assert len(turns) == 2 and turns[0]["user"] == "今天看看订单系统"

    store.append_messages(sd, [HumanMessage(content="q1"), AIMessage(content="a1")])
    store.append_messages(sd, [HumanMessage(content="q2"), AIMessage(content="a2")])
    latest = convdb.load_latest_messages_payload(sd)
    assert latest and len(latest["messages"]) == 2
    # rewrite replaces mirror batches (compaction)
    store.rewrite_messages(sd, [HumanMessage(content="summary")])
    latest = convdb.load_latest_messages_payload(sd)
    assert latest and len(latest["messages"]) == 1
    # archive mirrored
    store.archive_messages(sd, [HumanMessage(content="old")])
    conn = convdb.connect(sd)
    try:
        assert conn.execute("SELECT COUNT(*) FROM archives").fetchone()[0] == 1
    finally:
        conn.close()
    # JSONL missing -> load_messages falls back to SQLite mirror
    (sd / store.HISTORY_FILE).unlink()
    msgs = store.load_messages(sd)
    assert msgs and msgs[0].content == "summary"


def test_search_turns_fts_and_like(tmp_path: Path) -> None:
    sd = _session(tmp_path)
    store.append_transcript(sd, 1, "订单系统导出失败", "检查权限")
    store.append_transcript(sd, 2, "买只猫", "不可以")
    hits = convdb.search_turns([tmp_path / "sessions"], "订单系统", limit=5)
    assert len(hits) == 1 and hits[0]["turn"] == 1 and hits[0]["session"] == "qq:test"
    # short term (<3 chars) uses LIKE fallback
    hits2 = convdb.search_turns([tmp_path / "sessions"], "猫", limit=5)
    assert len(hits2) == 1 and hits2[0]["turn"] == 2
    assert convdb.search_turns([tmp_path / "sessions"], "不存在的词", limit=5) == []


def test_reindex_and_stats_and_cli(tmp_path: Path, capsys) -> None:
    sd = _session(tmp_path)
    store.append_transcript(sd, 1, "hello world", "hi")
    store.append_messages(sd, [HumanMessage(content="x")])
    convdb.db_path(sd).unlink()
    res = convdb.reindex_session(sd)
    assert res == {"turns": 1, "batches": 1, "archives": 0, "skipped": 0}
    assert convdb.reindex_session(sd)["skipped"] == 1
    st = convdb.stats([tmp_path / "sessions"])
    assert st["sessions"] == 1 and st["db_sessions"] == 1 and st["turns"] == 1

    from agent3.cli.ops import cmd_sessions

    assert cmd_sessions(["reindex", "--output", str(tmp_path / "runs")]) == 0
    out = capsys.readouterr().out
    assert "reindexed" in out
    (tmp_path / "runs" / "sessions" / "s1").mkdir(parents=True)
    shutil_src = tmp_path / "sessions" / "s1"
    import shutil

    for name in ("session.json", "transcript.jsonl", "messages.jsonl", "messages.archive.jsonl"):
        if (shutil_src / name).is_file():
            shutil.copy2(shutil_src / name, tmp_path / "runs" / "sessions" / "s1" / name)
    assert cmd_sessions(["reindex", "--output", str(tmp_path / "runs"), "--force"]) == 0
    capsys.readouterr()
    assert cmd_sessions(["search", "hello", "--output", str(tmp_path / "runs")]) == 0
    assert "hello world" in capsys.readouterr().out
    assert cmd_sessions(["stats", "--output", str(tmp_path / "runs")]) == 0
    assert '"turns": 1' in capsys.readouterr().out


def test_session_search_tool_prefers_sqlite(tmp_path: Path) -> None:
    sd = _session(tmp_path)
    store.append_transcript(sd, 1, "数据库镜像测试", "已记录")
    from agent3.tools.sessions import search_sessions

    text = search_sessions("数据库镜像", [tmp_path / "sessions"], limit=5)
    assert "session=qq:test" in text and "数据库镜像测试" in text
