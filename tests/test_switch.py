"""Kill switch (pause / resume), circuit breaker and the chat control commands.

v0.27.0: one switch file (``$AGENT3_HOME/switch.json``) that the gateway, the cron loop,
the A2A server and the CLI all read — pause without stopping the service, ``/stop`` from
the chat (also aborts the running turn), and an automatic breaker when turns keep failing.
"""

from __future__ import annotations

import asyncio
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from langchain_core.messages import AIMessage

from agent3.channels import control as ctl
from agent3.channels import gateway as gw
from agent3.core import progress as P
from agent3.core import switch
from agent3.core.turn_engine import ABORTED_TURN_NOTICE


@pytest.fixture(autouse=True)
def _own_switch_file(tmp_path: Path, monkeypatch) -> Path:
    path = tmp_path / "switch.json"
    monkeypatch.setenv("AGENT3_SWITCH_FILE", str(path))
    return path


class _Sub:
    def __init__(self, agent: Any) -> None:
        self.agent, self.last_budget = agent, None

    def build(self, ws, memory_context=None, extra_tools=None):  # noqa: ANN001, ANN003, ARG002
        return self.agent


class _OkAgent:
    def invoke(self, payload, cfg=None):  # noqa: ANN001, ANN003, ARG002
        return {"messages": list(payload["messages"]) + [AIMessage(content="done")]}


def _no_fallback(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.delenv("AGENT3_FALLBACK_MODEL", raising=False)
    monkeypatch.setenv("AGENT3_HERMES_CONFIG", str(tmp_path / "no-such-config.yaml"))


# -- the switch itself ---------------------------------------------------------
def test_pause_and_resume_roundtrip() -> None:
    assert switch.paused() is None and switch.state().paused is False
    st = switch.pause(reason="去吃饭", minutes=None, by="chat", now=1000.0)
    assert st.paused and st.reason == "去吃饭" and st.by == "chat" and st.until is None
    assert switch.paused(1001.0) is not None
    assert "⏸ 已暂停" in switch.describe(switch.state(1001.0), 1001.0)
    assert "去吃饭" in switch.describe(switch.state(1001.0), 1001.0)

    assert switch.resume(by="cli") is True
    assert switch.paused() is None
    assert switch.resume() is False  # nothing to resume


def test_timed_pause_auto_resumes() -> None:
    switch.pause(reason="x", minutes=10, by="chat", now=1000.0)
    assert switch.paused(1599.0) is not None  # still paused just before the deadline
    assert switch.paused(1600.0) is None  # auto-resumed exactly at it
    assert switch.state(1600.0).paused is False
    assert "自动恢复" in switch.describe(
        switch.SwitchState(paused=True, since=1000.0, until=1600.0), 1000.0
    )


def test_paused_notice_tells_the_user_how_to_resume() -> None:
    switch.pause(reason="维护", minutes=None, by="cli")
    notice = switch.paused_notice(switch.state())
    assert "⏸ 已暂停" in notice and "/pause off" in notice and "没有执行" in notice


def test_status_text_mentions_the_failure_counter(monkeypatch) -> None:
    monkeypatch.setenv("AGENT3_BREAKER_FAILURES", "3")
    switch.note_failure("boom", now=1000.0)
    text = switch.status_text(1000.0)
    assert "▶ 运行中" in text and "1/3" in text and "boom" in text
    switch.pause(reason="r")
    assert "/pause off" in switch.status_text()


def test_breaker_trips_at_the_threshold(monkeypatch) -> None:
    monkeypatch.setenv("AGENT3_BREAKER_FAILURES", "3")
    assert switch.note_failure("e1", now=1000.0).paused is False
    assert switch.note_failure("e2", now=1010.0).paused is False
    st = switch.note_failure("e3", now=1020.0)
    assert st.paused and st.by == "breaker" and st.until is None
    assert "连续 3 次回合失败" in st.reason and "e3" in st.reason
    assert switch.note_failure("e4", now=1030.0).reason == st.reason  # already paused → no-op


def test_breaker_disabled_with_zero(monkeypatch) -> None:
    monkeypatch.setenv("AGENT3_BREAKER_FAILURES", "0")
    for i in range(20):
        assert switch.note_failure(f"e{i}", now=1000.0 + i).paused is False
    assert switch.state().failures == 20


def test_stale_failure_streak_expires(monkeypatch) -> None:
    monkeypatch.setenv("AGENT3_BREAKER_FAILURES", "2")
    monkeypatch.setenv("AGENT3_BREAKER_WINDOW_SECONDS", "600")
    switch.note_failure("e1", now=1000.0)
    st = switch.note_failure("e2", now=5000.0)  # the streak went stale → counter restarted
    assert st.paused is False and st.failures == 1


def test_success_clears_the_streak(monkeypatch) -> None:
    monkeypatch.setenv("AGENT3_BREAKER_FAILURES", "3")
    switch.note_failure("e1", now=1000.0)
    switch.note_success(now=1001.0)
    assert switch.state().failures == 0 and switch.state().last_error == ""
    switch.note_success()  # no-op, must not rewrite the file
    assert not switch.state().paused


def test_switch_file_is_created_0600(tmp_path: Path) -> None:
    switch.pause(reason="x")
    assert switch.switch_file().stat().st_mode & 0o777 == 0o600


def test_corrupt_switch_file_is_ignored() -> None:
    switch.switch_file().write_text("{not json", encoding="utf-8")
    assert switch.state().paused is False
    switch.switch_file().write_text("[1, 2]", encoding="utf-8")
    assert switch.paused() is None


# -- cooperative abort in the progress middleware --------------------------------
def test_progress_abort_raises_turn_aborted() -> None:
    prog = P.TurnProgress()
    prog.reset(10, 60.0)
    prog.check_stop()  # fine
    prog.request_abort("紧急停止")
    assert prog.aborting()
    with pytest.raises(P.TurnAborted, match="紧急停止"):
        prog.check_stop()
    prog.reset(10, 60.0)  # a new turn clears the flag
    assert not prog.aborting()


def test_progress_deadline_still_works_with_the_abort_flag() -> None:
    prog = P.TurnProgress()
    prog.reset(10, 0.001)
    import time

    time.sleep(0.01)
    with pytest.raises(P.TurnTimeout):
        prog.check_stop()


def test_engine_abort_targets_active_turns_only(tmp_path: Path, monkeypatch) -> None:
    _no_fallback(monkeypatch, tmp_path)
    p = gw.Agent3Processor(model="any-model", output_dir=tmp_path)
    eng = p.engine
    assert eng.abort(None, "nothing running") == 0
    eng._active_turns.add("s:1")  # noqa: SLF001
    eng._active_turns.add("s:2")  # noqa: SLF001
    assert eng.abort("s:1", "stop one") == 1
    assert eng.progress_for("s:1").aborting() and not eng.progress_for("s:2").aborting()
    assert eng.abort(None, "stop all") == 2
    assert eng.progress_for("s:2").aborting()


def test_aborted_turn_replies_with_the_stop_notice(tmp_path: Path, monkeypatch) -> None:
    _no_fallback(monkeypatch, tmp_path)

    class _Aborting:
        def invoke(self, payload, cfg=None):  # noqa: ANN001, ANN003, ARG002
            raise P.TurnAborted("紧急停止")

    p = gw.Agent3Processor(model="any-model", output_dir=tmp_path)
    p._substrate_for = lambda key: _Sub(_Aborting())  # type: ignore[method-assign]
    answer = p._run_turn("s:abort", "do something long")  # noqa: SLF001
    assert answer == ABORTED_TURN_NOTICE
    rows = (tmp_path / "sessions").glob("*/transcript.jsonl")
    assert any(ABORTED_TURN_NOTICE in r.read_text(encoding="utf-8") for r in rows)


def test_failed_turns_trip_the_breaker_through_the_engine(tmp_path: Path, monkeypatch) -> None:
    _no_fallback(monkeypatch, tmp_path)
    monkeypatch.setenv("AGENT3_BREAKER_FAILURES", "2")
    monkeypatch.setenv("AGENT3_BREAKER_WINDOW_SECONDS", "600")

    class _Boom:
        def invoke(self, payload, cfg=None):  # noqa: ANN001, ANN003, ARG002
            raise RuntimeError("model down")

    p = gw.Agent3Processor(model="any-model", output_dir=tmp_path)
    p._substrate_for = lambda key: _Sub(_Boom())  # type: ignore[method-assign]
    assert "本回合失败" in p._run_turn("s:b", "one")  # noqa: SLF001
    assert switch.paused() is None and switch.state().failures == 1
    assert "本回合失败" in p._run_turn("s:b", "two")  # noqa: SLF001
    st = switch.paused()
    assert st is not None and st.by == "breaker" and "连续 2 次" in st.reason


def test_a_successful_turn_resets_the_streak(tmp_path: Path, monkeypatch) -> None:
    _no_fallback(monkeypatch, tmp_path)

    class _Boom:
        def invoke(self, payload, cfg=None):  # noqa: ANN001, ANN003, ARG002
            raise RuntimeError("model down")

    p = gw.Agent3Processor(model="any-model", output_dir=tmp_path)
    p._substrate_for = lambda key: _Sub(_Boom())  # type: ignore[method-assign]
    p._run_turn("s:c", "one")  # noqa: SLF001
    assert switch.state().failures == 1
    p._substrate_for = lambda key: _Sub(_OkAgent())  # type: ignore[method-assign]
    assert p._run_turn("s:other", "two") == "done"  # noqa: SLF001 (fresh session → fresh agent)
    assert switch.state().failures == 0


# -- chat control commands --------------------------------------------------------
@pytest.mark.parametrize(
    ("text", "name", "minutes", "reason"),
    [
        ("/pause", "pause", None, "手动暂停（/pause）"),
        ("/pause 30 去吃饭", "pause", 30.0, "去吃饭"),
        ("/pause 30分钟", "pause", 30.0, "手动暂停（/pause）"),
        ("/pause 5m 维护", "pause", 5.0, "维护"),
        ("/暂停 10 午休", "pause", 10.0, "午休"),
        ("/pause 原因只有中文", "pause", None, "原因只有中文"),
        ("/stop", "stop", None, "紧急停止（/stop）"),
        ("/停止 模型炸了", "stop", None, "模型炸了"),
        ("/unpause", "resume", None, ""),
        ("/恢复", "resume", None, ""),
        ("/STATUS", "status", None, ""),
    ],
)
def test_parse_command(text: str, name: str, minutes: float | None, reason: str) -> None:
    cmd = ctl.parse_command(text)
    assert cmd is not None and cmd.name == name and cmd.minutes == minutes and cmd.reason == reason


@pytest.mark.parametrize(
    "text", ["", "hello", "/pauseful", "pause", "status", "/approve", "我暂停一下"]
)
def test_parse_command_ignores_ordinary_messages(text: str) -> None:
    assert ctl.parse_command(text) is None and not ctl.is_control_command(text)


def test_run_command_pause_and_resume_texts() -> None:
    text = ctl.run_command(ctl.parse_command("/pause 10 午饭"))
    assert "⏸ 已暂停" in text and "午饭" in text and "自动恢复" in text and "/pause off" in text
    assert ctl.parse_command("/resume") is None  # /resume is conversation recall, not unpause

    text = ctl.run_command(ctl.parse_command("/unpause"))
    assert text.startswith("▶ 已恢复")
    assert "本来就没有暂停" in ctl.run_command(ctl.parse_command("/pause off"))


def test_run_command_status_reflects_the_switch() -> None:
    assert "▶ 运行中" in ctl.run_command(ctl.parse_command("/status"))
    switch.pause(reason="r", by="cli")
    assert "/pause off" in ctl.run_command(ctl.parse_command("/status"))


def test_run_command_stop_aborts_running_turns() -> None:
    class Eng:
        def __init__(self) -> None:
            self.calls: list = []

        def abort(self, key=None, reason=""):  # noqa: ANN001, ANN201
            self.calls.append((key, reason))
            return 2

    eng = Eng()
    text = ctl.run_command(ctl.parse_command("/stop 模型炸了"), eng)
    assert switch.paused() is not None and switch.state().by == "chat"
    assert eng.calls == [(None, "模型炸了")]
    assert "⏹ 已紧急停止" in text and "2 个正在运行的回合" in text

    class BadEng:
        def abort(self, *a, **k):  # noqa: ANN002, ANN003
            raise RuntimeError("nope")

    text = ctl.run_command(ctl.parse_command("/stop"), BadEng())
    assert "⏹ 已紧急停止" in text and "当前没有正在运行的回合" in text


# -- gateway wiring ---------------------------------------------------------------
def test_paused_gateway_does_not_run_turns(tmp_path: Path, monkeypatch) -> None:
    from octop_gateway.models import ChannelSubject, InboundMessage, TextContent

    proc = gw.Agent3Processor(model="m", output_dir=tmp_path)
    calls: list = []
    monkeypatch.setattr(proc, "_run_turn", lambda key, text: calls.append(text) or "ok")  # noqa: SLF001
    subj = ChannelSubject(subject_id="u1", chat_type="direct")

    def _msg(text: str) -> Any:
        return InboundMessage(
            channel_id="qq-main",
            channel_type="qq",
            channel_subject=subj,
            content=[TextContent(text=text)],
        )

    async def collect(m: Any) -> list[Any]:
        return [ev async for ev in proc(m)]

    switch.pause(reason="维护", by="cli")
    evs = asyncio.run(collect(_msg("你好")))
    texts = [getattr(ev.content[0], "text", "") for ev in evs if ev.content]
    assert calls == [] and any("⏸ 已暂停" in t and "/pause off" in t for t in texts)

    # /pause off / /unpause is a control command: it works even while paused
    evs = asyncio.run(collect(_msg("/unpause")))
    texts = [getattr(ev.content[0], "text", "") for ev in evs if ev.content]
    assert any("已恢复" in t for t in texts) and switch.paused() is None

    evs = asyncio.run(collect(_msg("你好")))
    assert calls == ["你好"]


def test_control_command_in_handle_message(tmp_path: Path, monkeypatch) -> None:
    from octop_gateway.models import ChannelSubject, InboundMessage, TextContent

    proc = gw.Agent3Processor(model="m", output_dir=tmp_path)
    monkeypatch.setattr(proc, "_run_turn", lambda key, text: "should not run")  # noqa: SLF001
    subj = ChannelSubject(subject_id="u1", chat_type="direct")
    msg = InboundMessage(
        channel_id="qq-main",
        channel_type="qq",
        channel_subject=subj,
        content=[TextContent(text="/pause 15 维护")],
    )

    async def collect(m: Any) -> list[Any]:
        return [ev async for ev in proc(m)]

    evs = asyncio.run(collect(msg))
    texts = [getattr(ev.content[0], "text", "") for ev in evs if ev.content]
    assert any("⏸ 已暂停" in t for t in texts)
    st = switch.paused()
    assert st is not None and st.until and st.by == "chat"


def test_pre_lock_control_handler_claims_the_message(tmp_path: Path, monkeypatch) -> None:
    proc = gw.Agent3Processor(model="m", output_dir=tmp_path)
    pushed: list = []

    class Chan:
        async def push_text(self, target, text):  # noqa: ANN001
            pushed.append(text)

    from octop_gateway.models import ChannelSubject

    msg = SimpleNamespace(
        text="/stop",
        channel_id="qq-main",
        channel_subject=ChannelSubject(subject_id="u1", chat_type="direct"),
        content=[],
    )
    eng_calls: list = []
    monkeypatch.setattr(
        proc.engine, "abort", lambda key=None, reason="": eng_calls.append(reason) or 1
    )  # noqa: SLF001
    handled = asyncio.run(proc.handle_pre_lock_inbound(Chan(), msg))  # noqa: SLF001
    assert handled is True and eng_calls and switch.paused() is not None
    assert any("⏹ 已紧急停止" in t for t in pushed)

    # an ordinary message is not claimed
    assert (
        asyncio.run(
            proc.handle_pre_lock_inbound(
                Chan(),
                SimpleNamespace(
                    text="hello", channel_id="qq-main", channel_subject=None, content=[]
                ),
            )
        )
        is False
    )  # noqa: SLF001


def test_pre_lock_control_handler_needs_a_subject(tmp_path: Path, monkeypatch) -> None:
    proc = gw.Agent3Processor(model="m", output_dir=tmp_path)

    class Chan:
        async def push_text(self, target, text):  # noqa: ANN001
            raise AssertionError("must not push without a subject")

    msg = SimpleNamespace(text="/status", channel_id="qq-main", channel_subject=None, content=[])
    assert asyncio.run(proc.handle_control_inbound(Chan(), msg)) is False  # noqa: SLF001


def test_cron_loop_skips_due_jobs_while_paused(tmp_path: Path, monkeypatch) -> None:
    from agent3.tools.cron import CronJob

    proc = gw.Agent3Processor(model="m", output_dir=tmp_path)
    job = CronJob(
        id="j1",
        schedule="every 1m",
        prompt="p",
        session_key="k",
        channel_id="c",
        subject={"subject_id": "u"},
    )
    marks: list = []
    fired: list = []

    class Store:
        def refresh(self):  # noqa: ANN201
            return None

        def list(self):  # noqa: ANN201
            return [job]

        def due(self):  # noqa: ANN201
            return [job]

        def mark_run(self, j):  # noqa: ANN001
            marks.append(j.id)

    proc.cron_store = Store()
    monkeypatch.setattr(gw, "_run_cron_job", lambda p, m, j: fired.append(j.id) or asyncio.sleep(0))  # noqa: SLF001
    switch.pause(reason="维护", by="cli")

    async def go() -> None:
        task = asyncio.create_task(gw._cron_loop(proc, None, tick=0.01))  # noqa: SLF001
        await asyncio.sleep(0.05)
        task.cancel()
        try:
            await task
        except asyncio.CancelledError:
            pass

    asyncio.run(go())
    assert marks and fired == []  # marked so a resume does not fire a burst

    switch.resume()
    marks.clear()
    asyncio.run(go())
    assert marks and fired  # fires again once resumed


def test_a2a_rejects_tasks_while_paused(tmp_path: Path, monkeypatch) -> None:
    from agent3.channels import a2a

    proc = gw.Agent3Processor(model="m", output_dir=tmp_path)
    monkeypatch.setattr(proc, "_run_turn", lambda key, text: "should not run")  # noqa: SLF001
    server = SimpleNamespace(processor=proc, tasks={})
    handler = SimpleNamespace(server=server)
    switch.pause(reason="维护", by="cli")
    out = a2a.A2AHandler._send_message(
        handler, {"message": {"messageId": "m1", "parts": [{"kind": "text", "text": "hi"}]}}
    )  # type: ignore[arg-type]  # noqa: SLF001
    task = out["task"]
    assert task["status"]["state"] == a2a.STATE_FAILED
    assert "⏸ 已暂停" in task["status"]["message"]["parts"][0]["text"]


# -- CLI -------------------------------------------------------------------------
def test_cli_pause_and_resume(capsys) -> None:
    from agent3.cli import serve

    assert serve.cmd_pause(["-m", "20", "-r", "维护"]) == 0
    out = capsys.readouterr().out
    assert "⏸ 已暂停" in out and "维护" in out and "agent3 resume" in out
    assert switch.paused() is not None and switch.state().by == "cli"

    assert serve.cmd_resume(["--status"]) == 0
    assert "⏸ 已暂停" in capsys.readouterr().out

    assert serve.cmd_resume([]) == 0
    assert "已恢复" in capsys.readouterr().out and switch.paused() is None
    assert serve.cmd_resume([]) == 0
    assert "本来就没有暂停" in capsys.readouterr().out


def test_cli_exposes_pause_and_resume() -> None:
    from agent3.cli import _COMMANDS

    assert "pause" in _COMMANDS and "resume" in _COMMANDS
