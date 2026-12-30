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


class _FakeChannel:
    def __init__(self) -> None:
        self.sent: list[tuple[str, str]] = []

    async def push_text(self, subject, text):  # noqa: ANN001
        self.sent.append((subject.subject_id, text))


def test_prelock_handler_resolves_approval_while_session_lock_held(tmp_path: Path) -> None:
    """The regression: octop-gateway holds the session lock for the whole turn, so the
    reply must be resolved by the pre-lock inbound handler (not by the queued turn)."""


    proc = Agent3Processor(output_dir=tmp_path, security="system")
    req = PendingApproval("execute", {"command": "curl http://169.254.169.254"}, "needs approval (network egress)")
    key = "qq-main:u1"
    proc._approvals[key] = req
    channel = _FakeChannel()

    async def main() -> bool:
        import asyncio as _a

        hold = _a.Event()
        release = _a.Event()

        async def turn_holding_lock() -> None:
            hold.set()
            await release.wait()

        turn = _a.create_task(turn_holding_lock())
        await hold.wait()
        # simulate the manager: message arrives while another turn holds the session lock
        claimed = await _a.wait_for(proc.handle_approval_inbound(channel, _msg("/approve")), timeout=1.0)
        release.set()
        await turn
        return claimed

    assert asyncio.run(main()) is True
    assert req.event.is_set() and req.approved is True
    assert any("已同意" in t for _, t in channel.sent)


def test_prelock_handler_deny_reminder_and_fallthrough(tmp_path: Path) -> None:
    proc = Agent3Processor(output_dir=tmp_path, security="system")
    key = "qq-main:u1"
    ch = _FakeChannel()

    # nothing pending → not claimed (normal routing continues)
    assert asyncio.run(proc.handle_approval_inbound(ch, _msg("/approve"))) is False
    assert ch.sent == []

    req = PendingApproval("execute", {"command": "wget x"}, "needs approval (network egress)")
    proc._approvals[key] = req

    # unrelated text while pending → claimed + reminder, still unresolved
    assert asyncio.run(proc.handle_approval_inbound(ch, _msg("你等一下"))) is True
    assert not req.event.is_set() and "还有一条待确认的操作" in ch.sent[-1][1]

    # deny word
    assert asyncio.run(proc.handle_approval_inbound(ch, _msg("拒绝"))) is True
    assert req.event.is_set() and req.approved is False and "已拒绝" in ch.sent[-1][1]


def test_run_gateway_installs_inbound_handler(monkeypatch, tmp_path: Path) -> None:
    from agent3.channels import gateway as gw

    captured: dict = {}

    class FakeManager:
        def __init__(self, **kw):
            captured.update(kw)

        async def start(self):
            return None

        async def add_channel(self, **kw):
            return kw.get("channel_id", "x")

    import octop_gateway.manager as om

    monkeypatch.setattr(om, "ChannelManager", FakeManager)
    from agent3.infra.config import GatewayConfig

    proc = Agent3Processor(output_dir=tmp_path)
    cfg = GatewayConfig.from_mapping({"channels": [{"type": "qq", "id": "qq-main"}]})

    async def go() -> None:
        task = asyncio.create_task(gw.run_gateway(cfg, proc))
        await asyncio.sleep(0.2)
        task.cancel()
        try:
            await task
        except asyncio.CancelledError:
            pass

    asyncio.run(go())
    assert callable(captured.get("inbound_handler"))
    assert captured.get("processor") is proc


def test_manager_admit_claims_approval_reply(tmp_path: Path) -> None:
    """Real ChannelManager._admit(): the approval reply is claimed pre-lock."""
    from octop_gateway.manager import ChannelManager

    proc = Agent3Processor(output_dir=tmp_path, security="system")
    req = PendingApproval("execute", {"command": "pip install x"}, "needs approval (package install)")
    proc._approvals["qq-main:u1"] = req
    ch = _FakeChannel()

    async def handler(channel, message, dispatch):  # noqa: ANN001, ARG001
        return await proc.handle_approval_inbound(channel, message)

    mgr = ChannelManager(processor=proc, inbound_handler=handler)

    async def go() -> bool:
        return await mgr._admit("qq-main", ch, _msg("同意"))  # noqa: SLF001

    assert asyncio.run(go()) is True
    assert req.event.is_set() and req.approved is True
    assert any("已同意" in t for _, t in ch.sent)
