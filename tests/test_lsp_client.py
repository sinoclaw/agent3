from __future__ import annotations

import shlex
import sys
from pathlib import Path
from types import SimpleNamespace

from langchain_core.messages import ToolMessage

import agent3.core.lsp_client as L
from agent3.core.coding_assist import make_coding_assist_middleware
from agent3.core.lsp_client import (
    close_lsp_sessions,
    lsp_diagnostics,
    server_command,
)

FAKE_SERVER = r"""
import json, sys

PULL = "--pull" in sys.argv
ERROR_INIT = "--error-init" in sys.argv


def read_msg():
    length = None
    while True:
        line = sys.stdin.buffer.readline()
        if not line:
            return None
        if line in (b"\r\n", b"\n"):
            break
        if line.lower().startswith(b"content-length:"):
            length = int(line.split(b":", 1)[1].strip())
    if length is None:
        return None
    body = sys.stdin.buffer.read(length)
    if not body:
        return None
    return json.loads(body.decode("utf-8"))


def send(obj):
    data = json.dumps(obj).encode("utf-8")
    sys.stdout.buffer.write(b"Content-Length: " + str(len(data)).encode() + b"\r\n\r\n" + data)
    sys.stdout.buffer.flush()


def diags_for(uri, text):
    out = []
    if "BAD" in text:
        out.append({
            "range": {"start": {"line": 0, "character": 1}, "end": {"line": 0, "character": 2}},
            "severity": 1,
            "code": "FKE",
            "source": "fake",
            "message": "fake lsp error",
        })
    if "WARNME" in text:
        out.append({
            "range": {"start": {"line": 0, "character": 1}, "end": {"line": 0, "character": 2}},
            "severity": 2,
            "code": "FKW",
            "source": "fake",
            "message": "fake lsp warning",
        })
    return out


texts = {}
while True:
    msg = read_msg()
    if msg is None:
        break
    method = msg.get("method")
    mid = msg.get("id")
    if method == "initialize":
        if ERROR_INIT:
            send({"jsonrpc": "2.0", "id": mid, "error": {"code": -32603, "message": "init boom"}})
            break
        caps = {"textDocumentSync": 1}
        if PULL:
            caps["diagnosticProvider"] = {"interFileDependencies": False, "workspaceDiagnostics": False}
        send({"jsonrpc": "2.0", "id": mid, "result": {"capabilities": caps}})
    elif method == "initialized":
        pass
    elif method == "textDocument/didOpen":
        doc = msg["params"]["textDocument"]
        texts[doc["uri"]] = doc["text"]
        if not PULL:
            send({"jsonrpc": "2.0", "id": 900, "method": "workspace/configuration", "params": {"items": []}})
            send({
                "jsonrpc": "2.0",
                "method": "textDocument/publishDiagnostics",
                "params": {"uri": doc["uri"], "diagnostics": diags_for(doc["uri"], doc["text"])},
            })
    elif method == "textDocument/didChange":
        p = msg["params"]
        uri = p["textDocument"]["uri"]
        texts[uri] = p["contentChanges"][-1]["text"]
        if not PULL:
            send({
                "jsonrpc": "2.0",
                "method": "textDocument/publishDiagnostics",
                "params": {"uri": uri, "diagnostics": diags_for(uri, texts[uri])},
            })
    elif method == "textDocument/diagnostic":
        uri = msg["params"]["textDocument"]["uri"]
        send({"jsonrpc": "2.0", "id": mid, "result": {"items": diags_for(uri, texts.get(uri, ""))}})
    elif method == "textDocument/definition":
        uri = msg["params"]["textDocument"]["uri"]
        target = uri.rsplit("/", 1)[0] + "/b.py" if uri.endswith(".py") else uri
        send({"jsonrpc": "2.0", "id": mid, "result": [{"uri": target, "range": {"start": {"line": 1, "character": 2}}}]})
    elif method == "textDocument/references":
        uri = msg["params"]["textDocument"]["uri"]
        send({"jsonrpc": "2.0", "id": mid, "result": [{"uri": uri, "range": {"start": {"line": 0, "character": 0}}}, {"uri": uri, "range": {"start": {"line": 2, "character": 4}}}]})
    elif method == "textDocument/documentSymbol":
        send({"jsonrpc": "2.0", "id": mid, "result": [{"name": "foo", "kind": 12, "range": {"start": {"line": 1, "character": 0}}, "children": [{"name": "bar", "kind": 6, "range": {"start": {"line": 3, "character": 4}}}]}]})
    elif method == "shutdown":
        send({"jsonrpc": "2.0", "id": mid, "result": None})
    elif method == "exit":
        break
    elif mid is not None and method is not None:
        send({"jsonrpc": "2.0", "id": mid, "result": None})
"""


def _fake_cmd(tmp_path: Path, *extra: str) -> str:
    srv = tmp_path / "fake_lsp.py"
    srv.write_text(FAKE_SERVER, encoding="utf-8")
    return shlex.join([sys.executable, str(srv), *extra])


def teardown_function(_fn) -> None:
    close_lsp_sessions()


def test_no_server_returns_empty_and_switch(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.delenv("AGENT3_LSP_SERVER", raising=False)
    monkeypatch.setenv("PATH", str(tmp_path / "empty"))
    ws = tmp_path / "ws"
    ws.mkdir()
    f = ws / "a.py"
    f.write_text("x = 1\n", encoding="utf-8")
    assert server_command(f) == (None, "python")
    assert lsp_diagnostics(f, ws) == []
    assert server_command(ws / "notes.txt") == (None, None)
    monkeypatch.setenv("AGENT3_LSP_SERVER", _fake_cmd(tmp_path))
    monkeypatch.setenv("AGENT3_LSP", "off")
    assert lsp_diagnostics(f, ws) == []


def test_publish_diagnostics_and_didchange(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("AGENT3_LSP_SERVER", _fake_cmd(tmp_path))
    monkeypatch.setenv("AGENT3_LSP_TIMEOUT", "3")
    ws = tmp_path / "ws"
    ws.mkdir()
    f = ws / "a.py"
    f.write_text("x = 1\n", encoding="utf-8")
    assert lsp_diagnostics(f, ws) == []
    f.write_text("# BAD\n", encoding="utf-8")
    issues = lsp_diagnostics(f, ws)
    assert issues and "a.py:1:2: ERROR fake lsp error [FKE]" in issues[0]
    f.write_text("# GOOD\n", encoding="utf-8")
    assert lsp_diagnostics(f, ws) == []


def test_pull_diagnostics(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("AGENT3_LSP_SERVER", _fake_cmd(tmp_path, "--pull"))
    monkeypatch.setenv("AGENT3_LSP_TIMEOUT", "3")
    ws = tmp_path / "ws"
    ws.mkdir()
    f = ws / "a.py"
    f.write_text("# BAD\n", encoding="utf-8")
    issues = lsp_diagnostics(f, ws)
    assert issues and "fake lsp error" in issues[0]


def test_broken_server_degrades(tmp_path: Path, monkeypatch) -> None:
    srv = tmp_path / "broken.py"
    srv.write_text("import time; time.sleep(5)\n", encoding="utf-8")
    monkeypatch.setenv("AGENT3_LSP_SERVER", shlex.join([sys.executable, str(srv)]))
    monkeypatch.setenv("AGENT3_LSP_INIT_TIMEOUT", "0.2")
    ws = tmp_path / "ws"
    ws.mkdir()
    f = ws / "a.py"
    f.write_text("x = 1\n", encoding="utf-8")
    assert lsp_diagnostics(f, ws) == []


def test_middleware_appends_lsp_diagnostics(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("AGENT3_LSP_SERVER", _fake_cmd(tmp_path))
    monkeypatch.setenv("AGENT3_LSP_TIMEOUT", "3")
    monkeypatch.setenv("AGENT3_SHELL_LINT", "off")
    monkeypatch.delenv("AGENT3_CODE_LINT", raising=False)
    monkeypatch.delenv("AGENT3_LSP", raising=False)
    ws = tmp_path / "ws"
    ws.mkdir()
    mw = make_coding_assist_middleware(ws)

    def handler(req):
        args = req.tool_call["args"]
        (ws / str(args["file_path"]).lstrip("/")).write_text(
            args.get("content", ""), encoding="utf-8"
        )
        return ToolMessage(content="written", tool_call_id="call-1", name="tool")

    req = SimpleNamespace(
        tool_call={
            "name": "write_file",
            "args": {"file_path": "/a.py", "content": "# BAD\n"},
            "id": "call-1",
        }
    )
    res = mw.wrap_tool_call(req, handler)
    assert res.status == "success"
    assert "[agent3 lsp]" in res.content and "fake lsp error" in res.content


def test_error_init_missing_file_and_outside_workspace(tmp_path: Path, monkeypatch) -> None:
    ws = tmp_path / "ws"
    ws.mkdir()
    monkeypatch.setenv("AGENT3_LSP_SERVER", _fake_cmd(tmp_path))
    monkeypatch.setenv("AGENT3_LSP_TIMEOUT", "2")
    monkeypatch.delenv("AGENT3_LSP", raising=False)
    assert lsp_diagnostics(ws / "missing.py", ws) == []
    # diagnostics for a file outside the workspace use the absolute path
    other = tmp_path / "other"
    other.mkdir()
    f = other / "a.py"
    f.write_text("# BAD\n", encoding="utf-8")
    issues = lsp_diagnostics(f, ws)
    assert issues and str(f) in issues[0]
    close_lsp_sessions()
    close_lsp_sessions()  # idempotent


def test_server_error_on_initialize_degrades(tmp_path: Path, monkeypatch) -> None:
    ws = tmp_path / "ws"
    ws.mkdir()
    monkeypatch.setenv("AGENT3_LSP_SERVER", _fake_cmd(tmp_path, "--error-init"))
    monkeypatch.setenv("AGENT3_LSP_TIMEOUT", "2")
    monkeypatch.setenv("AGENT3_LSP_INIT_TIMEOUT", "2")
    f = ws / "a.py"
    f.write_text("x = 1\n", encoding="utf-8")
    assert lsp_diagnostics(f, ws) == []


def test_helpers_bad_timeout_and_bad_override(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("AGENT3_LSP_BAD_TIMEOUT", "not-a-number")
    assert L._timeout("AGENT3_LSP_BAD_TIMEOUT", 3.5) == 3.5
    monkeypatch.setenv("AGENT3_LSP_SERVER", "'unclosed quote")
    monkeypatch.setenv("PATH", str(tmp_path / "empty"))
    assert server_command(Path("a.py")) == (None, "python")
    # _format defaults for a bare diagnostic dict
    out = L._format(Path("/tmp/x.py"), Path("/ws"), [{}])
    assert out == ["/tmp/x.py:1:1: ERROR "]


def test_warnings_hidden_by_default(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("AGENT3_LSP_SERVER", _fake_cmd(tmp_path))
    monkeypatch.setenv("AGENT3_LSP_TIMEOUT", "3")
    monkeypatch.delenv("AGENT3_LSP", raising=False)
    monkeypatch.delenv("AGENT3_LSP_WARNINGS", raising=False)
    ws = tmp_path / "ws"
    ws.mkdir()
    f = ws / "a.py"
    f.write_text("# WARNME\n", encoding="utf-8")
    assert lsp_diagnostics(f, ws) == []
    monkeypatch.setenv("AGENT3_LSP_WARNINGS", "1")
    issues = lsp_diagnostics(f, ws)
    assert issues and "WARN fake lsp warning [FKW]" in issues[0]


def test_close_lsp_sessions_scopes_to_workspace(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("AGENT3_LSP_SERVER", _fake_cmd(tmp_path))
    monkeypatch.setenv("AGENT3_LSP_TIMEOUT", "3")
    w1 = tmp_path / "ws1"
    w2 = tmp_path / "ws2"
    w1.mkdir()
    w2.mkdir()
    for ws in (w1, w2):
        (ws / "a.py").write_text("x = 1\n", encoding="utf-8")
        assert lsp_diagnostics(ws / "a.py", ws) == []
    assert len(L._SESSIONS) == 2
    close_lsp_sessions(w1)
    assert len(L._SESSIONS) == 1
    assert next(iter(L._SESSIONS.values())).workspace == w2.resolve()
    close_lsp_sessions(w2)
    assert L._SESSIONS == {}


def test_lsp_navigation_definition_references_symbols(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("AGENT3_LSP_SERVER", _fake_cmd(tmp_path))
    monkeypatch.setenv("AGENT3_LSP_TIMEOUT", "3")
    monkeypatch.delenv("AGENT3_LSP", raising=False)
    ws = tmp_path / "ws"
    ws.mkdir()
    f = ws / "a.py"
    f.write_text("x = 1\n", encoding="utf-8")
    (ws / "b.py").write_text("y = 2\n", encoding="utf-8")
    assert L.lsp_definition(f, ws, 1, 1) == ["b.py:2:3"]
    refs = L.lsp_references(f, ws, 1, 1)
    assert refs == ["a.py:1:1", "a.py:3:5"]
    syms = L.lsp_symbols(f, ws)
    assert syms == ["foo (Function) @ a.py:2:1", "  bar (Method) @ a.py:4:5"]
