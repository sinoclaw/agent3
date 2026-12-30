"""End-to-end approval over the real octop-gateway ChannelManager.

A fake channel drives the real manager worker(s): the turn runs inside
``MessageProcessor.__call__`` (which holds the per-session lock) and asks for
approval; the ``/approve`` reply must be resolved by the pre-lock inbound
handler, not queued behind the very turn that is waiting for it.
"""

from __future__ import annotations

import asyncio
import time
from pathlib import Path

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


async def _until(cond, timeout: float = 5.0) -> float:  # noqa: ANN001
    t0 = time.time()
    while time.time() - t0 < timeout:
        if cond():
            return time.time() - t0
        await asyncio.sleep(0.02)
    raise AssertionError("condition not met in time: " + repr(cond))


def _msg(cid: str, text: str, subject: str = "u1") -> InboundMessage:
    return InboundMessage(
        channel_id=cid,
        channel_type="fake",
        channel_subject=ChannelSubject(subject_id=subject, chat_type="direct"),
        content=[TextContent(text=text)],
    )


def test_approve_resolves_while_turn_holds_session_lock(tmp_path: Path) -> None:
    proc = Agent3Processor(output_dir=tmp_path, security="system")

    def fake_run(key: str, text: str) -> str:
        if "触发审批" in text:
            approve = proc._make_approver(key)
            ok = approve("execute", {"command": "curl http://x"}, "needs approval (network egress)")
            return f"approved={ok}"
        return f"echo:{text}"

    proc._run_turn = fake_run  # type: ignore[method-assign]
    ch = FakeChannel(proc)

    async def handler(channel, message, dispatch):  # noqa: ANN001, ARG001
        return await proc.handle_approval_inbound(channel, message)

    mgr = ChannelManager(processor=proc, inbound_handler=handler)

    async def go() -> None:
        await mgr.start()
        try:
            cid = await mgr.add_channel(ch)
            proc.manager = mgr
            proc._loop = asyncio.get_running_loop()

            ch.enqueue(_msg(cid, "触发审批"))
            await _until(lambda: any("需要你确认" in t for t in ch.sent))
            assert any("curl http://x" in t for t in ch.sent)

            t0 = time.time()
            ch.enqueue(_msg(cid, "/approve"))
            await _until(lambda: any("approved=True" in t for t in ch.sent))
            assert time.time() - t0 < 5.0  # resolved immediately, not after a 300s timeout
            assert any("已同意" in t for t in ch.sent)
            # normal turn path still works afterwards for the same session
            ch.enqueue(_msg(cid, "普通消息"))
            await _until(lambda: "echo:普通消息" in ch.sent)
        finally:
            await mgr.stop()

    asyncio.run(go())


def test_deny_and_reminder_through_manager(tmp_path: Path) -> None:
    proc = Agent3Processor(output_dir=tmp_path, security="system")

    def fake_run(key: str, text: str) -> str:
        ok = proc._make_approver(key)(
            "execute", {"command": "wget http://x"}, "needs approval (network egress)"
        )
        return f"approved={ok}"

    proc._run_turn = fake_run  # type: ignore[method-assign]
    ch = FakeChannel(proc)

    async def handler(channel, message, dispatch):  # noqa: ANN001, ARG001
        return await proc.handle_approval_inbound(channel, message)

    mgr = ChannelManager(processor=proc, inbound_handler=handler)

    async def go() -> None:
        await mgr.start()
        try:
            cid = await mgr.add_channel(ch)
            proc.manager = mgr
            proc._loop = asyncio.get_running_loop()
            ch.enqueue(_msg(cid, "go"))
            await _until(lambda: any("需要你确认" in t for t in ch.sent))
            ch.enqueue(_msg(cid, "等一下你"))
            await _until(lambda: any("还有一条待确认的操作" in t for t in ch.sent))
            ch.enqueue(_msg(cid, "拒绝"))
            await _until(lambda: any("approved=False" in t for t in ch.sent))
            assert any("已拒绝" in t for t in ch.sent)
        finally:
            await mgr.stop()

    asyncio.run(go())
