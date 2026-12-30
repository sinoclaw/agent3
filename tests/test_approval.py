"""Chat approval flow: pending ask → /approve or /deny reply → approver bool."""

from __future__ import annotations

import asyncio
from pathlib import Path

from agent3.channels.gateway import (
    Agent3Processor,
    PendingApproval,
    is_approval_command,
    parse_approval,
)


def _msg(text: str, subject: str = "u1"):
    from octop_gateway.models import ChannelSubject, InboundMessage, TextContent

    return InboundMessage(
        channel_id="qq-main",
        channel_type="qq",
        channel_subject=ChannelSubject(subject_id=subject, chat_type="direct"),
        content=[TextContent(text=text)],
    )


def test_parse_approval() -> None:
    assert parse_approval("/approve") is True
    assert parse_approval("同意") is True
    assert parse_approval(" 好的！") is True
    assert parse_approval("/deny") is False
    assert parse_approval("拒绝") is False
    assert parse_approval("帮我看看日志") is None


def test_pending_approval_reply_resolves(tmp_path: Path) -> None:
    proc = Agent3Processor(output_dir=tmp_path)
    key = "qq-main:u1"
    req = PendingApproval("execute", {"command": "sudo id"}, "privilege escalation")
    proc._approvals[key] = req

    async def collect(msg):
        return [ev async for ev in proc(msg)]

    # unrelated message → re-prompt, nothing resolved
    events = asyncio.run(collect(_msg("现在几点了")))
    assert not req.event.is_set() and req.approved is None
    assert "/approve" in events[0].content[0].text

    # approve
    events = asyncio.run(collect(_msg("同意")))
    assert req.event.is_set() and req.approved is True
    assert "已同意" in events[0].content[0].text


def test_pending_approval_deny(tmp_path: Path) -> None:
    proc = Agent3Processor(output_dir=tmp_path)
    req = PendingApproval("execute", {"command": "rm -rf /tmp/x"}, "recursive delete")
    proc._approvals["qq-main:u1"] = req

    async def collect(msg):
        return [ev async for ev in proc(msg)]

    events = asyncio.run(collect(_msg("拒绝")))
    assert req.event.is_set() and req.approved is False
    assert "已拒绝" in events[0].content[0].text


def test_approver_without_manager_denies(tmp_path: Path) -> None:
    proc = Agent3Processor(output_dir=tmp_path)
    approve = proc._make_approver("qq-main:u1")
    assert approve("execute", {"command": "sudo id"}, "privilege escalation") is False
    assert Agent3Processor(output_dir=tmp_path, auto_approve=True)._make_approver("k")(
        "execute", {"command": "sudo id"}, "x"
    ) is True


def test_approver_roundtrip_with_fake_channel(tmp_path: Path) -> None:
    """Ask in chat (worker thread) → prompt pushed → /approve reply resumes → True."""
    proc = Agent3Processor(output_dir=tmp_path, security="system")
    proc._session_meta["qq-main:u1"] = {
        "channel_id": "qq-main",
        "subject": {"subject_id": "u1", "chat_type": "direct"},
    }
    sent: list[tuple[str, str]] = []

    class FakeChannel:
        async def push_text(self, subject, text):
            sent.append((subject.subject_id, text))

    class FakeManager:
        def get_channel(self, cid):
            return FakeChannel() if cid == "qq-main" else None

    proc.manager = FakeManager()
    approve = proc._make_approver("qq-main:u1")

    async def main() -> bool:
        loop = asyncio.get_running_loop()
        proc._loop = loop
        fut = loop.run_in_executor(None, approve, "execute", {"command": "sudo id"}, "privilege escalation")
        for _ in range(50):
            await asyncio.sleep(0.05)
            if sent:
                break
        assert sent and "需要你确认" in sent[0][1] and "sudo id" in sent[0][1]
        events = [ev async for ev in proc(_msg("/approve"))]
        assert "已同意" in events[0].content[0].text
        return bool(await fut)

    assert asyncio.run(main()) is True

def test_bare_approval_command_without_pending(tmp_path: Path) -> None:
    """A stray /approve with nothing pending gets a notice, not a model round-trip."""
    proc = Agent3Processor(output_dir=tmp_path)

    async def collect(msg):
        return [ev async for ev in proc(msg)]

    for cmd in ("/approve", "/deny"):
        events = asyncio.run(collect(_msg(cmd)))
        assert "没有待确认的操作" in events[0].content[0].text

    # only the bare command forms are intercepted; ordinary words still reach the model
    assert is_approval_command("/approve") is True
    assert is_approval_command(" /deny ") is True
    assert is_approval_command("同意") is False
    assert is_approval_command("帮我跑一下测试") is False
