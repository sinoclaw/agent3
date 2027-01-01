"""Live turn feedback: progress heartbeats, mid-run steering, lifecycle notices."""

from __future__ import annotations

import asyncio
import logging
import time
from pathlib import Path
from types import SimpleNamespace

from agent3.channels import notices
from agent3.core import progress as P
from agent3.core import steering as ST


# -- progress ---------------------------------------------------------------
def test_progress_snapshot_format_and_env(monkeypatch) -> None:
    monkeypatch.delenv("AGENT3_HEARTBEAT_SECONDS", raising=False)
    assert P.heartbeat_seconds() == 180.0
    monkeypatch.delenv("AGENT3_ACK_SECONDS", raising=False)
    assert P.early_ack_seconds() == 0.0
    monkeypatch.setenv("AGENT3_ACK_SECONDS", "3")
    assert P.early_ack_seconds() == 3.0
    monkeypatch.setenv("AGENT3_HEARTBEAT_SECONDS", "0")
    assert P.heartbeat_seconds() == 0.0
    monkeypatch.setenv("AGENT3_HEARTBEAT_SECONDS", "nope")
    assert P.heartbeat_seconds() == 180.0
    monkeypatch.setenv("AGENT3_HEARTBEAT_SECONDS", "42")
    assert P.heartbeat_seconds() == 42.0

    tp = P.TurnProgress()
    tp.reset(90)
    tp.on_api_call(12, 90)
    snap = tp.snapshot()
    assert snap["iteration"] == 12 and snap["max_turns"] == 90
    assert snap["activity"] == "starting API call #12"
    hb = P.format_heartbeat(snap)
    assert (
        hb.startswith("⏳ 正在处理——1 分钟")
        and "第 12/90 次模型调用" in hb
        and "starting API call #12" in hb
    )
    red = P.format_redirect(snap)
    assert red.startswith("↪ 已重定向当前运行（第 12/90 次模型调用，正在 starting API call #12）")
    tp.on_tool_start("execute_code")
    assert tp.snapshot()["activity"] == "running: execute_code"
    tp.on_tool_end("execute_code")
    assert tp.snapshot()["activity"] == "finished: execute_code"
    # minutes follow elapsed
    tp._started = time.time() - 190
    assert "3 分钟" in P.format_heartbeat(tp.snapshot())


def test_progress_middleware_updates_model_and_tool_activity() -> None:
    tp = P.TurnProgress()
    budget = SimpleNamespace(used=4, max_turns=90)

    class Req:
        def __init__(self, **kw) -> None:
            self.__dict__.update(kw)

        def override(self, **kw):
            return Req(**{**self.__dict__, **kw})

    mw = P.make_progress_middleware(tp, budget)
    seen: list[str] = []

    def handler(req):
        seen.append(tp.snapshot()["activity"])
        return "resp"

    assert mw.wrap_model_call(Req(messages=[]), handler) == "resp"
    assert seen == ["starting API call #4"]
    assert tp.snapshot()["iteration"] == 4

    def tool_handler(req):
        seen.append(tp.snapshot()["activity"])
        return "tool-result"

    assert mw.wrap_tool_call(Req(tool_call={"name": "execute_code"}), tool_handler) == "tool-result"
    assert seen[-1] == "running: execute_code"
    assert tp.snapshot()["activity"] == "finished: execute_code"

    # tool detail makes heartbeats say what is actually running
    seen.clear()
    mw.wrap_tool_call(
        Req(
            tool_call={
                "name": "execute",
                "args": {"command": "cd /data/agent3 && pytest -q tests/test_cli.py"},
            }
        ),
        tool_handler,
    )
    assert seen[-1] == "running: execute — cd /data/agent3 && pytest -q tests/test_cli.py"
    tp.on_tool_start("read_file", "src/agent3/core/progress.py")
    assert "progress.py" in P.format_heartbeat(tp.snapshot())


# -- steering ---------------------------------------------------------------
def test_steering_queue_roundtrip() -> None:
    q = ST.SteeringQueue()
    q.push("  ")
    assert q.pending_count() == 0 and q.drain() == []
    q.push("use plan B")
    q.push("and skip deploy")
    assert q.pending_count() == 2
    assert q.drain() == ["use plan B", "and skip deploy"]
    assert q.pending_count() == 0
    assert q.take_consumed() == ["use plan B", "and skip deploy"]
    assert q.take_consumed() == []
    q.push("late")
    assert q.take_pending() == ["late"]
    assert q.take_consumed() == []
    q.push("x")
    q.clear()
    assert q.pending_count() == 0


def test_steering_middleware_injects_human_message() -> None:
    q = ST.SteeringQueue()
    q.push("改成只跑单元测试")

    class Req:
        def __init__(self, messages) -> None:
            self.messages = messages

        def override(self, **kw):
            return Req(kw["messages"])

    mw = ST.make_steering_middleware(q)
    seen: list[list] = []

    def handler(req):
        seen.append(list(req.messages))
        return "ok"

    out = mw.wrap_model_call(Req([]), handler)
    assert out == "ok"
    assert len(seen[0]) == 1
    text = str(seen[0][0].content)
    assert "mid-run correction" in text and "改成只跑单元测试" in text
    assert q.pending_count() == 0 and q.take_consumed() == ["改成只跑单元测试"]
    # nothing pending → request untouched
    mw.wrap_model_call(Req([]), lambda req: seen.append(list(req.messages)) or "ok")
    assert seen[-1] == []


def test_substrate_wires_progress_and_steering_middleware(tmp_path: Path, monkeypatch) -> None:
    from agent3.core import substrate as S

    cap: dict = {}
    monkeypatch.setattr(S, "build_agent", lambda **kw: cap.update(kw) or "A")
    tp, q = P.TurnProgress(), ST.SteeringQueue()
    S.DeepAgentsSubstrate(
        model="x",
        security="off",
        web=False,
        browser=False,
        vision=False,
        tts=False,
        imagegen=False,
        a2a_client=False,
        mcp_servers=False,
        cognition=False,
        worldgraph=False,
        workflow=False,
        progress=tp,
        steering=q,
    ).build(tmp_path / "ws")
    names = [type(m).__name__ for m in cap["middleware"]]
    assert (
        "BudgetMiddleware" in names
        and "ProgressMiddleware" in names
        and "SteeringMiddleware" in names
    )
    assert (
        names.index("BudgetMiddleware")
        < names.index("ProgressMiddleware")
        < names.index("SteeringMiddleware")
    )


# -- turn engine integration -------------------------------------------------
class _FakeAgent:
    def __init__(self, fn):
        self.fn = fn
        self.calls: list[list] = []

    def invoke(self, payload, cfg=None):
        from langchain_core.messages import AIMessage

        msgs = list(payload["messages"])
        self.calls.append(msgs)
        out = self.fn(msgs)
        if out is not None:
            return {"messages": [*msgs, AIMessage(content=out)]}
        return {"messages": [*msgs, AIMessage(content="done")]}


class _Sub:
    def __init__(self, agent):
        self.agent = agent

    def build(self, ws, memory_context=None, extra_tools=None):
        return self.agent


def _engine(tmp_path: Path, agent):
    from agent3.core.turn_engine import TurnEngine

    sub = _Sub(agent)
    eng = TurnEngine(model="m", output_dir=tmp_path / "runs", substrate_factory=lambda key: sub)
    return eng


def test_turn_engine_steer_active_and_followup(tmp_path: Path) -> None:
    """A correction arriving after the last model call triggers a follow-up invoke (not lost)."""
    engine = None
    seen_active: list[bool] = []

    def fn(msgs):
        if len(msgs) == 1:
            seen_active.append(engine.is_active("s:1"))
            assert engine.steer("s:1", "改成只跑单元测试") is True
            return "first answer"
        return "second answer"

    agent = _FakeAgent(fn)
    engine = _engine(tmp_path, agent)
    out = engine.run_turn("s:1", "hi")
    assert out == "second answer"
    assert seen_active == [True]
    assert len(agent.calls) == 2
    assert "改成只跑单元测试" in str(agent.calls[1][-1].content)
    # after the turn: idle, queue clean
    assert engine.is_active("s:1") is False
    assert engine.steer("s:1", "too late") is False
    assert engine.steering_for("s:1").pending_count() == 0


def test_turn_engine_inserts_middleware_consumed_correction_into_history(tmp_path: Path) -> None:
    engine = None

    def fn(msgs):
        # simulate the steering middleware draining the queue during a model call
        notes = engine.steering_for("s:1").drain()
        assert notes == ["换方案 B"]
        return "adjusted"

    agent = _FakeAgent(fn)
    engine = _engine(tmp_path, agent)
    engine.steering_for("s:1").push("换方案 B")
    # mark the session active so the queue is consumed in this turn (steer would be enough too)
    out = engine._run_turn_locked("s:1", "hi")
    assert out == "adjusted"
    hist = engine.histories["s:1"]
    contents = [str(getattr(m, "content", "")) for m in hist]
    assert any("换方案 B" in c for c in contents) and contents[-1] == "adjusted"


# -- gateway: steering ack + heartbeat ---------------------------------------
def _fake_channel():
    class Ch:
        def __init__(self) -> None:
            self.sent: list[tuple[str, str]] = []

        async def push_text(self, subject, text) -> None:
            self.sent.append((str(getattr(subject, "subject_id", "")), text))

    return Ch()


def test_gateway_steering_inbound_acks_and_queues(tmp_path: Path) -> None:
    from agent3.channels.gateway import Agent3Processor, make_dry_run_message

    p = Agent3Processor(model="deepseek-flash", output_dir=tmp_path)
    p.engine.progress_for("dryrun:dryrun-user").on_api_call(4, 90)
    key = "dryrun:dryrun-user"
    msg = make_dry_run_message("改用方案 B")
    ch = _fake_channel()

    async def go() -> tuple[bool, bool]:
        idle = await p.handle_steering_inbound(ch, msg)
        p.engine._active_turns.add(key)
        busy = await p.handle_pre_lock_inbound(ch, msg)
        return idle, busy

    idle, busy = asyncio.run(go())
    assert idle is False and busy is True
    assert p.engine.steering_for(key).pending_count() == 1
    assert ch.sent and "↪ 已重定向当前运行" in ch.sent[-1][1]
    assert "第 4/90 次模型调用" in ch.sent[-1][1]


def test_gateway_heartbeat_during_slow_turn(tmp_path: Path, monkeypatch) -> None:
    from agent3.channels.gateway import Agent3Processor, make_dry_run_message

    monkeypatch.setenv("AGENT3_HEARTBEAT_SECONDS", "0.05")
    p = Agent3Processor(model="deepseek-flash", output_dir=tmp_path)
    key = "dryrun:dryrun-user"
    ch = _fake_channel()
    p.manager = SimpleNamespace(get_channel=lambda channel_id: ch)
    p.engine.progress_for(key).on_api_call(7, 90)

    def slow_turn(k, text):
        time.sleep(0.28)
        return f"reply:{text}"

    monkeypatch.setattr(p, "_run_turn", slow_turn)

    async def go():
        return [ev async for ev in p(make_dry_run_message("hi"))]

    events = asyncio.run(go())
    texts = [
        str(getattr(part, "text", ""))
        for ev in events
        for part in (getattr(ev, "content", []) or [])
    ]
    assert any(
        t == "reply:hi" for t in texts
    )  # heartbeats are pushed separately, not part of the answer stream
    assert ch.sent and "⏳ 正在处理——" in ch.sent[0][1]
    assert "第 7/90 次模型调用" in ch.sent[0][1]


def test_gateway_pushes_idle_warning_once(tmp_path: Path, monkeypatch) -> None:
    """Hermes parity: gateway_timeout_warning — notify-only, once per turn."""
    from agent3.channels.gateway import Agent3Processor, make_dry_run_message

    monkeypatch.setenv("AGENT3_HEARTBEAT_SECONDS", "0.05")
    monkeypatch.setenv("AGENT3_TURN_TIMEOUT_WARNING_SECONDS", "60")
    p = Agent3Processor(model="deepseek-flash", output_dir=tmp_path)
    key = "dryrun:dryrun-user"
    ch = _fake_channel()
    p.manager = SimpleNamespace(get_channel=lambda channel_id: ch)
    tp = p.engine.progress_for(key)
    tp.reset(90, 1800, 60)  # timeout / warning thresholds, as _exec_turn would
    tp.on_api_call(7, 90)

    def slow_turn(k, text):
        for _ in range(6):
            time.sleep(0.05)
            tp._last_activity = time.time() - 120  # stalled: no boundary for 2 minutes
        return f"reply:{text}"

    monkeypatch.setattr(p, "_run_turn", slow_turn)

    async def go():
        return [ev async for ev in p(make_dry_run_message("hi"))]

    events = asyncio.run(go())
    texts = [
        str(getattr(part, "text", ""))
        for ev in events
        for part in (getattr(ev, "content", []) or [])
    ]
    assert any(t == "reply:hi" for t in texts)  # the warning never aborts the turn
    warns = [t for _, t in ch.sent if "没有进展" in t]
    assert len(warns) == 1
    assert warns[0].startswith("⏳ 本回合已经 2 分钟没有进展") and "/stop" in warns[0]


# -- lifecycle notices --------------------------------------------------------
def test_notices_registry_marker_and_broadcast(tmp_path: Path) -> None:
    now = time.time()
    notices.record_chat(
        tmp_path, "qq-main", {"subject_id": "u1", "metadata": {"k": 1}}, "qq-main:u1", now=now - 10
    )
    notices.record_chat(tmp_path, "qq-main", {"subject_id": "u2"}, "qq-main:u2", now=now)
    notices.record_chat(
        tmp_path,
        "qq-main",
        {"subject_id": "old"},
        "qq-main:old",
        now=now - notices.RECENT_MAX_AGE_S - 1,
    )
    rows = notices.recent_chats(tmp_path, now=now)
    assert [r["subject"]["subject_id"] for r in rows] == ["u2", "u1"]
    assert notices.read_restart_marker(tmp_path) == []

    class Ch:
        def __init__(self) -> None:
            self.sent: list[str] = []

        async def push_text(self, subject, text) -> None:
            self.sent.append(f"{subject.subject_id}:{text}")

    ch = Ch()
    manager = SimpleNamespace(get_channel=lambda cid: ch)

    async def go() -> tuple[int, int, list]:
        first = await notices.send_online_notice(tmp_path, manager)  # no marker yet
        sent = await notices.send_shutdown_notice(tmp_path, manager)
        online = await notices.send_online_notice(tmp_path, manager)
        return first, sent, online

    first, sent, online = asyncio.run(go())
    assert first == 0 and sent == 2 and online == 2
    assert notices.read_restart_marker(tmp_path) == []
    texts = ch.sent
    assert sum("正在重启" in t for t in texts) == 2
    assert sum("已重新上线" in t for t in texts) == 2


def test_weixin_stale_token_lifecycle_notice_has_no_traceback(tmp_path: Path, caplog) -> None:
    class WeixinAPIError(Exception):
        def __init__(self) -> None:
            self.ret = -2
            self.errmsg = "prepare failed"
            super().__init__("WeChat API error: ret=-2, errmsg=prepare failed")

    class Ch:
        async def push_text(self, subject, text) -> None:
            raise WeixinAPIError()

    now = time.time()
    notices.record_chat(tmp_path, "weixin-main", {"subject_id": "u1"}, "weixin-main:u1", now=now)
    manager = SimpleNamespace(get_channel=lambda cid: Ch())
    with caplog.at_level(logging.INFO, logger="agent3.notices"):
        delivered = asyncio.run(notices.send_shutdown_notice(tmp_path, manager))
    assert delivered == 0
    skipped = [r for r in caplog.records if "skipped (stale channel" in r.getMessage()]
    assert skipped and all(r.exc_info is None for r in skipped)
    assert not any(r.exc_info for r in caplog.records)


def test_real_deepagents_graph_injects_steering_and_tracks_progress(tmp_path: Path) -> None:
    """Real create_deep_agent graph: request.override carries the correction to the next model call."""
    from langchain_core.language_models.chat_models import BaseChatModel
    from langchain_core.messages import AIMessage
    from langchain_core.outputs import ChatGeneration, ChatResult

    from agent3.core.budget import TurnBudget, make_budget_middleware
    from agent3.core.substrate import build_agent_with_prompt

    seen: list[list[str]] = []

    class Model(BaseChatModel):
        @property
        def _llm_type(self) -> str:
            return "steer-test"

        def bind_tools(self, tools, **kwargs):
            return self

        def _generate(self, messages, stop=None, run_manager=None, **kwargs):
            seen.append([str(getattr(m, "content", "")) for m in messages])
            if len(seen) == 1:
                return ChatResult(
                    generations=[
                        ChatGeneration(
                            message=AIMessage(
                                content="",
                                tool_calls=[
                                    {
                                        "name": "write_file",
                                        "args": {"file_path": "/a.txt", "content": "x"},
                                        "id": "c1",
                                    }
                                ],
                            )
                        )
                    ]
                )
            return ChatResult(
                generations=[ChatGeneration(message=AIMessage(content="adjusted ok"))]
            )

    tp = P.TurnProgress()
    tp.reset(30)
    q = ST.SteeringQueue()
    q.push("改成先不写文件，只回复确认")
    budget = TurnBudget(30)
    agent = build_agent_with_prompt(
        tmp_path,
        "test prompt",
        model=Model(),
        middleware=[
            make_budget_middleware(budget),
            P.make_progress_middleware(tp, budget),
            ST.make_steering_middleware(q),
        ],
    )
    out = agent.invoke({"messages": [{"role": "user", "content": "go"}]}, {"recursion_limit": 200})
    assert out["messages"][-1].content == "adjusted ok"
    assert len(seen) == 2
    # Queue was preloaded before the turn, so the middleware injects on the first model call
    assert "mid-run correction" in "\n".join(seen[0]) and "改成先不写文件" in "\n".join(seen[0])
    assert tp.snapshot()["iteration"] == 2 and tp.snapshot()["activity"] == "starting API call #2"
    assert q.take_consumed() == ["改成先不写文件，只回复确认"]


def test_progress_middleware_injects_batch_nudge_once() -> None:
    from langchain_core.messages import AIMessage, HumanMessage, ToolMessage

    tp = P.TurnProgress()
    tp.reset(30)
    budget = SimpleNamespace(used=4, max_turns=90)

    class Req:
        def __init__(self, messages) -> None:
            self.messages = messages

        def override(self, **kw):
            return Req(kw["messages"])

    msgs = [HumanMessage(content="please inspect")]
    for i in range(4):
        msgs.append(
            AIMessage(
                content="",
                tool_calls=[{"name": "execute_code", "args": {"code": "print(1)"}, "id": f"c{i}"}],
            )
        )
        msgs.append(ToolMessage(content="ok", tool_call_id=f"c{i}"))
    mw = P.make_progress_middleware(tp, budget)
    seen: list[list] = []

    def handler(req):
        seen.append(list(req.messages))
        return "resp"

    assert mw.wrap_model_call(Req(list(msgs)), handler) == "resp"
    assert "批处理提醒" in str(seen[-1][-1].content)
    assert mw.wrap_model_call(Req(list(msgs)), handler) == "resp"
    assert "批处理提醒" not in str(seen[-1][-1].content)


def test_shutdown_aborts_turn_and_closes_code_kernels(monkeypatch) -> None:
    from agent3.channels import gateway
    from agent3.core import shell_backends
    from agent3.tools import code_exec

    calls: list[str] = []
    monkeypatch.setattr(code_exec, "shutdown_kernels", lambda: calls.append("kernels"))

    class Engine:
        def abort(self, key, reason) -> int:
            calls.append("abort")
            return 0

    gateway._abort_inflight_for_shutdown(SimpleNamespace(engine=Engine()))
    try:
        assert calls == ["abort", "kernels"]
    finally:
        shell_backends.reset_shutdown()
