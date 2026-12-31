"""Admission control: pairing store, CLI, and the gateway pre-lock gate."""

from __future__ import annotations

import asyncio
import json
import stat
from pathlib import Path

import pytest

from agent3.channels import pairing as P
from agent3.channels.gateway import Agent3Processor


def _direct_msg(
    text: str, subject_id: str = "STRANGER1", channel_id: str = "qq-main", chat_type: str = "direct"
):
    from octop_gateway.models import ChannelSubject, InboundMessage, TextContent

    return InboundMessage(
        channel_id=channel_id,
        channel_type="fake",
        channel_subject=ChannelSubject(
            subject_id=subject_id, display_name="陌生人", chat_type=chat_type
        ),
        content=[TextContent(text=text)],
    )


class _Ch:
    def __init__(self) -> None:
        self.sent: list[str] = []

    async def push_text(self, subject, text) -> None:
        self.sent.append(text)


def test_store_pairing_lifecycle_and_permissions(tmp_path: Path) -> None:
    store = P.PairingStore(tmp_path / P.PAIRING_FILE)
    assert store.is_paired("qq-main", "S1") is False
    code = store.pending_code("qq-main", "S1", display_name="陌生人")
    assert len(P.normalize_code(code)) == P.CODE_LEN and "-" in code
    # file mode 0600 and no pending duplicate on repeated requests
    mode = stat.S_IMODE((tmp_path / P.PAIRING_FILE).stat().st_mode)
    assert mode == 0o600
    assert store.pending_code("qq-main", "S1", display_name="陌生人") == code
    assert list(store.list_pending()) == [code]

    assert store.approve("WRONG-CODE") is None
    res = store.approve(code.lower().replace("-", " "))
    assert res and res["identity"] == "qq-main:S1" and res["display_name"] == "陌生人"
    assert store.is_paired("qq-main", "S1") is True
    assert store.approve(code) is None  # already used
    assert store.list_pending() == {}
    # different subject on the same subject_id but another channel stays unpaired
    assert store.is_paired("tg-main", "S1") is False

    # expiry: a stale pending code cannot be approved and is pruned
    t0 = 1_000_000.0
    stale = store.pending_code("qq-main", "S2", now=t0)
    assert store.approve(stale, now=t0 + store.ttl + 1) is None
    assert store.list_pending(now=t0 + store.ttl + 2) == {}
    # expired entry removed, approved by string identity
    res2 = store.add("qq-main:S3", display_name="作者", note="owner")
    assert res2["identity"] == "qq-main:S3" and store.is_paired("qq-main", "S3")
    assert store.revoke("S3") == ["qq-main:S3"] and not store.is_paired("qq-main", "S3")
    assert store.revoke("qq-main:nope") == []


def test_store_bad_input_and_fail_closed(tmp_path: Path, monkeypatch) -> None:
    store = P.PairingStore(tmp_path / P.PAIRING_FILE)
    with pytest.raises(ValueError):
        P.parse_identity("no-colon")
    with pytest.raises(ValueError):
        store.add("no-colon")
    path = tmp_path / P.PAIRING_FILE
    path.write_text("{not json", encoding="utf-8")
    assert store.is_paired("qq-main", "S1") is False  # corrupt ⇒ fail closed
    # env allow-list (exact and wildcard subject) is honoured below the file check
    monkeypatch.setenv("AGENT3_PAIRING_ALLOW", "qq-main:S9,tg-main:S8,*:STAR")
    allow = P.PairingStore(tmp_path / "other.json")
    assert allow.is_paired("qq-main", "S9") and allow.is_paired("tg-main", "S8")
    assert allow.is_paired("any", "STAR") and not allow.is_paired("qq-main", "S1")


def test_gateway_blocks_unpaired_and_approval_unblocks(tmp_path: Path) -> None:
    p = Agent3Processor(model="m", output_dir=tmp_path, pairing=True)
    ch = _Ch()
    msg = _direct_msg("secret request text")

    assert asyncio.run(p.handle_pre_lock_inbound(ch, msg)) is True
    assert ch.sent and "还没有获得授权" in ch.sent[-1] and "agent3 pairing approve" in ch.sent[-1]
    code = next(iter(p.pairing_store.list_pending()))
    assert code in ch.sent[-1]
    # no session dir / history / ledger was created for the blocked message
    assert not (tmp_path / "sessions").exists() or not any((tmp_path / "sessions").iterdir())
    raw = (tmp_path / P.PAIRING_FILE).read_text(encoding="utf-8")
    assert "secret request text" not in raw

    # CLI-side approval (a separate PairingStore instance) takes effect immediately
    approved = P.PairingStore(tmp_path / P.PAIRING_FILE).approve(code)
    assert approved and approved["subject_id"] == "STRANGER1"
    assert p._pairing_deny(msg) is None  # type: ignore[attr-defined]
    assert asyncio.run(p.handle_pre_lock_inbound(ch, msg)) is False

    # the paired user now gets normal commands through pre-lock
    n = len(ch.sent)
    assert asyncio.run(p.handle_pre_lock_inbound(ch, _direct_msg("/usage"))) is True
    assert "本会话用量" in ch.sent[-1] and len(ch.sent) == n + 1


def test_gateway_unpaired_cannot_use_commands_groups_or_run_turns(tmp_path: Path) -> None:
    p = Agent3Processor(model="m", output_dir=tmp_path, pairing=True)
    ch = _Ch()
    for cmd in ("/stop", "/usage", "/model deepseek-chat"):
        assert asyncio.run(p.handle_pre_lock_inbound(ch, _direct_msg(cmd))) is True
        assert "还没有获得授权" in ch.sent[-1] and "本会话用量" not in ch.sent[-1]
    assert p.engine.model_for("qq-main:STRANGER1") != "deepseek-chat"

    # group chat never gets a self-service code
    ch2 = _Ch()
    before = p.pairing_store.list_pending()
    gmsg = _direct_msg("hi", subject_id="GROUP1", chat_type="group")
    assert asyncio.run(p.handle_pre_lock_inbound(ch2, gmsg)) is True
    assert "还没有获得授权" in ch2.sent[-1] and "配对码" not in ch2.sent[-1]
    assert "pairing add" in ch2.sent[-1]
    assert p.pairing_store.list_pending() == before
    assert all(e.get("subject_id") != "GROUP1" for e in before.values())

    # direct processor path also blocks without running a turn
    def boom(k, t):
        raise AssertionError("turn must not run for an unpaired chat")

    p._run_turn = boom  # type: ignore[method-assign]

    async def collect():
        return [ev async for ev in p(_direct_msg("ordinary text"))]

    events = asyncio.run(collect())
    texts = [
        str(getattr(part, "text", ""))
        for ev in events
        for part in (getattr(ev, "content", []) or [])
    ]
    assert any("还没有获得授权" in t for t in texts) and events[-1].type.value == "completed"


def test_gateway_pairing_exempts_dryrun_and_honours_no_pairing(tmp_path: Path) -> None:
    from agent3.channels.gateway import make_dry_run_message

    p = Agent3Processor(model="m", output_dir=tmp_path, pairing=True)
    ch = _Ch()
    assert asyncio.run(p.handle_pre_lock_inbound(ch, make_dry_run_message("/usage"))) is True
    assert "本会话用量" in ch.sent[-1]  # dryrun simulation is never paired-blocked

    p2 = Agent3Processor(model="m", output_dir=tmp_path, pairing=False)
    assert p2.pairing_store is None
    assert asyncio.run(p2.handle_pre_lock_inbound(_Ch(), _direct_msg("hi"))) is False
    # corrupt store fails closed in the gateway too
    (tmp_path / P.PAIRING_FILE).write_text("garbage", encoding="utf-8")
    p3 = Agent3Processor(model="m", output_dir=tmp_path, pairing=True)
    ch3 = _Ch()
    assert asyncio.run(p3.handle_pre_lock_inbound(ch3, _direct_msg("hi"))) is True
    assert "还没有获得授权" in ch3.sent[-1]


def test_cli_pairing_roundtrip(tmp_path: Path, capsys) -> None:
    from agent3.cli.pairing import cmd_pairing

    out = str(tmp_path)
    assert cmd_pairing(["--output", out, "list"]) == 0
    assert "(none)" in capsys.readouterr().out

    # create a pending code as the gateway would, then approve via CLI
    store = P.PairingStore(tmp_path / P.PAIRING_FILE)
    code = store.pending_code("qq-main", "S1", display_name="陌生人")
    assert cmd_pairing(["--output", out, "approve", code]) == 0
    assert "已授权" in capsys.readouterr().out
    assert cmd_pairing(["--output", out, "approve", code]) == 1
    assert cmd_pairing(["--output", out, "list"]) == 0
    listed = capsys.readouterr().out
    assert "qq-main:S1" in listed and "陌生人" in listed
    assert cmd_pairing(["--output", out, "add", "qq-main:S2", "--note", "owner"]) == 0
    assert "已加入白名单" in capsys.readouterr().out
    assert cmd_pairing(["--output", out, "revoke", "S2"]) == 0
    assert cmd_pairing(["--output", out, "revoke", "S2"]) == 1
    assert cmd_pairing(["--output", out, "add", "bad"]) == 2
    capsys.readouterr()
    assert cmd_pairing(["--output", out, "list", "--json"]) == 0
    data = json.loads(capsys.readouterr().out)
    assert "qq-main:S1" in data["paired"]
    assert stat.S_IMODE((tmp_path / P.PAIRING_FILE).stat().st_mode) == 0o600
