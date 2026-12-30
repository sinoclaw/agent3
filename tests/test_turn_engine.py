"""TurnEngine tests: per-session serialisation, persistence, observability wiring."""

from __future__ import annotations

import threading
import time
from pathlib import Path
from typing import Any

from langchain_core.messages import AIMessage

from agent3.channels.gateway import Agent3Processor
from agent3.infra import obs, store


class _FakeAgent:
    def __init__(self, delay: float = 0.0, answer: str = "ok") -> None:
        self.delay = delay
        self.answer = answer
        self.active = 0
        self.max_active = 0
        self._guard = threading.Lock()

    def invoke(self, payload: dict[str, Any], _cfg=None) -> dict[str, Any]:
        with self._guard:
            self.active += 1
            self.max_active = max(self.max_active, self.active)
        try:
            if self.delay:
                time.sleep(self.delay)
            msgs = list(payload["messages"])
            return {"messages": msgs + [AIMessage(content=self.answer)]}
        finally:
            with self._guard:
                self.active -= 1


class _FakeSub:
    def __init__(self, agent: _FakeAgent) -> None:
        self.agent = agent
        self.builds = 0

    def build(self, ws: Path, memory_context=None, extra_tools=None):  # noqa: ANN001, ANN201
        self.builds += 1
        return self.agent


def _processor(tmp_path: Path, agent: _FakeAgent) -> Agent3Processor:
    p = Agent3Processor(model="deepseek-flash", output_dir=tmp_path)
    sub = _FakeSub(agent)
    p._substrate_for = lambda key: sub  # type: ignore[method-assign]
    return p


def test_turn_persists_transcript_messages_events(tmp_path: Path) -> None:
    agent = _FakeAgent(answer="hello back")
    p = _processor(tmp_path, agent)
    out = p._run_turn("s:1", "hi there")
    assert out == "hello back"
    d = p.session_dir("s:1")
    rows = store.read_jsonl(d / "transcript.jsonl")
    assert rows and rows[-1]["user"] == "hi there" and rows[-1]["assistant"] == "hello back"
    meta = store.load_session_meta(d)
    assert meta["session"] == "s:1" and meta["turns"] == 1
    # full history (tool calls included) survives a restart
    again = Agent3Processor(model="deepseek-flash", output_dir=tmp_path)
    hist = again._load_history("s:1")
    assert len(hist) == 2 and hist[0]["content"] == "hi there"
    kinds = [e["kind"] for e in obs.read_events(d)]
    assert "turn" in kinds


def test_concurrent_turns_in_one_session_are_serialised(tmp_path: Path) -> None:
    agent = _FakeAgent(delay=0.15)
    p = _processor(tmp_path, agent)
    threads = [threading.Thread(target=p._run_turn, args=("s:1", f"m{i}")) for i in range(3)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert agent.max_active == 1, "same-session turns overlapped"
    # different sessions may run in parallel
    agent2 = _FakeAgent(delay=0.15)
    p2 = _processor(tmp_path / "other", agent2)
    ts = [threading.Thread(target=p2._run_turn, args=(f"s:{i}", "x")) for i in range(2)]
    for t in ts:
        t.start()
    for t in ts:
        t.join()
    assert agent2.max_active == 2


def test_harness_edit_rebuilds_and_calls_are_observed(tmp_path: Path) -> None:
    agent = _FakeAgent()
    p = _processor(tmp_path, agent)
    p._run_turn("s:2", "one")
    ws = p._workspace_for("s:2")
    (ws / "systemprompt.md").write_text("NEW", encoding="utf-8")
    p._run_turn("s:2", "two")
    d = p.session_dir("s:2")
    turns = [e for e in obs.read_events(d) if e["kind"] == "turn"]
    assert len(turns) == 2 and all(t["elapsed_s"] >= 0 for t in turns)
