"""Unit tests for the execute_code child kernel (`agent3.tools._code_kernel`).

The kernel normally runs as a child process, so its own lines are invisible to the
coverage run that starts it; these tests import the module directly and drive its
line protocol over real pipes.
"""

from __future__ import annotations

import json
import os
import sys

import pytest

from agent3.tools import _code_kernel as K


def test_run_evaluates_trailing_expression_and_keeps_namespace() -> None:
    ns: dict = {"__name__": "__main__"}
    out, err, error = K._run("x = 2\nprint('hi')\nx * 21", ns)
    assert (out, err, error) == ("hi\n42\n", "", None)
    assert ns["x"] == 2


def test_run_swallows_exceptions_and_system_exit() -> None:
    ns: dict = {}
    out, _, error = K._run("raise ValueError('boom')", ns)
    assert out == "" and error is not None and "ValueError: boom" in error

    out, _, error = K._run("import sys\nsys.exit(3)", ns)
    assert out == "" and error == "SystemExit(3)"

    out, err, error = K._run("print('to stderr', file=__import__('sys').stderr)", ns)
    assert err == "to stderr\n" and error is None


def test_run_truncates_long_errors() -> None:
    ns: dict = {}
    _, _, error = K._run("raise RuntimeError('x' * 10000)", ns)
    assert error is not None and len(error) <= K._MAX_ERROR_CHARS


def test_install_tools_skips_non_identifiers() -> None:
    class Link:
        def call_tool(self, name, args):
            return f"{name}:{args}"

    ns: dict = {}
    K._install_tools(Link(), ns, ["web_search", "not an identifier", "1bad"])
    assert set(ns) == {"web_search"}
    fn = ns["web_search"]
    assert fn.__name__ == "web_search"
    assert "web_search" in fn.__doc__
    assert fn(query="x") == "web_search:{'query': 'x'}"


class _Pipe:
    """The child end of the kernel line protocol, backed by real pipes."""

    def __init__(self) -> None:
        req_r, self._req_w = os.pipe()
        self.resp_r, resp_w = os.pipe()
        self.link = K._Link(str(req_r), str(resp_w))

    def feed(self, *msgs: dict) -> None:
        """Write every parent message, then close the request pipe (EOF for the kernel)."""
        with os.fdopen(self._req_w, "w", encoding="utf-8") as w:
            for msg in msgs:
                w.write(json.dumps(msg) + "\n")
        self._req_w = None

    def sent(self) -> list[dict]:
        self.link.resp.close()  # child side done: give the reader its EOF
        with os.fdopen(self.resp_r, "r", encoding="utf-8") as r:
            return [json.loads(line) for line in r if line.strip()]

    def close(self) -> None:
        for fd in (self._req_w, self.resp_r):
            if fd is not None:
                try:
                    os.close(fd)
                except OSError:
                    pass


def test_link_recv_skips_blank_lines_and_reports_eof() -> None:
    pipe = _Pipe()
    try:
        pipe.feed({"id": "1", "code": "1+1"}, {"type": "shutdown"})
        assert pipe.link.recv() == {"id": "1", "code": "1+1"}
        assert pipe.link.recv() == {"type": "shutdown"}
        assert pipe.link.recv() is None
    finally:
        pipe.close()


def test_link_call_tool_round_trip() -> None:
    pipe = _Pipe()
    try:
        pipe.feed(
            {"type": "tool_result", "call_id": "c1", "content": "ok"},
            {"type": "tool_result", "call_id": "c2", "content": "bad", "is_error": True},
        )
        assert pipe.link.call_tool("web_search", {"query": "x"}) == "ok"
        with pytest.raises(RuntimeError, match="bad"):
            pipe.link.call_tool("web_search", {"query": "y"})
        assert pipe.sent() == [
            {"type": "tool_call", "call_id": "c1", "name": "web_search", "args": {"query": "x"}},
            {"type": "tool_call", "call_id": "c2", "name": "web_search", "args": {"query": "y"}},
        ]
    finally:
        pipe.close()


def test_link_call_tool_when_parent_closes() -> None:
    pipe = _Pipe()
    try:
        pipe.feed()
        with pytest.raises(RuntimeError, match="parent closed"):
            pipe.link.call_tool("web_search", {})
    finally:
        pipe.close()


def test_main_serves_requests_until_shutdown(monkeypatch: pytest.MonkeyPatch) -> None:
    req_r, req_w = os.pipe()
    resp_r, resp_w = os.pipe()
    monkeypatch.setattr(sys, "argv", ["_code_kernel.py", str(req_r), str(resp_w)])
    with os.fdopen(req_w, "w", encoding="utf-8") as w:
        w.write(json.dumps({"id": "1", "code": "40 + 2", "tools": ["web_search"]}) + "\n")
        w.write(json.dumps({"type": "shutdown"}) + "\n")
    K.main()
    with os.fdopen(resp_r, "r", encoding="utf-8") as r:
        rows = [json.loads(line) for line in r if line.strip()]
    assert rows == [{"id": "1", "type": "result", "stdout": "42\n", "stderr": "", "error": None}]


def test_main_requires_two_fds(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sys, "argv", ["_code_kernel.py"])
    with pytest.raises(SystemExit, match="usage"):
        K.main()
