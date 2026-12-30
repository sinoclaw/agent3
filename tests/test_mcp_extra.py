"""MCP edge branches: HTTP client errors/SSE/session-id, stdio lifecycle, config edges, tool model."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from agent3.tools import mcp


class BaseCli(mcp._McpClientBase):  # noqa: SLF001
    def __init__(self, raises_for_notify: bool = False) -> None:
        self.timeout = 1.0
        self._initialized = False
        self.raises_for_notify = raises_for_notify

    def _rpc(self, method, params=None):  # noqa: ANN001, ANN003, ARG002
        return {}

    def _notify(self, method):  # noqa: ANN001
        if self.raises_for_notify:
            raise RuntimeError("no notify")


def test_base_client_and_baidu_key(monkeypatch) -> None:
    b = mcp._McpClientBase()  # noqa: SLF001
    with pytest.raises(NotImplementedError):
        b._rpc("x")  # noqa: SLF001
    with pytest.raises(NotImplementedError):
        b._notify("x")  # noqa: SLF001

    c = BaseCli(raises_for_notify=True)
    assert c.initialize() == {} and c._initialized is True  # noqa: SLF001
    assert c.initialize() == {}  # already initialized → early return
    c._initialized = False  # noqa: SLF001

    class ErrCli(BaseCli):
        def _rpc(self, method, params=None):  # noqa: ANN001, ANN003, ARG002
            return {"isError": True, "content": [{"text": "bad"}, {"text": "thing"}]}

    assert ErrCli().call_tool("x") == "error: bad\nthing"

    monkeypatch.setattr(
        mcp.config, "env", lambda k: "ENVKEY" if k == "AGENT3_BAIDU_SEARCH_API_KEY" else None
    )
    assert mcp.baidu_key() == "ENVKEY"
    monkeypatch.setattr(mcp.config, "env", lambda k: None)
    monkeypatch.setattr(mcp.config, "hermes_dotenv", lambda k: "DOTKEY")
    assert mcp.baidu_key() == "DOTKEY"
    monkeypatch.setattr(mcp.config, "hermes_dotenv", lambda k: None)
    assert mcp.baidu_key() is None
    with pytest.raises(mcp.McpError, match="BAIDU_SEARCH_API_KEY is not set"):
        mcp.baidu_search_client()


def test_http_mcp_client_edges(monkeypatch) -> None:
    assert mcp.HttpMcpClient._parse('data: {"a": 1}\n') == {"a": 1}  # noqa: SLF001
    with pytest.raises(mcp.McpError, match="unexpected MCP response"):
        mcp.HttpMcpClient._parse("hello")

    class Resp:
        def __init__(self, text: str, sid: str | None = None) -> None:
            self.text = text
            self.headers = {"mcp-session-id": sid} if sid else {}

    calls: list = []

    def fake_post(url, headers=None, json=None, timeout=None, retries=1):  # noqa: ANN001, ANN003, ARG001
        calls.append((dict(headers or {}), dict(json or {}), retries))
        payload = json or {}
        if payload.get("method") == "notifications/initialized":
            return Resp("")  # notification: body ignored
        if payload.get("method") == "initialize":
            return Resp('data: {"jsonrpc":"2.0","id":1,"result":{"ok":true}}', sid="SID-1")
        return Resp('{"jsonrpc":"2.0","id":2,"result":{"tools":[{"name":"t1"}]}}')

    monkeypatch.setattr(mcp.http, "post", fake_post)
    client = mcp.HttpMcpClient("http://mcp/x", headers={"X-A": "1"}, timeout=2)
    result = client.initialize()
    assert result == {"ok": True} and client._session_id == "SID-1"  # noqa: SLF001
    # notification carries the session id and no retries
    notif = [c for c in calls if c[1].get("method") == "notifications/initialized"]
    assert notif and notif[-1][0].get("Mcp-Session-Id") == "SID-1" and notif[-1][2] == 0
    # subsequent rpc sends Mcp-Session-Id too
    assert client.list_tools()[0].name == "t1"
    assert calls[-1][0].get("Mcp-Session-Id") == "SID-1" and calls[-1][0].get("X-A") == "1"

    # JSON-RPC error → McpError
    monkeypatch.setattr(
        mcp.http, "post", lambda *a, **k: Resp('{"jsonrpc":"2.0","id":1,"error":"boom"}')
    )
    c2 = mcp.HttpMcpClient("http://mcp/x")
    with pytest.raises(mcp.McpError, match="boom"):
        c2._rpc("x")  # noqa: SLF001

    # transport error mapping
    def bad_post(*a, **k):  # noqa: ANN002, ANN003, ANN202
        raise mcp.http.HttpError("POST", "u", 500, "down")

    monkeypatch.setattr(mcp.http, "post", bad_post)
    with pytest.raises(mcp.McpError, match="500"):
        c2._rpc("x")  # noqa: SLF001


def test_stdio_client_lifecycle_and_errors(tmp_path: Path) -> None:
    client = mcp.StdioMcpClient("/nonexistent-binary-xyz")
    with pytest.raises(mcp.McpError, match="cannot start stdio MCP server"):
        client.start()
    client.close()  # no proc → no-op
    with pytest.raises(mcp.McpError, match="not running"):
        client._send({"a": 1})  # noqa: SLF001

    # write failure → McpError
    class BadStdin:
        def write(self, data):  # noqa: ANN001
            raise BrokenPipeError("closed")

    client._proc = SimpleNamespace(stdin=BadStdin())  # noqa: SLF001
    with pytest.raises(mcp.McpError, match="stdio MCP write failed"):
        client._send({"a": 1})  # noqa: SLF001
    client._proc = None  # noqa: SLF001

    # timeout waiting for a reply
    sleeper = mcp.StdioMcpClient(sys.executable, ["-c", "import time; time.sleep(5)"], timeout=0.3)
    try:
        with pytest.raises(mcp.McpError, match="MCP stdio timeout"):
            sleeper._rpc("initialize")  # noqa: SLF001
    finally:
        sleeper.close()

    # error payload from server
    server = (
        "import sys, json\n"
        "for line in sys.stdin:\n"
        "    print(json.dumps({'jsonrpc':'2.0','id':1,'error':{'code':-1,'message':'nope'}}), flush=True)\n"
    )
    err_cli = mcp.StdioMcpClient(sys.executable, ["-c", server], timeout=5)
    try:
        with pytest.raises(mcp.McpError, match="nope"):
            err_cli._rpc("initialize")  # noqa: SLF001
    finally:
        err_cli.close()

    # _read_stdout ignores blank and non-JSON lines
    class Proc:
        stdout = ["\n", "not json\n", '{"id": 99}\n']
        stderr = ["warn line\n"]

    mcp.StdioMcpClient._read_stdout(Proc())  # noqa: SLF001
    mcp.StdioMcpClient._read_stderr(Proc())  # noqa: SLF001

    # close(): terminate fails → kill fallback
    class Stubborn:
        def __init__(self) -> None:
            self.killed = False

        def terminate(self) -> None:
            raise OSError("no term")

        def wait(self, timeout=3):  # noqa: ANN001, ARG002
            return 0

        def kill(self) -> None:
            self.killed = True

    st = Stubborn()
    c3 = mcp.StdioMcpClient("/bin/true")
    c3._proc = st  # noqa: SLF001
    c3.close()
    assert st.killed is True


def test_load_servers_edges_and_zero_arg_tool(tmp_path: Path) -> None:
    assert mcp.load_mcp_servers(tmp_path / "missing.json") == []

    p = tmp_path / "mcp.json"
    p.write_text(json.dumps({"servers": ["not-a-dict"]}), encoding="utf-8")
    assert mcp.load_mcp_servers(p) == []

    p.write_text(json.dumps({"no_servers": True}), encoding="utf-8")
    assert mcp.load_mcp_servers(p) == []

    p.write_text(
        json.dumps(
            {
                "servers": {
                    "a": {"url": "http://x"},
                    "b": {"command": "cat", "args": "not-list", "tools": "bad"},
                }
            }
        ),
        encoding="utf-8",
    )
    loaded = mcp.load_mcp_servers(p)
    assert {s.name for s in loaded} == {"a", "b"}
    b = [s for s in loaded if s.name == "b"][0]
    assert b.args == [] and b.tools is None and b.transport == "stdio"

    # zero-argument tool schema → empty pydantic model
    args_cls = mcp._args_model("noargs", {})  # noqa: SLF001
    assert args_cls().model_dump() == {}
    args_cls2 = mcp._args_model(
        "typed",
        {
            "properties": {
                "q": {"type": "string"},
                "n": {"type": "integer"},
                "weird": {"type": ["string"]},
            }
        },
    )  # noqa: SLF001
    m = args_cls2(q="hi", n=3)
    assert m.q == "hi" and m.n == 3

    # make_mcp_tools: unreachable server whose close() also raises is skipped quietly
    class BadClient:
        def list_tools(self):  # noqa: ANN201
            raise RuntimeError("down")

        def close(self):  # noqa: ANN201
            raise RuntimeError("close failed")

    spec = mcp.McpServer(name="srv", url="http://x")
    out = mcp.make_mcp_tools(servers=[spec], client_factory=lambda s: BadClient())
    assert out == []
    disabled = mcp.McpServer(name="off", url="http://x", enabled=False)
    assert (
        mcp.make_mcp_tools(
            servers=[disabled], client_factory=lambda s: (_ for _ in ()).throw(AssertionError())
        )
        == []
    )
