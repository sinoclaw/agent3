"""Deferred self-restart: the gateway restarts only *after* the reply has been delivered."""

from __future__ import annotations

import asyncio
from pathlib import Path

import pytest

from agent3.channels.gateway import Agent3Processor
from agent3.infra import restart


def _msg(text: str = "hi", subject: str = "u1"):
    from octop_gateway.models import ChannelSubject, InboundMessage, TextContent

    return InboundMessage(
        channel_id="qq-main",
        channel_type="qq",
        channel_subject=ChannelSubject(subject_id=subject, chat_type="direct"),
        content=[TextContent(text=text)],
    )


@pytest.fixture(autouse=True)
def _clean_queue():
    restart.cancel_restart()
    yield
    restart.cancel_restart()


def test_request_restart_is_only_queued_until_flushed() -> None:
    assert restart.pending_restart() is None
    out = restart.request_restart("after the commit")
    assert "已排队" in out
    pending = restart.pending_restart()
    assert pending and pending["reason"] == "after the commit"
    # a second request does not stack a second restart
    assert "已经在队列里" in restart.request_restart("again")

    spawned: list[list[str]] = []
    assert restart.flush_pending_restart(spawn=spawned.append) is True
    assert restart.pending_restart() is None
    assert restart.flush_pending_restart(spawn=spawned.append) is False  # nothing left to do
    assert len(spawned) == 1
    cmd = " ".join(spawned[0])
    assert "restart" in cmd and restart.restart_unit() in cmd


def test_restart_command_uses_a_detached_unit_when_systemd_run_exists(monkeypatch) -> None:
    monkeypatch.setattr(restart, "systemd_run_available", lambda: True)
    monkeypatch.setenv("AGENT3_RESTART_UNIT", "agent3-gateway")
    monkeypatch.setenv("AGENT3_RESTART_DELAY", "2")
    cmd = restart.restart_command()
    assert cmd[0] == "systemd-run" and "--on-active=2" in cmd
    assert cmd[-3:] == ["/bin/systemctl", "restart", "agent3-gateway"]
    assert any(arg.startswith("--unit=agent3-gateway-restart-") for arg in cmd)

    # no systemd-run (dev box / tests): fall back to a detached shell
    monkeypatch.setattr(restart, "systemd_run_available", lambda: False)
    cmd = restart.restart_command()
    assert cmd[:2] == ["/bin/sh", "-c"] and "systemctl restart agent3-gateway" in cmd[2]
    assert cmd[2].startswith("sleep 2;")


def test_restart_delay_and_dry_run(monkeypatch) -> None:
    monkeypatch.setenv("AGENT3_RESTART_DELAY", "nonsense")
    assert restart.restart_delay() == restart.DEFAULT_DELAY
    monkeypatch.setenv("AGENT3_RESTART_DELAY", "-3")
    assert restart.restart_delay() == 0.0
    monkeypatch.setenv("AGENT3_RESTART_DRY", "1")
    restart.request_restart("dry")
    assert restart.flush_pending_restart() is True  # logged, not spawned
    assert restart.pending_restart() is None


def test_gateway_restart_fires_after_the_reply_is_delivered(tmp_path: Path, monkeypatch) -> None:
    """The turn requests a restart; the spawn happens only when the stream is closed."""
    proc = Agent3Processor(output_dir=tmp_path)
    monkeypatch.setattr(
        proc, "_run_turn", lambda key, text: (restart.request_restart("turn"), "做完了")[1]
    )
    spawned: list[list[str]] = []
    monkeypatch.setattr(restart, "_spawn", lambda cmd: spawned.append(cmd))

    async def run() -> tuple[list[str], bool]:
        """Mimic the channel: read until COMPLETED, then close the stream."""
        from octop_gateway.models import MessageEventType

        stream = proc(_msg("重启一下"))
        texts: list[str] = []
        while True:
            event = await stream.__anext__()
            texts += [getattr(p, "text", "") for p in (event.content or [])]
            if event.type == MessageEventType.COMPLETED:
                break
        # the reply is out, but the restart is deliberately NOT spawned yet
        assert spawned == [] and restart.pending_restart() is not None
        await stream.aclose()
        return texts, True

    texts, ok = asyncio.run(run())
    assert ok and any("做完了" in t for t in texts)
    assert len(spawned) == 1 and "agent3-gateway" in " ".join(spawned[0])
    assert restart.pending_restart() is None


def test_gateway_without_request_never_spawns(tmp_path: Path, monkeypatch) -> None:
    proc = Agent3Processor(output_dir=tmp_path)
    monkeypatch.setattr(proc, "_run_turn", lambda key, text: "不用重启")
    spawned: list[list[str]] = []
    monkeypatch.setattr(restart, "_spawn", lambda cmd: spawned.append(cmd))

    async def run() -> None:
        stream = proc(_msg("看看日志"))
        _ = [ev async for ev in stream]
        await stream.aclose()

    asyncio.run(run())
    assert spawned == []


def test_request_restart_tool_queues_a_restart() -> None:
    tools = restart.make_restart_tools()
    assert tools and tools[0].name == "request_restart"
    out = tools[0].invoke({"reason": "v0.23.0"})
    assert "已排队" in out and (restart.pending_restart() or {}).get("reason") == "v0.23.0"


def test_gateway_processor_exposes_the_restart_tool(tmp_path: Path) -> None:
    proc = Agent3Processor(output_dir=tmp_path)
    names = [getattr(t, "name", "") for t in proc._extra_tools("qq-main:u1")]
    assert "request_restart" in names


def test_chat_restart_command_is_recognised_and_deferred(monkeypatch) -> None:
    from agent3.channels import control as ctl

    assert ctl.parse_command("/restart") == ctl.ControlCommand("restart", reason="用户请求重启（/restart）")
    assert ctl.parse_command("/重启").name == "restart"
    assert ctl.is_control_command("/restart")

    class Idle:
        def any_active(self):
            return False

    out = ctl.run_command(ctl.parse_command("/restart"), Idle())
    assert "已排队" in out
    assert restart.pending_restart() is not None

    class Busy:
        def any_active(self):
            return True

    restart.cancel_restart()
    busy_out = ctl.run_command(ctl.parse_command("/restart"), Busy())
    assert "还有回合在运行" in busy_out and restart.pending_restart() is None


def test_pre_lock_restart_pushes_reply_then_flushes(tmp_path: Path, monkeypatch) -> None:
    from types import SimpleNamespace

    from octop_gateway.models import ChannelSubject

    from agent3.channels import control as ctl

    monkeypatch.setenv("AGENT3_RESTART_DRY", "1")
    proc = Agent3Processor(output_dir=tmp_path, security="off")
    sent: list[str] = []

    class Chan:
        async def push_text(self, subject, text):  # noqa: ANN001, ARG002
            sent.append(text)

    subject = ChannelSubject(subject_id="u1", chat_type="direct")
    msg = SimpleNamespace(text="/restart", channel_id="qq-main", channel_subject=subject, content=[])
    assert ctl.parse_command(msg.text).name == "restart"
    assert asyncio.run(proc.handle_control_inbound(Chan(), msg)) is True  # noqa: SLF001
    assert sent and "已排队" in sent[0]
    assert restart.pending_restart() is None  # flushed right after the reply was pushed
