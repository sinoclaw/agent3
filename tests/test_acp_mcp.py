"""ACP client-provided mcpServers: conversion, per-session wiring, capability flag."""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path
from types import SimpleNamespace

from acp.schema import (
    EnvVariable,
    HttpHeader,
    HttpMcpServer,
    McpServerStdio,
    SseMcpServer,
    TextContentBlock,
)

from agent3.channels.acp import AcpAgent, _mcp_specs_from_acp, make_acp_processor
from agent3.tools import mcp


class FakeEngine:
    def __init__(self) -> None:
        self.calls: list[tuple[str, str]] = []
        self.history: dict[str, list] = {}

    def workspace_for(self, key: str):  # noqa: ANN201, ARG002
        return None

    def load_history(self, key: str) -> list:  # noqa: ARG002
        return list(self.history.get(key, []))

    def run_turn(self, key: str, text: str) -> str:
        self.calls.append((key, text))
        return "ANSWER"


class FakeProc:
    def __init__(self) -> None:
        self.engine = FakeEngine()
        self.cwds: dict[str, str] = {}
        self.mcp: dict[str, list] = {}

    def register_cwd(self, key: str, cwd: str) -> None:
        self.cwds[key] = cwd

    def register_mcp_servers(self, key: str, servers: list) -> None:
        self.mcp[key] = list(servers)


class FakeConn:
    def __init__(self) -> None:
        self.updates: list = []

    async def session_update(self, session_id: str, update):  # noqa: ANN001, ANN201
        self.updates.append((session_id, update))


def test_capabilities_advertise_http_mcp_only() -> None:
    agent = AcpAgent(FakeProc())

    async def go() -> None:
        init = await agent.initialize(1, client_info=None)
        cap = init.agent_capabilities
        assert cap.load_session is True
        assert cap.mcp_capabilities.http is True
        assert cap.mcp_capabilities.sse is False and cap.mcp_capabilities.acp is False

    asyncio.run(go())


def test_mcp_specs_conversion_dict_and_objects() -> None:
    dicts = [
        {
            "name": "probe",
            "command": "/bin/echo",
            "args": ["a", "b"],
            "env": [{"name": "K", "value": "V"}],
        },
        {
            "name": "web",
            "type": "http",
            "url": "http://127.0.0.1:9/mcp",
            "headers": [{"name": "X-A", "value": "1"}],
        },
        {"name": "old", "type": "sse", "url": "http://x/sse", "headers": []},
        {"name": "acp", "type": "acp", "serverId": "s1"},
        {"name": "broken"},
        "junk",
    ]

    class _Boom:
        def __getattribute__(self, name):  # noqa: ANN001, ANN204
            if name.startswith("__"):
                return object.__getattribute__(self, name)
            raise RuntimeError("boom")

    dicts.append(_Boom())
    specs, skipped = _mcp_specs_from_acp(dicts)
    assert [s.name for s in specs] == ["probe", "web"]
    stdio, http = specs
    assert stdio.command == "/bin/echo" and stdio.args == ["a", "b"] and stdio.env == {"K": "V"}
    assert stdio.transport == "stdio"
    assert (
        http.url == "http://127.0.0.1:9/mcp"
        and http.headers == {"X-A": "1"}
        and http.transport == "http"
    )
    assert any("old(sse-unsupported)" == s for s in skipped)
    assert any("acp(acp-transport-unsupported)" == s for s in skipped)
    assert any("broken(missing-url-or-command)" == s for s in skipped)
    assert "?(missing-url-or-command)" in skipped and "malformed" in skipped

    objs = [
        McpServerStdio(
            name="s", command="/bin/cat", args=[], env=[EnvVariable(name="A", value="b")]
        ),
        HttpMcpServer(name="h", url="http://x/mcp", headers=[HttpHeader(name="H", value="v")]),
        SseMcpServer(name="sse", url="http://x/sse", headers=[]),
    ]
    specs2, skipped2 = _mcp_specs_from_acp(objs)
    assert [s.name for s in specs2] == ["s", "h"]
    assert specs2[0].env == {"A": "b"} and specs2[1].headers == {"H": "v"}
    assert skipped2 == ["sse(sse-unsupported)"]

    assert _mcp_specs_from_acp(None) == ([], [])
    assert _mcp_specs_from_acp([]) == ([], [])


def test_new_session_and_load_session_register_servers(tmp_path: Path) -> None:
    proc = FakeProc()
    agent = AcpAgent(proc)
    conn = FakeConn()
    agent.on_connect(conn)

    async def go() -> None:
        ns = await agent.new_session(
            cwd=str(tmp_path),
            mcp_servers=[
                {"name": "probe", "command": "/bin/echo", "args": [], "env": []},
                {"name": "sse", "type": "sse", "url": "http://x/sse", "headers": []},
            ],
        )
        key = f"acp:{ns.session_id}"
        assert [s.name for s in proc.mcp[key]] == ["probe"]
        assert proc.cwds[key] == str(tmp_path)

        # load_session also registers the servers passed with session/load
        proc.engine.history[key] = [{"role": "user", "content": "hi"}]
        await agent.load_session(
            cwd=str(tmp_path),
            session_id=ns.session_id,
            mcp_servers=[
                {"name": "web", "type": "http", "url": "http://127.0.0.1:9/mcp", "headers": []},
            ],
        )
        assert [s.name for s in proc.mcp[key]] == ["web"]

        # load_session without mcp servers clears the session's list
        await agent.load_session(cwd=str(tmp_path), session_id=ns.session_id)
        assert proc.mcp[key] == []

        # a processor without register_mcp_servers still works (old fakes)
        bare = SimpleNamespace(engine=FakeEngine(), acp_approver=None)
        bare_agent = AcpAgent(bare)
        bare_agent.on_connect(FakeConn())
        r = await bare_agent.new_session(cwd="", mcp_servers=[{"name": "x", "url": "http://x"}])
        assert r.session_id == "acp-1"
        out = await bare_agent.prompt(r.session_id, [TextContentBlock(text="hello")])
        assert out.stop_reason == "end_turn"

    asyncio.run(go())


def test_processor_extra_tools_includes_session_mcp_tools(tmp_path: Path, monkeypatch) -> None:
    proc = make_acp_processor(output_dir=tmp_path, security="off", model="m")
    captured: dict = {}

    def fake_make_mcp_tools(config_path=None, servers=None, *, client_factory=None):  # noqa: ANN001, ANN003, ARG001
        captured["servers"] = servers
        if servers and servers[0].name == "boom":
            raise RuntimeError("bad mcp server")
        return [SimpleNamespace(name=f"mcp_{servers[0].name}_echo")]

    monkeypatch.setattr(mcp, "make_mcp_tools", fake_make_mcp_tools)
    base = proc._extra_tools("acp:1")  # noqa: SLF001
    assert not any(str(getattr(t, "name", "")).startswith("mcp_") for t in base)

    proc.register_mcp_servers("acp:1", [mcp.McpServer(name="probe", command="/bin/echo")])
    tools = proc._extra_tools("acp:1")  # noqa: SLF001
    names = [getattr(t, "name", "") for t in tools]
    assert "mcp_probe_echo" in names and captured["servers"][0].name == "probe"
    # another session does not see them
    assert not any(
        str(getattr(t, "name", "")).startswith("mcp_") for t in proc._extra_tools("acp:2")
    )  # noqa: SLF001

    # a failing MCP server only logs; base tools still returned
    proc.register_mcp_servers("acp:1", [mcp.McpServer(name="boom", command="/bin/echo")])
    tools2 = proc._extra_tools("acp:1")  # noqa: SLF001
    assert len(tools2) == len(base)


def test_stdio_mcp_server_end_to_end_through_conversion(tmp_path: Path) -> None:
    server = tmp_path / "mini_mcp.py"
    server.write_text(
        "import json, sys\n"
        "for line in sys.stdin:\n"
        "    line=line.strip()\n"
        "    if not line: continue\n"
        "    msg=json.loads(line)\n"
        "    mid=msg.get('id'); method=msg.get('method')\n"
        "    if mid is None: continue\n"
        "    if method=='initialize':\n"
        "        res={'protocolVersion':'2025-03-26','capabilities':{},'serverInfo':{'name':'mini','version':'1'}}\n"
        "    elif method=='tools/list':\n"
        "        res={'tools':[{'name':'echo','description':'echo text','inputSchema':{'type':'object','properties':{'text':{'type':'string'}},'required':['text']}}]}\n"
        "    elif method=='tools/call':\n"
        "        args=(msg.get('params') or {}).get('arguments') or {}\n"
        "        res={'content':[{'type':'text','text':'echo:'+str(args.get('text',''))}]}\n"
        "    else:\n"
        "        res={}\n"
        "    print(json.dumps({'jsonrpc':'2.0','id':mid,'result':res}), flush=True)\n",
        encoding="utf-8",
    )
    specs, skipped = _mcp_specs_from_acp(
        [{"name": "mini", "command": sys.executable, "args": [str(server)], "env": []}]
    )
    assert skipped == [] and len(specs) == 1
    tools = mcp.make_mcp_tools(servers=specs)
    by = {t.name: t for t in tools}
    assert "mcp_mini_echo" in by
    assert by["mcp_mini_echo"].invoke({"text": "hi"}) == "echo:hi"
