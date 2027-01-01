"""Context compaction: an oversized history is folded into a summary, not re-shipped whole."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from langchain_core.messages import AIMessage, HumanMessage, SystemMessage, ToolMessage

from agent3.channels.gateway import Agent3Processor
from agent3.core import compaction as C
from agent3.infra import obs, store, trace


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
    monkeypatch.delenv("AGENT3_COMPACT_TAIL_CHARS", raising=False)
    monkeypatch.delenv("AGENT3_COMPACT_SUMMARY_CHARS", raising=False)
    assert C.after_chars() == 150_000
    assert C.keep_messages() == 8
    assert C.chunk_chars() == 120_000
    assert C.tail_chars() == 60_000
    assert C.summary_chars() == 2_000
    monkeypatch.setenv("AGENT3_COMPACT_TAIL_CHARS", "0")
    assert C.tail_chars() == 0  # budget disabled
    monkeypatch.setenv("AGENT3_COMPACT_SUMMARY_CHARS", "10")
    assert C.summary_chars() == 200  # clamped to a sane minimum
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


def _tool_heavy_turn(pairs: int, size: int) -> list[Any]:
    """One human message followed by ``pairs`` assistant/tool-call round trips (no human inside)."""
    out: list[Any] = [HumanMessage(content="上一轮"), HumanMessage(content="跑一下这个长任务")]
    for i in range(pairs):
        out.append(
            AIMessage(
                content="",
                tool_calls=[{"name": "execute", "args": {"command": f"step {i}"}, "id": f"c{i}"}],
            )
        )
        out.append(ToolMessage(content="z" * size, tool_call_id=f"c{i}", name="execute"))
    return out


def test_split_bounds_the_tail_even_inside_one_tool_heavy_turn() -> None:
    # 40 assistant/tool round trips, no human message after the first: the old split_index()
    # walked back to that single human message and kept the whole 100 k+ chars verbatim.
    history = _tool_heavy_turn(40, 2_500)
    assert C.history_chars(history) > 100_000
    cut = C.split_index(history, keep=8, tail_limit=20_000)
    assert cut > 0
    tail = history[cut:]
    assert C.history_chars(tail) <= 20_000 + 2_000  # budget honoured (one message of slack)
    assert not isinstance(history[cut], ToolMessage)  # never open on an orphan tool result
    # 0 disables the budget → old behaviour (cut back at the human message)
    assert C.history_chars(history[C.split_index(history, keep=8, tail_limit=0) :]) > 100_000


def test_split_skips_an_orphan_tool_result_at_the_budget_cut() -> None:
    history = [
        HumanMessage(content="a" * 500),
        AIMessage(content="", tool_calls=[{"name": "execute", "args": {}, "id": "c1"}]),
        ToolMessage(content="t" * 900, tool_call_id="c1", name="execute"),
        AIMessage(content="done"),
    ]
    # the budget lands exactly on the tool message → cut must advance past it
    cut = C.split_index(history, keep=2, tail_limit=1_000)
    assert not isinstance(history[cut], ToolMessage)
    assert C.history_chars(history[cut:]) <= 1_000


def test_compaction_shrinks_a_tool_heavy_tail_to_the_budget(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("AGENT3_COMPACT_CHARS", "150000")
    monkeypatch.setenv("AGENT3_COMPACT_TAIL_CHARS", "20000")
    history = _tool_heavy_turn(60, 3_000)  # ~180 k chars in one turn
    assert C.should_compact(history)
    stub = _StubModel()
    merged, info = C.compact_history(history, stub)
    assert info is not None
    assert info["chars_after"] < 25_000  # summary + budgeted tail → back under the threshold
    assert info["chars_after"] < C.after_chars()
    assert not C.should_compact(merged)  # the next turn does not compact again
    assert info["tail_chars"] <= 20_000 + 3_000
    assert isinstance(merged[0], SystemMessage)


def test_summary_is_hard_capped(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("AGENT3_COMPACT_SUMMARY_CHARS", "400")
    monkeypatch.setenv("AGENT3_COMPACT_TAIL_CHARS", "2000")
    stub = _StubModel(answer="很长的摘要 " * 500)
    merged, info = C.compact_history(_history(20, 400), stub)
    assert info is not None and info["summary_chars"] <= 400
    assert merged[0].content.endswith("(摘要已截断)")
    assert len(merged[0].content) <= 400 + 200  # note prefix + capped summary


def test_cap_summary_prefers_a_sentence_boundary() -> None:
    text = "第一句话。" * 10
    out = C.cap_summary(text, cap=25)
    assert len(out) <= 25 and out.endswith("(摘要已截断)")
    assert out.startswith("第一句话。")
    assert len(C.cap_summary(text, cap=10)) == 10  # too small for the marker → plain truncation
    assert C.cap_summary("短", cap=25) == "短"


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


def test_summarise_parallel_chunks_then_merges(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("AGENT3_COMPACT_CHUNK", "4000")
    stub = _StubModel(answer="S")
    text = "A" * 9000  # → 3 chunks
    info: dict = {}
    out = C.summarise_text(text, stub, size=4000, info=info)
    assert out == "S" and info["chunks"] == 3
    assert len(stub.prompts) == 4  # 3 independent chunk summaries + 1 fold
    chunk_prompts = [p for p in stub.prompts if "【对话片段】" in p]
    fold_prompts = [p for p in stub.prompts if "【已有摘要】" in p]
    assert len(chunk_prompts) == 3 and all("已有摘要" not in p for p in chunk_prompts)
    assert len(fold_prompts) == 1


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
        return {"messages": [*msgs, AIMessage(content="done")]}


class _FakeSub:
    def __init__(self, agent: _FakeAgent) -> None:
        self.agent = agent

    def build(self, ws: Path, memory_context=None, extra_tools=None):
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
    # the fold is also a trace span, so `agent3 trace` can price compaction separately
    sp = next(s for s in trace.read_spans(d) if s["kind"] == "compact")
    assert sp["dropped_messages"] == ev["dropped_messages"]
    assert sp["chars_after"] == ev["chars_after"] and sp["chunks"] >= 1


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
