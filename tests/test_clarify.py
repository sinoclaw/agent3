"""The ``clarify`` tool: ask the user one question mid-turn and get the answer back."""

from __future__ import annotations

import asyncio
import time
from pathlib import Path

from agent3.core import clarify as CL


def test_format_prompt_and_parse_options() -> None:
    text = CL.format_clarify_prompt("要按月还是按季度？", ["按月", "按季度"])
    assert "要按月还是按季度？" in text and "1. 按月" in text and "2. 按季度" in text
    assert "序号" in text
    plain = CL.format_clarify_prompt("金额是多少？")
    assert "金额是多少？" in plain and "1." not in plain
    assert CL.parse_options("a\nb\n") == ["a", "b"]
    assert CL.parse_options("a | b") == ["a", "b"]
    assert CL.parse_options(["a", " ", "b"]) == ["a", "b"]
    assert CL.parse_options("") == [] and CL.parse_options(None) == []
    assert CL.parse_options("\n".join(str(i) for i in range(30))) == [
        str(i) for i in range(10)
    ]  # capped at 10


def test_parse_reply_maps_index_to_option_else_keeps_text() -> None:
    opts = ["按月", "按季度"]
    assert CL.parse_clarify_reply("2", opts) == "按季度"
    assert CL.parse_clarify_reply("#1。", opts) == "按月"
    assert CL.parse_clarify_reply(" 按季度 ", opts) == "按季度"
    assert CL.parse_clarify_reply("7", opts) == "7"  # out of range → literal
    assert CL.parse_clarify_reply("12.5 万", opts) == "12.5 万"
    assert CL.parse_clarify_reply("", opts) == ""


def test_pending_clarify_resolves_once() -> None:
    p = CL.PendingClarify("金额？", ["100", "200"])
    assert not p.event.is_set()
    assert p.resolve("2") == "200"
    assert p.event.is_set() and p.answer == "200"
    assert "金额？" in p.prompt_text()


def test_tool_returns_answer_notice_and_timeout_text() -> None:
    tool = CL.make_clarify_tool(lambda q, opts: f"答案:{q}|{len(opts)}")
    out = tool.invoke({"question": "哪个科目？", "options": "销售|管理"})
    assert out == "答案:哪个科目？|2"

    no_channel = CL.make_clarify_tool(None)
    assert no_channel.invoke({"question": "x"}) == CL.NO_CHANNEL_NOTICE

    timed_out = CL.make_clarify_tool(lambda q, opts: "")
    text = timed_out.invoke({"question": "x"})
    assert "no answer within" in text and "assumption" in text

    def boom(q, opts):  # noqa: ANN001, ANN202
        raise RuntimeError("channel down")

    assert "clarify failed" in CL.make_clarify_tool(boom).invoke({"question": "x"})


# -- gateway end-to-end: the answer arrives pre-lock, the turn resumes -----------
def _gateway_modules():
    from octop_gateway.channel import BaseChannel
    from octop_gateway.manager import ChannelManager
    from octop_gateway.models import ChannelSubject, InboundMessage, TextContent

    from agent3.channels.gateway import Agent3Processor

    class FakeChannel(BaseChannel):
        channel_type = "fake"

        def __init__(self, processor) -> None:  # noqa: ANN001
            super().__init__(processor, channel_id="fake", tenant_id="t")
            self.sent: list[str] = []

        async def start(self) -> None:
            return None

        async def stop(self) -> None:
            return None

        def parse_inbound(self, raw):  # noqa: ANN001, ANN201
            return raw

        async def _send_text(self, subject, text) -> None:  # noqa: ANN001
            self.sent.append(text)

        async def _send_content(self, subject, parts) -> None:  # noqa: ANN001
            self.sent.append(" ".join(getattr(p, "text", "") for p in parts))

        async def _send_media(self, subject, media) -> None:  # noqa: ANN001
            return None

    return Agent3Processor, ChannelManager, InboundMessage, TextContent, ChannelSubject, FakeChannel


async def _until(cond, timeout: float = 5.0) -> None:  # noqa: ANN001
    t0 = time.time()
    while time.time() - t0 < timeout:
        if cond():
            return
        await asyncio.sleep(0.02)
    raise AssertionError("condition not met in time")


def test_clarify_waits_for_chat_reply_while_turn_holds_the_lock(tmp_path: Path) -> None:
    (
        Agent3Processor,
        ChannelManager,
        InboundMessage,
        TextContent,
        ChannelSubject,
        FakeChannel,
    ) = _gateway_modules()
    proc = Agent3Processor(output_dir=tmp_path, security="system")

    def fake_run(key: str, text: str) -> str:
        if "问一下" in text:
            ask = proc._make_clarifier(key)
            answer = ask("差旅要按哪个标准报销？", ["A 标准", "B 标准"])
            return f"answer={answer}"
        return f"echo:{text}"

    proc._run_turn = fake_run  # type: ignore[method-assign]
    ch = FakeChannel(proc)

    async def handler(channel, message, dispatch):  # noqa: ANN001, ARG001
        return await proc.handle_pre_lock_inbound(channel, message)

    mgr = ChannelManager(processor=proc, inbound_handler=handler)

    def msg(text: str) -> InboundMessage:
        return InboundMessage(
            channel_id="fake",
            channel_type="fake",
            channel_subject=ChannelSubject(subject_id="u1", chat_type="direct"),
            content=[TextContent(text=text)],
        )

    async def go() -> None:
        await mgr.start()
        try:
            await mgr.add_channel(ch)
            proc.manager = mgr
            proc._loop = asyncio.get_running_loop()
            proc.clarify_timeout = 20.0

            ch.enqueue(msg("帮我问一下标准"))
            await _until(lambda: any("我需要你确认一件事" in t for t in ch.sent))
            assert any("A 标准" in t for t in ch.sent)

            t0 = time.time()
            ch.enqueue(msg("2"))  # answers option 2
            await _until(lambda: any("answer=B 标准" in t for t in ch.sent))
            assert time.time() - t0 < 5.0  # pre-lock, not after the turn finished
            assert any("收到，继续处理" in t for t in ch.sent)
            ch.enqueue(msg("普通消息"))
            await _until(lambda: "echo:普通消息" in ch.sent)
        finally:
            await mgr.stop()

    asyncio.run(go())


def test_clarify_times_out_and_tells_the_model_to_assume(tmp_path: Path) -> None:
    (
        Agent3Processor,
        ChannelManager,
        InboundMessage,
        TextContent,
        ChannelSubject,
        FakeChannel,
    ) = _gateway_modules()
    proc = Agent3Processor(output_dir=tmp_path, security="system")
    proc.clarify_timeout = 0.3
    assert proc._make_clarifier("fake:u1")("问题？", []) == CL.NO_CHANNEL_NOTICE  # no channel yet

    def fake_run(key: str, text: str) -> str:  # noqa: ARG001
        return f"got={proc._make_clarifier(key)('金额？', [])!r}"

    proc._run_turn = fake_run  # type: ignore[method-assign]
    ch = FakeChannel(proc)
    mgr = ChannelManager(processor=proc)

    def msg(text: str) -> InboundMessage:
        return InboundMessage(
            channel_id="fake",
            channel_type="fake",
            channel_subject=ChannelSubject(subject_id="u1", chat_type="direct"),
            content=[TextContent(text=text)],
        )

    async def go() -> None:
        await mgr.start()
        try:
            await mgr.add_channel(ch)
            proc.manager = mgr
            proc._loop = asyncio.get_running_loop()
            ch.enqueue(msg("问"))
            await _until(lambda: any("got=''" in t for t in ch.sent), timeout=10.0)
        finally:
            await mgr.stop()

    asyncio.run(go())
