"""session_search / session_read over transcript files."""

from __future__ import annotations

import json
from pathlib import Path

from agent3.tools.sessions import make_session_tools, read_session, search_sessions


def _write_session(root: Path, sid: str, key: str, rows: list[tuple[str, str]]) -> None:
    d = root / "sessions" / sid
    d.mkdir(parents=True)
    (d / "session.json").write_text(
        json.dumps({"session": key, "turns": len(rows)}), encoding="utf-8"
    )
    with (d / "transcript.jsonl").open("w", encoding="utf-8") as fh:
        for i, (u, a) in enumerate(rows, 1):
            fh.write(json.dumps({"turn": i, "user": u, "assistant": a}, ensure_ascii=False) + "\n")


def test_search_and_read(tmp_path: Path) -> None:
    root = tmp_path / "runs"
    _write_session(
        root, "aaa", "qq-main:u1", [("你好", "我是 agent³"), ("帮我查天气", "北京晴 25 度")]
    )
    _write_session(root, "bbb", "a2a:ctx-1", [("修 cron rm 的 bug", "已修好并加了测试")])
    dirs = [root / "sessions"]

    out = search_sessions("cron bug", dirs)
    assert "a2a:ctx-1" in out and "已修好" in out
    assert "qq-main:u1" not in out
    out2 = search_sessions("天气 北京", dirs)
    assert "qq-main:u1" in out2 and "北京晴" in out2
    assert "no past conversation" in search_sessions("zzz-not-there", dirs)

    read = read_session("u1", dirs, limit=1)
    assert "qq-main:u1" in read and "帮我查天气" in read and "你好" not in read

    tools = {t.name: t for t in make_session_tools(dirs, default_session="qq-main:u1")}
    assert "cron" in tools["session_search"].invoke({"query": "cron"})
    assert "帮我查天气" in tools["session_read"].invoke({})
