"""ACP (Agent Client Protocol) server: initialize/new_session/prompt/cancel,
permission requests, and a real stdio JSON-RPC round-trip (SDK transport)."""

from __future__ import annotations

import asyncio
import json
import os
import subprocess
import sys
import threading
from pathlib import Path

from acp.schema import AllowedOutcome, RequestPermissionResponse, TextContentBlock

from agent3.channels.acp import AcpAgent, AcpApprover, make_acp_processor


class FakeEngine:
    def __init__(self) -> None:
        self.calls: list[tuple[str, str]] = []

    def workspace_for(self, key: str):  # noqa: ANN201
        return None

    def run_turn(self, key: str, text: str) -> str:
        self.calls.append((key, text))
        return "hello " * 300


class FakeProc:
    def __init__(self) -> None:
        self.engine = FakeEngine()
        self.acp_approver = None
        self.cwds: dict[str, str] = {}

    def register_cwd(self, key: str, cwd: str) -> None:
        self.cwds[key] = cwd


class FakeConn:
    def __init__(self, allow: bool = True, fail: bool = False) -> None:
        self.updates: list[tuple[str, object]] = []
        self.perms: list[tuple] = []
        self.allow = allow
        self.fail = fail

    async def session_update(self, session_id: str, update):  # noqa: ANN001, ANN201
        self.updates.append((session_id, update))

    async def request_permission(self, session_id: str, tool_call, options):  # noqa: ANN001, ANN201
        if self.fail:
            raise RuntimeError("no permission channel")
        self.perms.append((session_id, tool_call, options))
        return RequestPermissionResponse(
            outcome=AllowedOutcome(option_id="allow" if self.allow else "reject")
        )


class _LoopThread:
    def __init__(self) -> None:
        self.loop = asyncio.new_event_loop()
        self.thread = threading.Thread(target=self.loop.run_forever, daemon=True)
        self.thread.start()

    def close(self) -> None:
        self.loop.call_soon_threadsafe(self.loop.stop)
        self.thread.join(timeout=2)


def test_initialize_new_session_prompt_streams_chunks(tmp_path: Path) -> None:
    proc = FakeProc()
    agent = AcpAgent(proc)
    conn = FakeConn()
    agent.on_connect(conn)

    async def go() -> None:
        init = await agent.initialize(1, client_info=None)
        assert init.protocol_version == 1
        assert init.agent_capabilities.prompt_capabilities.image is True
        assert init.agent_capabilities.load_session is True
        assert init.agent_info.name == "agent3"

        ns = await agent.new_session(cwd=str(tmp_path), mcp_servers=[])
        assert ns.session_id.startswith("acp-")
        assert proc.cwds[f"acp:{ns.session_id}"] == str(tmp_path)

        resp = await agent.prompt(ns.session_id, [TextContentBlock(text="hi there")])
        assert resp.stop_reason == "end_turn"
        assert len(conn.updates) == 2  # 3600 chars → 1200-char chunks
        assert conn.updates[0][1].content.text == "hello " * 200
        key, text = proc.engine.calls[0]
        assert key == f"acp:{ns.session_id}"
        assert f"[ACP client cwd: {tmp_path}]" in text and text.endswith("hi there")

        # unknown session → invalid params error
        try:
            await agent.prompt("nope", [TextContentBlock(text="x")])
            raise AssertionError("expected RequestError")
        except Exception as exc:  # noqa: BLE001
            assert getattr(exc, "code", None) == -32602

    asyncio.run(go())


def test_prompt_cancel_returns_cancelled_without_updates(tmp_path: Path) -> None:
    class SlowEngine(FakeEngine):
        def run_turn(self, key: str, text: str) -> str:
            import asyncio as _a

            _a.run_coroutine_threadsafe(agent.cancel(sid_holder[0]), loop_holder[0]).result(2)
            return "late answer"

    proc = FakeProc()
    proc.engine = SlowEngine()
    agent = AcpAgent(proc)
    conn = FakeConn()
    agent.on_connect(conn)
    sid_holder: list[str] = []
    loop_holder: list[asyncio.AbstractEventLoop] = []

    async def go() -> None:
        loop_holder.append(asyncio.get_running_loop())
        sid = (await agent.new_session(cwd=str(tmp_path), mcp_servers=[])).session_id
        sid_holder.append(sid)
        resp = await agent.prompt(sid, [TextContentBlock(text="hi")])
        assert resp.stop_reason == "cancelled"
        assert conn.updates == []

    asyncio.run(go())


def test_approver_permission_allow_deny_fail_timeout(tmp_path: Path) -> None:
    lt = _LoopThread()
    try:
        agent = AcpAgent(FakeProc())
        allow_conn = FakeConn(allow=True)
        approver = AcpApprover(timeout=2)
        approver.bind(allow_conn, lt.loop, "acp-1")
        assert (
            approver.ask("execute", {"command": "curl x"}, "needs approval (network egress)")
            is True
        )
        assert allow_conn.perms[0][1].title.startswith("execute:")
        assert allow_conn.perms[0][1].kind == "execute"
        assert [o.option_id for o in allow_conn.perms[0][2]] == ["allow", "reject"]

        deny_conn = FakeConn(allow=False)
        approver.bind(deny_conn, lt.loop, "acp-1")
        assert approver.ask("execute", {"command": "rm -rf /"}, "needs approval") is False

        fail_conn = FakeConn(fail=True)
        approver.bind(fail_conn, lt.loop, "acp-1")
        assert approver.ask("execute", {}, "needs approval") is False

        # no connection bound → fail-closed deny
        assert AcpApprover().ask("execute", {}, "x") is False

        # timeout → deny
        class HangingConn(FakeConn):
            async def request_permission(self, session_id, tool_call, options):  # noqa: ANN001, ANN201
                await asyncio.sleep(5)
                return RequestPermissionResponse(outcome=AllowedOutcome(option_id="allow"))

        approver.bind(HangingConn(), lt.loop, "acp-1")
        approver.timeout = 0.3
        assert approver.ask("execute", {}, "slow") is False
        assert agent is not None
    finally:
        lt.close()


def test_make_acp_processor_approvers_and_cwd_allowlist(tmp_path: Path, monkeypatch) -> None:
    lt = _LoopThread()
    try:
        approver = AcpApprover(timeout=1)
        approver.bind(FakeConn(), lt.loop, "acp-1")
        proc = make_acp_processor(
            approver=approver, security="standard", output_dir=tmp_path / "runs", auto_approve=False
        )
        proc.register_cwd("acp:acp-1", str(tmp_path))
        assert proc._make_approver("acp:acp-1") == approver.ask

        proc._cwd_missing = None
        proc.register_cwd("acp:acp-2", str(tmp_path / "does-not-exist"))
        assert "acp:acp-2" not in proc._cwds

        auto = make_acp_processor(
            approver=None, security="off", output_dir=tmp_path / "runs2", auto_approve=True
        )
        assert auto._make_approver("k")("execute", {}, "x") is True

        deny = make_acp_processor(
            approver=None, security="off", output_dir=tmp_path / "runs3", auto_approve=False
        )
        assert deny._make_approver("k")("execute", {}, "x") is False

        # per-session cwd is added to the substrate allow-list
        import agent3.core.llm as llm

        monkeypatch.setattr(llm, "make_chat_model", lambda model=None: object())
        deny.register_cwd("acp:x", str(tmp_path))
        sub = deny._substrate_for("acp:x")
        assert tmp_path.resolve() in [Path(p).resolve() for p in sub.allow_paths]
    finally:
        lt.close()


_HELPER = r"""
import asyncio
from agent3.channels.acp import serve_acp

class Engine:
    def workspace_for(self, key): return None
    def run_turn(self, key, text): return "pong:" + text.split("\n")[-1]

class Proc:
    engine = Engine()
    acp_approver = None
    def register_cwd(self, key, cwd): pass

asyncio.run(serve_acp(Proc()))
"""


def _rpc(proc: subprocess.Popen, payload: dict) -> None:
    proc.stdin.write(json.dumps(payload) + "\n")
    proc.stdin.flush()


class _LineReader:
    """Background reader: Python's text-mode buffering can hold several lines, so
    ``select`` on the fd would block while a response sits in the wrapper's buffer."""

    def __init__(self, stream) -> None:  # noqa: ANN001
        import queue

        self.q: queue.Queue[str] = queue.Queue()
        self.t = threading.Thread(target=self._pump, args=(stream,), daemon=True)
        self.t.start()

    def _pump(self, stream) -> None:  # noqa: ANN001
        for line in stream:
            self.q.put(line)

    def read(self, timeout: float = 20.0) -> dict:
        line = self.q.get(timeout=timeout)
        return json.loads(line)


def test_stdio_transport_roundtrip(tmp_path: Path) -> None:
    env = dict(os.environ)
    env["PYTHONPATH"] = os.pathsep.join(p for p in sys.path if p)
    proc = subprocess.Popen(
        [sys.executable, "-c", _HELPER],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        env=env,
        cwd=str(tmp_path),
    )
    reader = _LineReader(proc.stdout)
    try:
        _rpc(
            proc,
            {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "initialize",
                "params": {"protocolVersion": 1, "clientCapabilities": {}},
            },
        )
        init = reader.read()
        assert init["id"] == 1 and init["result"]["protocolVersion"] == 1
        assert init["result"]["agentInfo"]["name"] == "agent3"

        _rpc(
            proc,
            {
                "jsonrpc": "2.0",
                "id": 2,
                "method": "session/new",
                "params": {"cwd": str(tmp_path), "mcpServers": []},
            },
        )
        ns = reader.read()
        sid = ns["result"]["sessionId"]
        assert sid.startswith("acp-")

        _rpc(
            proc,
            {
                "jsonrpc": "2.0",
                "id": 3,
                "method": "session/prompt",
                "params": {"sessionId": sid, "prompt": [{"type": "text", "text": "ping"}]},
            },
        )
        chunks: list[str] = []
        stop = None
        while stop is None:
            msg = reader.read()
            if msg.get("method") == "session/update":
                update = msg["params"]["update"]
                assert update["sessionUpdate"] == "agent_message_chunk"
                chunks.append(update["content"]["text"])
            elif msg.get("id") == 3:
                stop = msg["result"]["stopReason"]
        assert stop == "end_turn"
        assert "".join(chunks) == "pong:ping"
    finally:
        try:
            proc.stdin.close()
        except Exception:  # noqa: BLE001
            pass
        try:
            proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            proc.kill()


def test_cli_acp_wires_approver_and_runs(tmp_path: Path, monkeypatch) -> None:
    import agent3.channels.acp as acp_mod
    from agent3 import cli

    seen: dict = {}
    monkeypatch.setattr(acp_mod, "run_acp_stdio", lambda proc: seen.update(proc=proc))
    assert (
        cli.main(
            [
                "acp",
                "--output",
                str(tmp_path),
                "--model",
                "m",
                "--security",
                "off",
                "--yes",
                "--approval-timeout",
                "12",
            ]
        )
        == 0
    )
    proc = seen["proc"]
    assert proc.acp_approver.timeout == 12.0
    assert proc.security == "off" and proc.auto_approve is True
    assert proc._make_approver("k")("execute", {}, "x") is True
