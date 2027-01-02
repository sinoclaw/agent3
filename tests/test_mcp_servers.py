"""Multi-server MCP: config parsing, tool building, and the `agent3 mcp` CLI.

Spawns a tiny in-process streamable-HTTP MCP server (real HTTP, no network).
"""

from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from agent3.tools import mcp as mcp_mod


class _Handler(BaseHTTPRequestHandler):
    server_version = "fake-mcp"

    def log_message(self, format, *args):
        return None

    def do_POST(self):
        n = int(self.headers.get("Content-Length") or 0)
        req = json.loads(self.rfile.read(n).decode("utf-8") or "{}")
        srv = self.server
        srv.methods.append(req.get("method"))  # type: ignore[attr-defined]
        method = req.get("method")
        if method == "notifications/initialized":
            self.send_response(202)
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        if method == "initialize":
            result = {
                "protocolVersion": "2025-03-26",
                "capabilities": {},
                "serverInfo": {"name": "fake", "version": "1"},
            }
        elif method == "tools/list":
            result = {
                "tools": [
                    {
                        "name": "echo",
                        "description": "echo text back",
                        "inputSchema": {
                            "type": "object",
                            "properties": {"text": {"type": "string"}, "n": {"type": "integer"}},
                            "required": ["text"],
                        },
                    },
                    {
                        "name": "hidden",
                        "description": "not allow-listed",
                        "inputSchema": {"type": "object"},
                    },
                ]
            }
        elif method == "tools/call":
            params = req.get("params") or {}
            name = params.get("name")
            args = params.get("arguments") or {}
            srv.calls.append((name, args))  # type: ignore[attr-defined]
            result = {
                "content": [{"type": "text", "text": "echo:" + json.dumps(args, sort_keys=True)}]
            }
        else:
            result = {}
        body = json.dumps({"jsonrpc": "2.0", "id": req.get("id"), "result": result}).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


@pytest.fixture
def fake_mcp():
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    httpd.methods = []  # type: ignore[attr-defined]
    httpd.calls = []  # type: ignore[attr-defined]
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{httpd.server_address[1]}/mcp"
    try:
        yield url, httpd
    finally:
        httpd.shutdown()
        httpd.server_close()


def _write_cfg(tmp_path: Path, url: str, tools: list[str] | None = None) -> Path:
    spec: dict = {"url": url, "headers": {"X-Test": "1"}, "timeout": 10}
    if tools is not None:
        spec["tools"] = tools
    p = tmp_path / "mcp.json"
    p.write_text(
        json.dumps({"servers": {"fake": spec, "off": {"url": url, "enabled": False}}}),
        encoding="utf-8",
    )
    return p


def test_load_mcp_servers_parsing(tmp_path: Path) -> None:
    cfg = _write_cfg(tmp_path, "http://127.0.0.1:9/mcp", tools=["echo"])
    servers = mcp_mod.load_mcp_servers(cfg)
    assert [s.name for s in servers] == ["fake", "off"]
    assert (
        servers[0].headers == {"X-Test": "1"}
        and servers[0].tools == ["echo"]
        and servers[0].timeout == 10.0
    )
    assert servers[1].enabled is False

    # list form + missing url tolerated
    p2 = tmp_path / "list.json"
    p2.write_text(
        json.dumps({"servers": [{"name": "a", "url": "http://x"}, {"name": "bad"}]}),
        encoding="utf-8",
    )
    assert [s.name for s in mcp_mod.load_mcp_servers(p2)] == ["a"]

    assert mcp_mod.load_mcp_servers(tmp_path / "absent.json") == []
    bad = tmp_path / "bad.json"
    bad.write_text("{not json", encoding="utf-8")
    with pytest.raises(mcp_mod.McpError):
        mcp_mod.load_mcp_servers(bad)


def test_make_mcp_tools_allowlist_and_call(fake_mcp, monkeypatch, tmp_path: Path) -> None:
    url, httpd = fake_mcp
    cfg = _write_cfg(tmp_path, url, tools=["echo"])
    monkeypatch.setenv("AGENT3_MCP_CONFIG", str(cfg))

    tools = mcp_mod.make_mcp_tools()
    assert [t.name for t in tools] == [
        "mcp_fake_echo"
    ]  # "hidden" excluded by allow-list; "off" skipped
    tool = tools[0]
    assert "echo text back" in tool.description and "[MCP:fake]" in tool.description

    out = tool.invoke({"text": "hi", "n": 3})
    assert out == 'echo:{"n": 3, "text": "hi"}'
    out2 = tool.invoke({"text": "again"})
    assert out2 == 'echo:{"text": "again"}'
    assert httpd.calls == [("echo", {"text": "hi", "n": 3}), ("echo", {"text": "again"})]
    assert httpd.methods.count("initialize") == 1  # client initialized once and reused


def test_unreachable_server_is_skipped(fake_mcp, tmp_path: Path, caplog) -> None:
    cfg = tmp_path / "mcp.json"
    cfg.write_text(
        json.dumps({"servers": {"dead": {"url": "http://127.0.0.1:1/mcp", "timeout": 2}}}),
        encoding="utf-8",
    )
    with caplog.at_level("WARNING"):
        assert mcp_mod.make_mcp_tools(cfg) == []
    assert "unreachable" in caplog.text


def test_cli_mcp_list_test_call(fake_mcp, monkeypatch, tmp_path: Path, capsys) -> None:
    from agent3 import cli

    url, _httpd = fake_mcp
    cfg = _write_cfg(tmp_path, url)
    monkeypatch.setenv("AGENT3_MCP_CONFIG", str(cfg))

    assert cli.main(["mcp", "list", "--json"]) == 0
    data = json.loads(capsys.readouterr().out)
    fake = next(s for s in data["servers"] if s["name"] == "fake")
    assert sorted(fake["tools"]) == ["echo", "hidden"]

    assert cli.main(["mcp", "list"]) == 0
    out = capsys.readouterr().out
    assert "fake" in out and "2 tool(s)" in out and "off" in out

    assert cli.main(["mcp", "test"]) == 0
    assert "OK — 2 tool(s): echo, hidden" in capsys.readouterr().out

    assert cli.main(["mcp", "call", "fake", "echo", '{"text": "yo"}']) == 0
    assert capsys.readouterr().out.strip() == 'echo:{"text": "yo"}'

    assert cli.main(["mcp", "call", "fake", "echo", "not-json"]) == 1
    assert "invalid arguments" in capsys.readouterr().out
    assert cli.main(["mcp", "test", "nope"]) == 1
    assert cli.main(["mcp", "call", "nope", "x"]) == 1
    capsys.readouterr()

    monkeypatch.setenv("AGENT3_MCP_CONFIG", str(tmp_path / "missing.json"))
    assert cli.main(["mcp", "list"]) == 0
    assert "no MCP servers configured" in capsys.readouterr().out


def test_substrate_build_includes_mcp_tools(fake_mcp, monkeypatch, tmp_path: Path) -> None:
    from agent3.core import substrate as sub_mod

    url, _ = fake_mcp
    cfg = _write_cfg(tmp_path, url, tools=["echo"])
    monkeypatch.setenv("AGENT3_MCP_CONFIG", str(cfg))
    captured: dict = {}

    def fake_build_agent(**kw):
        captured.update(kw)
        return "AGENT"

    monkeypatch.setattr(sub_mod, "build_agent", fake_build_agent)
    sub = sub_mod.DeepAgentsSubstrate(
        model="x",
        security="off",
        web=False,
        browser=False,
        vision=False,
        tts=False,
        imagegen=False,
        stt=False,
        video=False,
        a2a_client=False,
        cognition=False,
        worldgraph=False,
        workflow=False,
    )
    assert sub.build(tmp_path / "ws") == "AGENT"
    names = [getattr(t, "name", "") for t in (captured.get("tools") or [])]
    assert "mcp_fake_echo" in names


def test_substrate_survives_bad_mcp_config(monkeypatch, tmp_path: Path) -> None:
    from agent3.core import substrate as sub_mod

    bad = tmp_path / "bad.json"
    bad.write_text("{oops", encoding="utf-8")
    monkeypatch.setenv("AGENT3_MCP_CONFIG", str(bad))
    captured: dict = {}
    monkeypatch.setattr(sub_mod, "build_agent", lambda **kw: captured.update(kw) or "AGENT")
    sub = sub_mod.DeepAgentsSubstrate(
        model="x",
        security="off",
        web=False,
        browser=False,
        vision=False,
        tts=False,
        imagegen=False,
        stt=False,
        video=False,
        a2a_client=False,
        cognition=False,
        worldgraph=False,
        workflow=False,
    )
    assert sub.build(tmp_path / "ws") == "AGENT"
    # only always-on workspace/context tools remain when no feature group is enabled
    names = [getattr(t, "name", "") for t in captured.get("tools") or []]
    expected = {
        "todo_write",
        "todo_read",
        "process_start",
        "process_list",
        "process_output",
        "process_send",
        "process_wait",
        "process_kill",
        "clarify",
        "kanban_add",
        "kanban_list",
        "kanban_show",
        "kanban_update",
        "kanban_comment",
        "execute_code",
        "patch",
        "delegate_task",
        "read_document",
        "youtube_transcript",
        "lsp_definition",
        "lsp_references",
        "lsp_symbols",
        "lsp_diagnostics",
        "repo_map",
    }
    assert set(names) == expected and len(names) == len(expected)


_STDIO_SERVER = r"""
import json, sys
for line in sys.stdin:
    line = line.strip()
    if not line:
        continue
    req = json.loads(line)
    mid = req.get("id")
    if mid is None:
        continue  # notification
    method = req.get("method")
    if method == "initialize":
        res = {"protocolVersion": "2025-03-26", "capabilities": {}, "serverInfo": {"name": "fake", "version": "1"}}
    elif method == "tools/list":
        res = {"tools": [{"name": "echo", "description": "stdio echo",
                          "inputSchema": {"type": "object", "properties": {"text": {"type": "string"}}, "required": ["text"]}}]}
    elif method == "tools/call":
        args = (req.get("params") or {}).get("arguments") or {}
        res = {"content": [{"type": "text", "text": "stdio:" + str(args.get("text"))}]}
    else:
        res = {}
    sys.stdout.write(json.dumps({"jsonrpc": "2.0", "id": mid, "result": res}) + "\n")
    sys.stdout.flush()
"""


def test_load_mcp_servers_stdio_and_env_expansion(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("MCP_TEST_TOKEN", "tok-123")
    p = tmp_path / "mcp.json"
    p.write_text(
        json.dumps(
            {
                "servers": {
                    "py": {
                        "command": "${MCP_TEST_TOKEN}",
                        "args": ["-u", "-c", "print(1)"],
                        "env": {"A": "${MCP_TEST_TOKEN}"},
                        "cwd": str(tmp_path),
                        "timeout": 5,
                    }
                }
            }
        ),
        encoding="utf-8",
    )
    servers = mcp_mod.load_mcp_servers(p)
    assert len(servers) == 1
    srv = servers[0]
    assert srv.transport == "stdio" and srv.command == "tok-123" and srv.url == ""
    assert srv.args == ["-u", "-c", "print(1)"] and srv.env == {"A": "tok-123"}
    assert srv.cwd == str(tmp_path) and srv.timeout == 5.0


def test_stdio_client_list_and_call(tmp_path: Path) -> None:
    import sys

    cfg = tmp_path / "mcp.json"
    cfg.write_text(
        json.dumps(
            {
                "servers": {
                    "py": {
                        "command": sys.executable,
                        "args": ["-u", "-c", _STDIO_SERVER],
                        "timeout": 10,
                    }
                }
            }
        ),
        encoding="utf-8",
    )
    clients: list = []

    def factory(spec):
        c = mcp_mod.make_client(spec)
        clients.append(c)
        return c

    try:
        tools = mcp_mod.make_mcp_tools(cfg, client_factory=factory)
        assert [t.name for t in tools] == ["mcp_py_echo"]
        assert "[MCP:py]" in tools[0].description
        assert tools[0].invoke({"text": "hi"}) == "stdio:hi"
        assert tools[0].invoke({"text": "again"}) == "stdio:again"
        # list_tools was called once per tool creation and initialize once per client
        assert len(clients) == 1
    finally:
        for c in clients:
            c.close()


def test_stdio_timeout_is_skipped(tmp_path: Path, caplog) -> None:
    import sys

    cfg = tmp_path / "mcp.json"
    cfg.write_text(
        json.dumps(
            {
                "servers": {
                    "sleeper": {
                        "command": sys.executable,
                        "args": ["-c", "import sys,time; sys.stdin.readline(); time.sleep(30)"],
                        "timeout": 1,
                    }
                }
            }
        ),
        encoding="utf-8",
    )
    with caplog.at_level("WARNING"):
        assert mcp_mod.make_mcp_tools(cfg) == []
    assert "unreachable" in caplog.text


def test_stdio_bad_command_is_skipped(tmp_path: Path, caplog) -> None:
    cfg = tmp_path / "mcp.json"
    cfg.write_text(
        json.dumps({"servers": {"nope": {"command": "/nonexistent/mcp-server-binary"}}}),
        encoding="utf-8",
    )
    with caplog.at_level("WARNING"):
        assert mcp_mod.make_mcp_tools(cfg) == []
    assert "unreachable" in caplog.text


def test_cli_mcp_lists_stdio_transport(tmp_path: Path, monkeypatch, capsys) -> None:
    import sys

    from agent3 import cli

    cfg = tmp_path / "mcp.json"
    cfg.write_text(
        json.dumps(
            {
                "servers": {
                    "py": {
                        "command": sys.executable,
                        "args": ["-u", "-c", _STDIO_SERVER],
                        "timeout": 10,
                    }
                }
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.setenv("AGENT3_MCP_CONFIG", str(cfg))
    assert cli.main(["mcp", "list", "--json"]) == 0
    data = json.loads(capsys.readouterr().out)
    row = data["servers"][0]
    assert row["name"] == "py" and row["transport"] == "stdio" and row["tools"] == ["echo"]
    assert cli.main(["mcp", "call", "py", "echo", '{"text": "z"}']) == 0
    assert capsys.readouterr().out.strip() == "stdio:z"
