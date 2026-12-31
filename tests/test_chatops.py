"""Chat commands: /new /model /usage /compact (state + gateway pre-lock path)."""

from __future__ import annotations

import asyncio
from pathlib import Path
from types import SimpleNamespace

from langchain_core.messages import AIMessage, HumanMessage

from agent3.channels import chatops
from agent3.core import compaction
from agent3.core.turn_engine import TurnEngine


def test_parse_chat_op() -> None:
    assert chatops.parse_chat_op("/new") == chatops.ChatOp("new")
    assert chatops.parse_chat_op(" /新会话 ") == chatops.ChatOp("new")
    assert chatops.parse_chat_op("/usage") == chatops.ChatOp("usage")
    assert chatops.parse_chat_op("/compact") == chatops.ChatOp("compact")
    assert chatops.parse_chat_op("/model") == chatops.ChatOp("model", "")
    assert chatops.parse_chat_op("/model deepseek-chat") == chatops.ChatOp("model", "deepseek-chat")
    assert chatops.parse_chat_op("/模型 reset") == chatops.ChatOp("model", "reset")
    assert chatops.parse_chat_op("/new extra") is None
    assert chatops.parse_chat_op("/usage please") is None
    assert chatops.parse_chat_op("hello") is None
    assert chatops.parse_chat_op("/unknown") is None


def test_command_tables_cover_every_word() -> None:
    # every alias in ALL_WORDS parses to a canonical name that has a handler
    assert len(chatops.ALL_WORDS) == len(set(chatops.ALL_WORDS))
    for word in chatops.ALL_WORDS:
        op = chatops.parse_chat_op(word)
        assert op is not None, word
        assert op.name in chatops._HANDLERS, word
    assert set(chatops._HANDLERS) == {name for name, _ in chatops._COMMAND_BY_WORD.values()}
    assert chatops.run_chat_op(chatops.ChatOp("nope"), object(), "s:1") == "（未知命令）"


def test_usage_reply_and_model_switch(tmp_path: Path) -> None:
    eng = TurnEngine(model="default-model", output_dir=tmp_path / "runs")
    key = "s:1"
    eng._usage[key] = {"prompt_tokens": 100, "completion_tokens": 50}
    eng._turns[key] = 3
    eng.histories[key] = [HumanMessage(content="hi"), AIMessage(content="yo")]
    u = eng.session_usage(key)
    assert (
        u["turns"] == 3
        and u["messages"] == 2
        and u["total_tokens"] == 150
        and u["model"] == "default-model"
    )
    reply = chatops.run_chat_op(chatops.ChatOp("usage"), eng, key)
    assert "本会话用量" in reply and "入 100 / 出 50" in reply and "turns" not in reply

    # /model show + set + reset
    shown = chatops.run_chat_op(chatops.ChatOp("model", ""), eng, key)
    assert "default-model" in shown and "/model <模型名>" in shown
    switched = chatops.run_chat_op(chatops.ChatOp("model", "other-model"), eng, key)
    assert "default-model" in switched and "other-model" in switched
    assert eng.model_for(key) == "other-model" and eng.model_for("s:other") == "default-model"
    assert "本会话覆盖" in chatops.run_chat_op(chatops.ChatOp("usage"), eng, key)
    reset = chatops.run_chat_op(chatops.ChatOp("model", "reset"), eng, key)
    assert "恢复默认" in reset and eng.model_for(key) == "default-model"
    bad = chatops.run_chat_op(chatops.ChatOp("model", "bad name"), eng, key)
    assert "invalid model name" in bad

    # busy guard for state-changing commands
    eng._active_turns.add(key)
    for op in (
        chatops.ChatOp("model", "x-model"),
        chatops.ChatOp("new"),
        chatops.ChatOp("compact"),
    ):
        assert "/stop" in chatops.run_chat_op(op, eng, key)
    assert "本会话用量" in chatops.run_chat_op(chatops.ChatOp("usage"), eng, key)
    eng._active_turns.discard(key)


def test_model_switch_rebuilds_substrate_with_new_model(tmp_path: Path) -> None:
    from agent3.channels.gateway import Agent3Processor

    p = Agent3Processor(model="deepseek-flash", output_dir=tmp_path)
    key = "s:1"
    captured: dict = {}

    def fake_build(k, model_name, **kw):
        captured["model"] = model_name
        return SimpleNamespace(model_name=model_name)

    p._build_substrate = fake_build  # type: ignore[method-assign]
    p.engine.set_model(key, "other-provider-model")
    sub = p._substrate_for(key)
    assert captured["model"] == "other-provider-model" and sub.model_name == "other-provider-model"
    # switching again drops the cached substrate so the next turn rebuilds
    p.engine.set_model(key, "third-model")
    p._substrate_for(key)
    assert captured["model"] == "third-model"


def test_new_session_archives_and_clears(tmp_path: Path) -> None:
    from agent3.infra import store

    eng = TurnEngine(model="m", output_dir=tmp_path / "runs")
    key = "s:1"
    msgs = [HumanMessage(content="hi"), AIMessage(content="yo")]
    eng.histories[key] = msgs
    eng._turns[key] = 5
    eng._usage[key] = {"prompt_tokens": 10, "completion_tokens": 5}
    store.append_messages(eng.session_dir(key), msgs)
    reply = chatops.run_chat_op(chatops.ChatOp("new"), eng, key)
    assert "已开始新会话" in reply and "2 条" in reply
    assert eng.histories[key] == [] and eng._turns[key] == 0
    assert eng.session_usage(key)["total_tokens"] == 0
    assert store.load_history(eng.session_dir(key)) == []
    assert (eng.session_dir(key) / store.ARCHIVE_FILE).is_file()
    # empty session → /new is still fine
    assert "0 条" in chatops.run_chat_op(chatops.ChatOp("new"), eng, key)


def test_compact_command_success_short_and_empty(tmp_path: Path, monkeypatch) -> None:
    eng = TurnEngine(model="m", output_dir=tmp_path / "runs")
    key = "s:1"
    assert "没有可压缩的历史" in chatops.run_chat_op(chatops.ChatOp("compact"), eng, key)

    msgs: list = []
    for i in range(20):
        msgs.append(HumanMessage(content=f"q{i} " + "x" * 50))
        msgs.append(AIMessage(content=f"a{i}"))
    eng.histories[key] = list(msgs)
    monkeypatch.setattr(
        compaction, "summarise_text", lambda text, model, size=None, info=None: "SUMMARY"
    )
    monkeypatch.setattr(eng, "_bare_model", lambda model_name=None: object())
    reply = chatops.run_chat_op(chatops.ChatOp("compact"), eng, key)
    assert "已压缩历史" in reply and "摘要" in reply
    from langchain_core.messages import SystemMessage

    assert isinstance(eng.histories[key][0], SystemMessage)
    assert "SUMMARY" in str(eng.histories[key][0].content)
    assert len(eng.histories[key]) < len(msgs)

    # too short: one message
    eng.histories[key] = [HumanMessage(content="only")]
    assert "历史太短" in chatops.run_chat_op(chatops.ChatOp("compact"), eng, key)
    # summariser failure → error reply, history untouched
    eng.histories[key] = list(msgs)
    monkeypatch.setattr(
        compaction, "summarise_text", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("boom"))
    )
    bad = chatops.run_chat_op(chatops.ChatOp("compact"), eng, key)
    assert "压缩失败" in bad and "boom" in bad and len(eng.histories[key]) == len(msgs)


def test_gateway_prelock_and_stream_paths(tmp_path: Path) -> None:
    from agent3.channels.gateway import Agent3Processor, make_dry_run_message

    p = Agent3Processor(model="m", output_dir=tmp_path)

    class Ch:
        def __init__(self) -> None:
            self.sent: list[str] = []

        async def push_text(self, subject, text) -> None:
            self.sent.append(text)

    ch = Ch()

    async def go() -> bool:
        return await p.handle_pre_lock_inbound(ch, make_dry_run_message("/usage"))

    assert asyncio.run(go()) is True
    assert ch.sent and "本会话用量" in ch.sent[-1]

    # direct processor path (no manager pre-lock): command answered without running a turn
    def boom(k, t):
        raise AssertionError("turn must not run for a chat command")

    p._run_turn = boom  # type: ignore[method-assign]

    async def collect():
        return [ev async for ev in p(make_dry_run_message("/model"))]

    events = asyncio.run(collect())
    texts = [
        str(getattr(part, "text", ""))
        for ev in events
        for part in (getattr(ev, "content", []) or [])
    ]
    assert any("当前模型" in t for t in texts)
    assert events[-1].type.value == "completed"
    # ordinary text is not claimed by the pre-lock chatop handler
    assert asyncio.run(p.handle_chatop_inbound(ch, make_dry_run_message("普通消息"))) is False
