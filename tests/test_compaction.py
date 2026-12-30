"""Context compaction: an oversized history is folded into a summary, not re-shipped whole."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from langchain_core.messages import AIMessage, HumanMessage, SystemMessage, ToolMessage

from agent3.channels.gateway import Agent3Processor
from agent3.core import compaction as C
from agent3.infra import obs, store


class _StubModel:
    """Model stub that records the prompts it is asked to summarise."""

    def __init__(self, answer: str = "要点：用户要求补齐能力") -> None:
        self.answer = answer
        self.prompts: list[str] = []

    def invoke(self, messages: list[Any], _cfg: Any = None) -> AIMessage:
        content = messages[-1].content if hasattr(messages[-1], "content") else str(messages[-1])
        self.prompts.append(str(content))
        return AIMessage(content=self.answer)


def _history(n: int, size: int) -> list[Any]:
    """n alternating human/ai messages, each padded to ``size`` characters."""
    out: list[Any] = []
    for i in range(n):
        pad = f"#{i} " + "x" * size
        out.append(HumanMessage(content=pad) if i % 2 == 0 else AIMessage(content=pad))
    return out


def test_env_knobs(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("AGENT3_COMPACT_CHARS", raising=False)
    monkeypatch.delenv("AGENT3_COMPACT_KEEP", raising=False)
    monkeypatch.delenv("AGENT3_COMPACT_CHUNK", raising=False)
    assert C.after_chars() == 150_000
    assert C.keep_messages() == 8
    assert C.chunk_chars() == 80_000
    monkeypatch.setenv("AGENT3_COMPACT_CHARS", "0")
    assert C.after_chars() == 0
    monkeypatch.setenv("AGENT3_COMPACT_CHARS", "nonsense")
    assert C.after_chars() == 150_000
    monkeypatch.setenv("AGENT3_COMPACT_KEEP", "1")  # clamped to a sane minimum
    assert C.keep_messages() == 2
    monkeypatch.setenv("AGENT3_COMPACT_CHUNK", "10")
    assert C.chunk_chars() == 4_000


def test_should_compact_thresholds(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("AGENT3_COMPACT_CHARS", "0")
    assert C.should_compact(_history(40, 500)) is False  # disabled
    monkeypatch.setenv("AGENT3_COMPACT_CHARS", "5000")
    assert C.should_compact(_history(4, 10)) is False  # too few messages
    assert C.should_compact(_history(40, 500)) is True
    assert C.should_compact(_history(40, 10)) is False  # small enough


def test_message_chars_counts_tool_calls() -> None:
    plain = AIMessage(content="hi")
    with_calls = AIMessage(
        content="", tool_calls=[{"name": "execute", "args": {"command": "ls"}, "id": "c1"}]
    )
    assert C.message_chars(with_calls) > C.message_chars(plain)
    assert C.message_chars({"role": "user", "content": "hi"}) >= 2


def test_split_keeps_tail_on_a_human_boundary() -> None:
    # ends with a tool result: the cut must walk back so the kept window opens with a human message
    history = [
        HumanMessage(content="a"),
        AIMessage(content="b"),
        HumanMessage(content="c"),
        AIMessage(content="d"),
        ToolMessage(content="e", tool_call_id="c1", name="execute"),
    ]
    cut = C.split_index(history, keep=2)
    assert cut == 2 and isinstance(history[cut], HumanMessage)
    assert C.split_index(history, keep=99) == 0  # nothing to fold
    assert C.split_index([AIMessage(content="x")] * 10, keep=2) == 8  # no human → plain cut


def test_compact_history_replaces_head_with_summary() -> None:
    history = _history(20, 200)
    stub = _StubModel()
    merged, info = C.compact_history(history, stub)
    assert info is not None and info["dropped_messages"] > 0
    assert isinstance(merged[0], SystemMessage) and "要点：用户要求补齐能力" in merged[0].content
    assert len(merged) == info["after_messages"] < len(history)
    assert info["chars_after"] < info["chars_before"]
    # the most recent messages survive verbatim
    assert merged[-1].content == history[-1].content
    assert merged[-2].content == history[-2].content
    assert merged[1] is not None and isinstance(
        merged[1], HumanMessage
    )  # kept window opens on a human turn
    assert "对话片段" in stub.prompts[0]


def test_summarise_folds_in_chunks_and_carries_the_summary(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("AGENT3_COMPACT_CHUNK", "4000")
    stub = _StubModel(answer="S")
    text = "A" * 9000  # → 3 chunks
    out = C.summarise_text(text, stub, size=4000)
    assert out == "S"
    assert len(stub.prompts) == 3
    assert "对话片段" in stub.prompts[0] and "已有摘要" not in stub.prompts[0]
    assert "已有摘要" in stub.prompts[1] and "已有摘要" in stub.prompts[2]


class _EmptyModel(_StubModel):
    def invoke(self, messages: list[Any], _cfg: Any = None) -> AIMessage:
        return AIMessage(content="")


def test_empty_summary_is_an_error_not_a_silent_drop() -> None:
    with pytest.raises(ValueError):
        C.compact_history(_history(20, 200), _EmptyModel())


def test_render_truncates_long_messages() -> None:
    block = C.render_message(AIMessage(content="y" * 10_000))
    assert "截断" in block and len(block) < 3_000
    assert block.startswith("[助手]")
    assert C.render_message(HumanMessage(content="hi")) == "[用户] hi"


def test_render_shows_tool_calls_and_handles_dicts() -> None:
    msg = AIMessage(
        content="", tool_calls=[{"name": "execute", "args": {"command": "ls"}, "id": "c1"}]
    )
    assert "[调用工具]" in C.render_message(msg) and "execute" in C.render_message(msg)
    assert C.render_message({"role": "user", "content": "hi"}) == "[用户] hi"


# -- turn engine integration --------------------------------------------------
class _FakeAgent:
    def __init__(self) -> None:
        self.payloads: list[list[Any]] = []

    def invoke(self, payload: dict[str, Any], _cfg: Any = None) -> dict[str, Any]:
        # the real graph turns the plain {"role": …} dict into a message object
        msgs = [
            m if not isinstance(m, dict) else HumanMessage(content=str(m.get("content") or ""))
            for m in payload["messages"]
        ]
        self.payloads.append(msgs)
        return {"messages": msgs + [AIMessage(content="done")]}


class _FakeSub:
    def __init__(self, agent: _FakeAgent) -> None:
        self.agent = agent

    def build(self, ws: Path, memory_context=None, extra_tools=None):  # noqa: ANN001, ANN201
        return self.agent


def _processor(tmp_path: Path, agent: _FakeAgent) -> Agent3Processor:
    p = Agent3Processor(model="deepseek-flash", output_dir=tmp_path)
    p._substrate_for = lambda key: _FakeSub(agent)  # type: ignore[method-assign]
    return p


def test_turn_compacts_before_invoking_and_persists(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("AGENT3_COMPACT_CHARS", "5000")
    monkeypatch.setenv("AGENT3_COMPACT_KEEP", "4")
    agent = _FakeAgent()
    p = _processor(tmp_path, agent)
    stub = _StubModel()
    p.engine._bare_models["deepseek-flash"] = stub

    d = p.session_dir("s:1")
    d.mkdir(parents=True, exist_ok=True)
    store.append_messages(d, _history(30, 600))  # way over the 5000-char limit

    assert p._run_turn("s:1", "再说一遍") == "done"
    sent = agent.payloads[0]
    assert isinstance(sent[0], SystemMessage) and "要点：用户要求补齐能力" in sent[0].content
    assert len(sent) < 32  # 30 old + the new question → folded
    assert sent[-1].content == "再说一遍"
    # the dropped messages are archived, the live file is small
    assert len(store.read_jsonl(d / "messages.archive.jsonl")) == 1
    reloaded = store.load_messages(d)
    assert reloaded is not None and len(reloaded) < 32 and isinstance(reloaded[0], SystemMessage)
    kinds = [e["kind"] for e in obs.read_events(d)]
    assert "compact" in kinds
    ev = next(e for e in obs.read_events(d) if e["kind"] == "compact")
    assert ev["ok"] is True and ev["dropped_messages"] > 0


def test_compaction_failure_keeps_the_old_history(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("AGENT3_COMPACT_CHARS", "5000")
    agent = _FakeAgent()
    p = _processor(tmp_path, agent)

    class _Boom:
        def invoke(self, *a: Any, **k: Any) -> Any:
            raise RuntimeError("summary model down")

    p.engine._bare_models["deepseek-flash"] = _Boom()
    d = p.session_dir("s:2")
    d.mkdir(parents=True, exist_ok=True)
    store.append_messages(d, _history(30, 600))

    assert p._run_turn("s:2", "还在吗") == "done"  # the turn still runs
    sent = agent.payloads[0]
    assert isinstance(sent[0], HumanMessage)  # nothing folded → history shipped as-is
    assert len(sent) == 31
    ev = next(e for e in obs.read_events(d) if e["kind"] == "compact")
    assert ev["ok"] is False


def test_no_compaction_below_the_threshold(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("AGENT3_COMPACT_CHARS", "1000000")
    agent = _FakeAgent()
    p = _processor(tmp_path, agent)
    p.engine._bare_models["deepseek-flash"] = _StubModel()
    d = p.session_dir("s:3")
    d.mkdir(parents=True, exist_ok=True)
    store.append_messages(d, _history(6, 50))
    assert p._run_turn("s:3", "hi") == "done"
    assert len(agent.payloads[0]) == 7
    assert not (d / "messages.archive.jsonl").exists()
    assert "compact" not in [e["kind"] for e in obs.read_events(d)]
