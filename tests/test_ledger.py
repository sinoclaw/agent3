"""Ledger + manifest tests (reproducibility record) and `agent3 trace` CLI."""

from __future__ import annotations

import json
from pathlib import Path

from agent3 import cli
from agent3.channels.gateway import Agent3Processor
from agent3.core import turn_engine
from agent3.core import turn_engine as te_mod
from agent3.infra import ledger


class _Agent:
    def invoke(self, payload, cfg=None):
        from langchain_core.messages import AIMessage

        return {
            "messages": [
                *list(payload["messages"]),
                AIMessage(
                    content="",
                    tool_calls=[{"name": "execute", "args": {"command": "ls"}, "id": "c1"}],
                ),
                AIMessage(
                    content="done",
                    usage_metadata={"input_tokens": 10, "output_tokens": 2, "total_tokens": 12},
                ),
            ]
        }


class _Sub:
    def build(self, ws, memory_context=None, extra_tools=None):
        return _Agent()


def test_repo_commit_and_harness_digest(tmp_path: Path) -> None:
    commit = ledger.repo_commit()
    assert commit is None or (isinstance(commit, str) and len(commit) == 40)
    ws = tmp_path / "ws"
    (ws / "skills").mkdir(parents=True)
    (ws / "systemprompt.md").write_text("v1", encoding="utf-8")
    (ws / "skills" / "a.md").write_text("s", encoding="utf-8")
    d1 = ledger.harness_digest(ws)
    (ws / "systemprompt.md").write_text("v2", encoding="utf-8")
    d2 = ledger.harness_digest(ws)
    assert len(d1) == 64 and d1 != d2
    assert ledger.prompt_digest("hi") == ledger.prompt_digest("hi")


def test_turn_writes_manifest_and_ledger(tmp_path: Path) -> None:
    p = Agent3Processor(model="deepseek-flash", output_dir=tmp_path)
    p._substrate_for = lambda key: _Sub()  # type: ignore[method-assign]
    p._run_turn("s:ledger", "hello")
    rows = ledger.read_ledger(tmp_path)
    assert len(rows) == 1
    r = rows[0]
    assert r["session"] == "s:ledger" and r["turn"] == 1
    assert r["model"] == "deepseek-flash" and r["tool_calls"] == 1
    assert r["prompt_tokens"] == 10 and r["completion_tokens"] == 2
    assert len(r["harness_sha256"]) == 64 and len(r["prompt_sha256"]) == 64
    m = json.loads((p.session_dir("s:ledger") / "manifest.json").read_text(encoding="utf-8"))
    assert m["turn"] == 1 and m["session"] == "s:ledger"
    # second turn appends
    p._run_turn("s:ledger", "again")
    rows = ledger.read_ledger(tmp_path)
    assert [x["turn"] for x in rows] == [1, 2]


def test_summarize_aggregates_sessions() -> None:
    rows = [
        {
            "session": "a",
            "ts": 1,
            "prompt_tokens": 10,
            "completion_tokens": 5,
            "cost_cny": 0.01,
            "tool_calls": 2,
            "model": "m",
            "commit": "c1",
        },
        {
            "session": "a",
            "ts": 3,
            "prompt_tokens": 20,
            "completion_tokens": 0,
            "cost_cny": 0.02,
            "tool_calls": 1,
            "model": "m",
            "commit": "c2",
        },
        {
            "session": "b",
            "ts": 2,
            "prompt_tokens": 1,
            "completion_tokens": 1,
            "cost_cny": 0.0,
            "tool_calls": 0,
            "model": "m2",
            "commit": None,
        },
    ]
    s = ledger.summarize(rows)
    assert s["total"] == {
        "turns": 3,
        "prompt_tokens": 31,
        "completion_tokens": 6,
        "cache_read_tokens": 0,
        "cost_cny": 0.03,
        "tool_calls": 3,
        "model_calls": 0,
        "errors": 0,
    }
    assert s["sessions"]["a"]["errors"] == 0
    # an error row is counted but contributes no tokens/cost
    s2 = ledger.summarize([*rows, {"session": "a", "ts": 4, "model": "m", "error": "boom"}])
    assert (
        s2["total"]["turns"] == 4 and s2["total"]["errors"] == 1 and s2["total"]["cost_cny"] == 0.03
    )
    assert s2["sessions"]["a"]["errors"] == 1
    assert s["sessions"]["a"]["turns"] == 2 and s["sessions"]["a"]["tool_calls"] == 3
    assert s["sessions"]["a"]["last_commit"] == "c2"
    assert list(s["sessions"]) == ["a", "b"]  # newest first


def test_trace_cli_json_and_text(tmp_path: Path, capsys) -> None:
    ledger.record(
        tmp_path,
        {
            "session": "qq:u1",
            "ts": 100.0,
            "prompt_tokens": 5,
            "completion_tokens": 2,
            "cost_cny": 0.004,
            "tool_calls": 1,
            "model": "deepseek-flash",
            "commit": "abcdef1234567890",
        },
    )
    assert cli.main(["trace", "--output", str(tmp_path), "--json"]) == 0
    data = json.loads(capsys.readouterr().out)
    assert data["total"]["turns"] == 1 and data["sessions"]["qq:u1"]["tool_calls"] == 1

    assert cli.main(["trace", "--output", str(tmp_path)]) == 0
    out = capsys.readouterr().out
    assert "turns=1" in out and "qq:u1" in out and "commit=abcdef12" in out

    assert cli.main(["trace", "--output", str(tmp_path), "--session", "nope"]) == 0
    assert "turns=0" in capsys.readouterr().out


def test_turn_engine_imports_ledger() -> None:
    assert turn_engine is te_mod
