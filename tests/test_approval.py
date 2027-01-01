"""Chat approval flow: pending ask → /approve or /deny reply → approver bool."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path

from agent3.channels.approval import (
    approval_interaction,
    build_approval_prompt,
    verdict_from_choice,
)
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
    assert (
        Agent3Processor(output_dir=tmp_path, auto_approve=True)._make_approver("k")(
            "execute", {"command": "sudo id"}, "x"
        )
        is True
    )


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
        fut = loop.run_in_executor(
            None, approve, "execute", {"command": "sudo id"}, "privilege escalation"
        )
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

    async def push_text(self, subject, text):
        self.sent.append((subject.subject_id, text))


def test_prelock_handler_resolves_approval_while_session_lock_held(tmp_path: Path) -> None:
    """The regression: octop-gateway holds the session lock for the whole turn, so the
    reply must be resolved by the pre-lock inbound handler (not by the queued turn)."""

    proc = Agent3Processor(output_dir=tmp_path, security="system")
    req = PendingApproval(
        "execute", {"command": "curl http://169.254.169.254"}, "needs approval (network egress)"
    )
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
        claimed = await _a.wait_for(
            proc.handle_approval_inbound(channel, _msg("/approve")), timeout=1.0
        )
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
    req = PendingApproval(
        "execute", {"command": "pip install x"}, "needs approval (package install)"
    )
    proc._approvals["qq-main:u1"] = req
    ch = _FakeChannel()

    async def handler(channel, message, dispatch):
        return await proc.handle_approval_inbound(channel, message)

    mgr = ChannelManager(processor=proc, inbound_handler=handler)

    async def go() -> bool:
        return await mgr._admit("qq-main", ch, _msg("同意"))

    assert asyncio.run(go()) is True
    assert req.event.is_set() and req.approved is True
    assert any("已同意" in t for _, t in ch.sent)


def _click_msg(request_id: str, choice_id: str, subject: str = "u1"):
    """Inbound message octop-gateway synthesises for a card button click."""
    msg = _msg(choice_id, subject=subject)
    msg.metadata["interaction"] = {
        "request_id": request_id,
        "choice_id": choice_id,
        "choice_ids": [choice_id],
        "values": [choice_id],
        "reply_text": choice_id,
    }
    return msg


def test_pending_approval_gets_request_id() -> None:
    a, b = PendingApproval("execute", {}, "x"), PendingApproval("execute", {}, "x")
    assert a.request_id and a.request_id != b.request_id


def test_approval_prompt_renders_approve_deny_buttons() -> None:
    req = PendingApproval(
        "execute", {"command": "systemctl restart x"}, "needs approval (system service)"
    )
    prompt = build_approval_prompt(req, 300)
    assert prompt.kind == "approval" and prompt.request_id == req.request_id
    assert [(c.choice_id, c.label, c.style) for c in prompt.choices] == [
        ("approve", "同意一次", "primary"),
        ("allow_tools", "本会话同意", "default"),
        ("allow_all", "始终同意", "default"),
        ("deny", "拒绝", "danger"),
    ]
    assert "需要你确认" in prompt.title and "sudo" not in prompt.body
    assert "systemctl restart x" in prompt.body and "300 秒" in prompt.body
    assert "触发原因" in prompt.body and "操作内容" in prompt.body

    # two rows of two buttons, each carrying the request id back as button data
    from octop_gateway.approval import qq_keyboard

    rows = qq_keyboard(prompt)["content"]["rows"]
    assert len(rows) == 2
    assert [b["id"] for b in rows[0]["buttons"]] == ["approve", "allow_tools"]
    assert [b["id"] for b in rows[1]["buttons"]] == ["allow_all", "deny"]
    assert req.request_id in rows[0]["buttons"][0]["action"]["data"]

    # the channel renders it as a QQ markdown + inline-keyboard card
    from octop_gateway.channels.qq.channel import QQChannel
    from octop_gateway.models import ChannelSubject

    card = QQChannel.approval_card(
        object.__new__(QQChannel),
        ChannelSubject(
            subject_id="u1", chat_type="direct", metadata={"msg_type": "c2c", "user_openid": "u1"}
        ),
        prompt,
    )
    assert card["msg_type"] == 2 and card["keyboard"]["content"]["rows"]


def test_button_click_resolves_the_pending_approval(tmp_path: Path) -> None:
    proc = Agent3Processor(output_dir=tmp_path, security="system")
    req = PendingApproval("execute", {"command": "sudo id"}, "privilege escalation")
    proc._approvals["qq-main:u1"] = req
    ch = _FakeChannel()

    assert (
        asyncio.run(proc.handle_approval_inbound(ch, _click_msg(req.request_id, "approve"))) is True
    )
    assert req.event.is_set() and req.approved is True
    assert "已同意" in ch.sent[-1][1]

    # deny button
    proc2 = Agent3Processor(output_dir=tmp_path, security="system")
    req2 = PendingApproval("execute", {"command": "rm -rf /"}, "destructive")
    proc2._approvals["qq-main:u1"] = req2
    ch2 = _FakeChannel()
    assert (
        asyncio.run(proc2.handle_approval_inbound(ch2, _click_msg(req2.request_id, "deny"))) is True
    )
    assert req2.event.is_set() and req2.approved is False and "已拒绝" in ch2.sent[-1][1]


def test_stale_button_never_resolves_a_new_approval(tmp_path: Path) -> None:
    proc = Agent3Processor(output_dir=tmp_path, security="system")
    req = PendingApproval("execute", {"command": "pip install x"}, "package install")
    proc._approvals["qq-main:u1"] = req
    ch = _FakeChannel()

    # click from an older card
    assert (
        asyncio.run(proc.handle_approval_inbound(ch, _click_msg("oldrequestid", "approve"))) is True
    )
    assert not req.event.is_set() and req.approved is None
    assert "已经失效" in ch.sent[-1][1] and "pip install x" in ch.sent[-1][1]

    # click after the turn ended (nothing pending) → notice, not a model round-trip
    proc._approvals.clear()
    assert (
        asyncio.run(proc.handle_approval_inbound(ch, _click_msg(req.request_id, "approve"))) is True
    )
    assert "已经失效" in ch.sent[-1][1]


def test_approval_prompt_prefers_native_card(tmp_path: Path) -> None:
    proc = Agent3Processor(output_dir=tmp_path)
    proc._session_meta["qq-main:u1"] = {
        "channel_id": "qq-main",
        "subject": {"subject_id": "u1", "chat_type": "direct"},
    }
    calls: list[tuple[str, object]] = []

    class CardChannel:
        async def request_approval(self, subject, prompt):
            calls.append((subject.subject_id, prompt))

        async def push_text(self, subject, text):  # pragma: no cover - must not be used
            raise AssertionError("text fallback used for a card channel")

    class FakeManager:
        def get_channel(self, cid):
            return CardChannel() if cid == "qq-main" else None

    proc.manager = FakeManager()
    req = PendingApproval(
        "execute", {"command": "systemctl restart agent3-gateway"}, "system service"
    )
    asyncio.run(
        proc._send_approval_prompt(
            "qq-main", proc._session_meta["qq-main:u1"]["subject"], req, "qq-main:u1"
        )
    )
    assert len(calls) == 1 and calls[0][0] == "u1"
    prompt = calls[0][1]
    assert prompt.request_id == req.request_id
    assert [c.label for c in prompt.choices] == ["同意一次", "本会话同意", "始终同意", "拒绝"]


def test_approval_interaction_parsing_and_verdicts() -> None:
    assert verdict_from_choice("approve") is True
    assert verdict_from_choice("reject") is False
    assert verdict_from_choice("deny") is False
    assert verdict_from_choice("whatever") is None
    assert approval_interaction(_msg("hi")) == ("", "")
    rid, cid = approval_interaction(_click_msg("r1", "approve"))
    assert (rid, cid) == ("r1", "approve")
    # plain text reply keeps working
    assert parse_approval("/approve") is True


def test_auto_approve_tools_skips_chat_and_records_event(tmp_path: Path) -> None:
    """Whitelisted tools skip the chat round-trip; everything else still asks (and denies without a channel)."""
    from agent3.infra import obs

    proc = Agent3Processor(output_dir=tmp_path, auto_approve_tools=("execute", "process_start"))
    approve = proc._make_approver("qq-main:u1")
    token = obs.set_session_dir(tmp_path / "s")
    try:
        ok = approve(
            "execute",
            {"command": "pip install jq"},
            "needs approval (package install)",
        )
        assert ok is True
        assert approve("process_start", {"command": "sleep 1"}, "x") is True
        # a tool that is NOT on the whitelist still needs a chat channel → denied here
        assert approve("write_file", {"file_path": "/x"}, "x") is False
    finally:
        obs.reset(token)
    rows = [
        json.loads(line)
        for line in (tmp_path / "s" / obs.EVENTS_FILE).read_text().splitlines()
        if line.strip()
    ]
    auto = [r for r in rows if r.get("kind") == "approval" and r.get("auto")]
    assert len(auto) == 2 and all(r["approved"] is True for r in auto)
    assert all(r["tool"] in ("execute", "process_start") for r in auto)


def test_auto_approve_tools_default_is_empty(tmp_path: Path) -> None:
    """The library default stays interactive — the whitelist comes from the CLI/deployment."""
    proc = Agent3Processor(output_dir=tmp_path)
    assert proc.auto_approve_tools == frozenset()
    assert proc._make_approver("qq-main:u1")("execute", {"command": "sudo id"}, "x") is False


def test_parse_tool_names() -> None:
    from agent3.infra.config import DEFAULT_AUTO_APPROVE_TOOLS, parse_tool_names

    assert DEFAULT_AUTO_APPROVE_TOOLS == "execute,execute_code,process_start"
    assert parse_tool_names("execute,process_start") == ("execute", "process_start")
    assert parse_tool_names(" execute ;  process_start ") == ("execute", "process_start")
    assert parse_tool_names("execute,execute") == ("execute",)
    assert parse_tool_names(["execute"]) == ("execute",)
    for off in ("", "off", "none", "-", "false", None):
        assert parse_tool_names(off) == (), off


def test_gateway_cli_passes_auto_approve_tools(monkeypatch) -> None:
    import agent3.channels.gateway as gw
    from agent3.cli import serve

    captured: dict[str, object] = {}

    class Stub:
        def __init__(self, **kw: object) -> None:
            captured.clear()
            captured.update(kw)
            self.a2a_auto_approve = False

        def __call__(self, message: object):  # pragma: no cover - dry-run turn is not exercised
            raise AssertionError("dry-run turn not exercised")

    monkeypatch.setattr(gw, "Agent3Processor", Stub)
    for argv, expect in (
        (["--dry-run", "hi"], ("execute", "execute_code", "process_start")),
        (["--dry-run", "hi", "--auto-approve-tools", "off"], ()),
        (["--dry-run", "hi", "--auto-approve-tools", "execute"], ("execute",)),
    ):
        try:
            serve.cmd_gateway(argv)
        except AssertionError:
            pass
        assert captured["auto_approve_tools"] == expect, argv


def test_approval_scope_buttons_and_always_persistence(tmp_path: Path) -> None:
    proc = Agent3Processor(output_dir=tmp_path, security="system")
    key = "qq-main:u1"
    req = PendingApproval("execute", {"command": "systemctl restart x"}, "system service")
    proc._approvals[key] = req
    ch = _FakeChannel()
    msg = _click_msg(req.request_id, "allow_all")
    assert asyncio.run(proc.handle_approval_inbound(ch, msg)) is True
    assert req.approved is True and req.scope == "always"
    assert "始终同意" in ch.sent[-1][1]
    assert "execute" in proc._persistent_auto_approve
    assert (tmp_path / "approval_whitelist.json").is_file()
    # reloaded processor auto-approves the persisted tool without asking
    proc2 = Agent3Processor(output_dir=tmp_path, security="system")
    assert "execute" in proc2._persistent_auto_approve
    assert proc2._tool_is_auto_approved(key, "execute") is True


def test_session_scope_does_not_persist(tmp_path: Path) -> None:
    proc = Agent3Processor(output_dir=tmp_path, security="system")
    key = "qq-main:u1"
    req = PendingApproval("execute_code", {"code": "print(1)"}, "system service")
    proc._approvals[key] = req
    ch = _FakeChannel()
    msg = _click_msg(req.request_id, "allow_tools")
    assert asyncio.run(proc.handle_approval_inbound(ch, msg)) is True
    assert req.approved is True and req.scope == "session"
    assert proc._tool_is_auto_approved(key, "execute_code") is True
    assert "execute_code" not in proc._persistent_auto_approve
    assert not (tmp_path / "approval_whitelist.json").exists()


def test_high_risk_requires_per_action_confirmation(tmp_path: Path) -> None:
    from agent3.channels.approval import build_approval_prompt

    # high-risk prompt: only once/deny, no session/always choices
    req = PendingApproval(
        "execute",
        {"command": "git commit -am x"},
        "high-risk action (git commit): explicit per-action confirmation required",
        tier="high",
    )
    prompt = build_approval_prompt(req, 300)
    assert prompt.title == "🔐 高风险操作需要你确认"
    assert [(c.choice_id, c.label) for c in prompt.choices] == [
        ("approve", "仅本次同意"),
        ("deny", "拒绝"),
    ]
    assert "不提供“本会话/始终同意”" in prompt.body
    from octop_gateway.approval import qq_keyboard

    rows = qq_keyboard(prompt)["content"]["rows"]
    assert [b["id"] for row in rows for b in row["buttons"]] == ["approve", "deny"]

    # even /allow_all text resolves as once and is not remembered
    proc = Agent3Processor(output_dir=tmp_path, security="system")
    key = "qq-main:u1"
    proc._approvals[key] = req
    ch = _FakeChannel()
    assert asyncio.run(proc.handle_approval_inbound(ch, _msg("/allow_all"))) is True
    assert req.approved is True and req.scope == "once"
    assert "不记住" in ch.sent[-1][1]
    assert "execute" not in proc._session_auto_approve.get(key, set())
    assert "execute" not in proc._persistent_auto_approve
    assert not (tmp_path / "approval_whitelist.json").exists()


def test_approved_high_risk_env_skips_cards_for_this_repo(tmp_path: Path, monkeypatch) -> None:
    """AGENT3_APPROVED_HIGH_RISK pre-approves named high-risk details for chat only."""
    monkeypatch.delenv("AGENT3_APPROVED_HIGH_RISK", raising=False)
    proc = Agent3Processor(output_dir=tmp_path, security="system")
    key = "qq-main:u1"
    # default: nothing is pre-approved
    assert (
        proc._make_approver(key)("execute", {"command": "git commit -am x"}, "policy ask") is False
    )

    monkeypatch.setenv("AGENT3_APPROVED_HIGH_RISK", "git commit, git push")
    proc = Agent3Processor(output_dir=tmp_path, security="system")
    approve = proc._make_approver(key)
    assert (
        approve("execute", {"command": "cd /data/agent3 && git commit -am x"}, "policy ask") is True
    )
    assert approve("execute", {"command": "git push origin HEAD"}, "policy ask") is True
    # anything not on the list still asks (no channel here → denied)
    assert approve("execute", {"command": "systemctl restart nginx"}, "policy ask") is False
    assert approve("cron_add", {"schedule": "every 1h", "prompt": "x"}, "policy ask") is False
    # an A2A peer never inherits the chat pre-approval
    a2a = proc._make_approver("a2a:ctx1")
    assert a2a("execute", {"command": "git push origin HEAD"}, "policy ask") is False


def test_high_risk_never_uses_whitelist_and_a2a_is_stricter(tmp_path: Path) -> None:
    proc = Agent3Processor(output_dir=tmp_path, security="system", auto_approve_tools=("execute",))
    key = "qq-main:u1"
    approve = proc._make_approver(key)
    # local-tier whitelisted execute still auto-approves without a chat channel
    assert approve("execute", {"command": "pip install jq"}, "package install") is True
    # high-risk execute / tool calls never skip chat (no channel here → denied)
    for tool, args in (
        ("execute", {"command": "git commit -am x"}),
        ("execute", {"command": "git push origin HEAD"}),
        ("execute", {"command": "systemctl restart nginx"}),
        ("execute_code", {"code": "import os; os.system('git push origin HEAD')"}),
        ("cron_add", {"schedule": "every 1h", "prompt": "x"}),
        ("delegate_task", {"goal": "x"}),
        ("request_restart", {}),
        ("write_file", {"file_path": "/data/agent3/agent3-gateway.env", "content": "X=1"}),
    ):
        assert approve(tool, args, "policy ask") is False, (tool, args)

    # A2A --a2a-yes covers safe/local asks only; high-risk is denied even with it on
    proc.a2a_auto_approve = True
    a2a_approve = proc._make_approver("a2a:ctx1")
    assert a2a_approve("execute", {"command": "pip install jq"}, "package install") is True
    for tool, args in (
        ("execute", {"command": "git commit -am x"}),
        ("execute", {"command": "systemctl restart nginx"}),
        ("cron_add", {"schedule": "every 1h", "prompt": "x"}),
        ("delegate_task", {"goal": "x"}),
        ("request_restart", {}),
    ):
        assert a2a_approve(tool, args, "policy ask") is False, (tool, args)
