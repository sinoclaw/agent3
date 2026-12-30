"""ACP edge cases: chunking, approver cancel/failure, processor cwd allow-list, prompt/cancel/serve paths."""

from __future__ import annotations

import asyncio
from pathlib import Path
from types import SimpleNamespace

import pytest
from acp import RequestError

from agent3.channels.acp import (
    AcpAgent,
    AcpApprover,
    _chunk_text,
    make_acp_processor,
    run_acp_stdio,
    serve_acp,
)


class FakeEngine:
    def __init__(self, fail: bool = False) -> None:
        self.calls: list[tuple[str, str]] = []
        self.fail = fail
        self.fail_workspace = False

    def workspace_for(self, key: str):  # noqa: ANN201, ARG002
        if self.fail_workspace:
            raise RuntimeError("workspace boom")
        return None

    def run_turn(self, key: str, text: str) -> str:  # noqa: ARG002
        self.calls.append((key, text))
        if self.fail:
            raise RuntimeError("turn boom")
        return "ANSWER"


class FakeProc:
    def __init__(self, fail: bool = False) -> None:
        self.engine = FakeEngine(fail=fail)
        self.acp_approver = None
        self.cwds: dict = {}
        self.registered: list[tuple[str, str]] = []

    def register_cwd(self, key: str, cwd: str) -> None:
        self.registered.append((key, cwd))


class FakeConn:
    def __init__(self) -> None:
        self.updates: list = []

    async def session_update(self, session_id: str, update):  # noqa: ANN001, ANN201
        self.updates.append((session_id, update))


def test_chunk_text_and_approver_cancel_and_failure(caplog) -> None:
    assert _chunk_text("") == []
    assert _chunk_text("abcdef", size=2) == ["ab", "cd", "ef"]

    ap = AcpApprover()
    fut = SimpleNamespace(cancelled=False)

    def _cancel() -> None:
        fut.cancelled = True

    fut.cancel = _cancel
    ap._pending = fut  # noqa: SLF001
    ap.cancel("sess-1")
    assert fut.cancelled is True
    ap.cancel()  # no pending afterwards? still set → cancel again harmless
    ap._pending = None  # noqa: SLF001
    ap.cancel("sess-1")

    # no connection bound → deny
    assert ap.ask("execute", {"a": 1}, "why") is False

    loop = asyncio.new_event_loop()
    try:
        class BadConn:
            def request_permission(self, **kw):  # noqa: ANN003
                raise RuntimeError("synchronous boom")

        ap.bind(BadConn(), loop, "s1")
        with caplog.at_level("WARNING"):
            assert ap.ask("execute", {"a": 1}, "why") is False
        assert "permission request could not be sent" in caplog.text
    finally:
        loop.close()


def test_make_acp_processor_cwd_and_approvers(tmp_path: Path) -> None:
    proc = make_acp_processor(output_dir=tmp_path, security="standard", model="m")
    proc.register_cwd("acp:1", "\x00bad")
    proc.register_cwd("acp:1", str(tmp_path / "missing-dir"))
    assert proc._cwds == {}  # noqa: SLF001
    proc.register_cwd("acp:1", str(tmp_path))
    assert proc._cwds["acp:1"] == tmp_path.resolve()  # noqa: SLF001
    assert tmp_path.resolve() in proc._allow_paths_for("acp:1")  # noqa: SLF001
    assert proc._allow_paths_for("acp:none") == proc.engine.allow_paths  # noqa: SLF001
    assert proc._make_approver("acp:1")("execute", {}, "r") is False  # noqa: SLF001  (no approver → deny)

    ap = AcpApprover()
    proc2 = make_acp_processor(output_dir=tmp_path, security="standard", model="m", approver=ap)
    assert proc2._make_approver("acp:1") == ap.ask  # noqa: SLF001

    auto = make_acp_processor(output_dir=tmp_path, security="standard", model="m", auto_approve=True)
    assert auto._make_approver("acp:1")("execute", {}, "r") is True  # noqa: SLF001


def test_agent_prompt_edges(tmp_path: Path) -> None:
    proc = FakeProc()
    agent = AcpAgent(proc)
    agent.on_connect(FakeConn())

    async def go() -> None:
        with pytest.raises(RequestError):
            await agent.prompt("missing", [])

        resp = await agent.new_session(cwd=str(tmp_path), mcp_servers=["a", "b"])
        sid = resp.session_id
        assert sid == "acp-1" and proc.registered == [(f"acp:{sid}", str(tmp_path))]

        # dict blocks + non-text blocks; cwd prefix injected
        out = await agent.prompt(sid, [{"type": "text", "text": "hello"}, {"type": "image"}, "junk"])
        assert out.stop_reason == "end_turn"
        assert proc.engine.calls[-1] == (f"acp:{sid}", f"[ACP client cwd: {tmp_path}]\nhello")
        assert agent._conn.updates and agent._conn.updates[-1][1].content.text == "ANSWER"  # noqa: SLF001

        # without connection: no crash, no session_update
        agent2 = AcpAgent(proc)
        resp2 = await agent2.new_session(cwd="")
        out2 = await agent2.prompt(resp2.session_id, [SimpleNamespace(type="text", text="hi")])
        assert out2.stop_reason == "end_turn" and proc.engine.calls[-1] == (f"acp:{resp2.session_id}", "hi")

        # run_turn failure → error text streamed back
        bad = AcpAgent(FakeProc(fail=True))
        bad.on_connect(FakeConn())
        rb = await bad.new_session(cwd="")
        ob = await bad.prompt(rb.session_id, [{"type": "text", "text": "x"}])
        assert ob.stop_reason == "end_turn"
        assert "error: turn boom" in bad._conn.updates[-1][1].content.text  # noqa: SLF001

    asyncio.run(go())


def test_agent_cancel_binds_approver_and_workspace_failure(tmp_path: Path) -> None:
    proc = FakeProc()
    binds: list = []
    cancels: list = []

    class Appr:
        def bind(self, conn, loop, sid):  # noqa: ANN001
            binds.append((conn, sid))

        def cancel(self, sid):  # noqa: ANN001
            cancels.append(sid)

    proc.acp_approver = Appr()
    agent = AcpAgent(proc)
    conn = FakeConn()
    agent.on_connect(conn)

    async def go() -> None:
        # workspace_for raises → logged, session still created
        proc.engine.fail_workspace = True
        resp = await agent.new_session(cwd="/tmp")
        sid = resp.session_id

        # a prompt binds the approver with the running loop + session id
        await agent.prompt(sid, [{"type": "text", "text": "hi"}])
        assert binds and binds[-1][0] is conn and binds[-1][1] == sid

        # cancel while a prompt is running → approver.cancel called and prompt returns cancelled
        import threading

        started = threading.Event()
        release = threading.Event()

        def slow_run_turn(key, text):  # noqa: ANN001, ARG002
            started.set()
            release.wait(5)
            return "LATE"

        proc.engine.run_turn = slow_run_turn
        task = asyncio.create_task(agent.prompt(sid, [{"type": "text", "text": "again"}]))
        await asyncio.to_thread(started.wait, 3)
        await agent.cancel(sid)
        assert cancels == [sid]
        release.set()
        out = await task
        assert out.stop_reason == "cancelled"
        assert conn.updates[-1][1].content.text != "LATE"

    asyncio.run(go())


def test_serve_acp_and_run_acp_stdio(monkeypatch) -> None:
    import acp as acp_pkg

    seen: dict = {}

    async def fake_run_agent(agent):  # noqa: ANN001
        seen["agent"] = agent

    monkeypatch.setattr(acp_pkg, "run_agent", fake_run_agent)
    proc = FakeProc()
    asyncio.run(serve_acp(proc))
    assert isinstance(seen["agent"], AcpAgent) and seen["agent"].processor is proc

    seen.clear()
    run_acp_stdio(proc)
    assert isinstance(seen["agent"], AcpAgent)
