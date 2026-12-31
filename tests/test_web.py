"""Web UI tests: stdlib HTTP server + JSON API (no real model)."""

from __future__ import annotations

import threading
import time
from pathlib import Path

import httpx
import pytest

from agent3.channels.web import WebApp, WebApprover, make_handler, make_web_processor


class FakeProc:
    model = "deepseek-flash"
    security = "standard"

    def __init__(self, out: Path, hook=None) -> None:
        self.output_dir = out
        self.hook = hook
        self.calls: list[tuple[str, str]] = []

    def _run_turn(self, key: str, text: str) -> str:
        self.calls.append((key, text))
        if self.hook is not None:
            return self.hook(key, text)
        return f"echo:{text}"


@pytest.fixture
def srv(tmp_path: Path):
    proc = FakeProc(tmp_path)
    approver = WebApprover(timeout=5.0)
    app = WebApp(proc, approver=approver, model=proc.model, security=proc.security)
    httpd = __import__("http.server", fromlist=["ThreadingHTTPServer"]).ThreadingHTTPServer(
        ("127.0.0.1", 0), make_handler(app, "")
    )
    t = threading.Thread(target=httpd.serve_forever, daemon=True)
    t.start()
    base = f"http://127.0.0.1:{httpd.server_address[1]}"
    try:
        yield base, app, proc, approver
    finally:
        httpd.shutdown()
        httpd.server_close()


def _wait_done(
    client: httpx.Client,
    base: str,
    session: str = "web:t",
    timeout: float = 5.0,
    headers: dict | None = None,
) -> dict:
    t0 = time.time()
    while time.time() - t0 < timeout:
        st = client.get(f"{base}/api/state", params={"session": session}, headers=headers).json()
        if not st["running"]:
            return st
        time.sleep(0.05)
    raise AssertionError("turn did not finish")


def test_index_and_info(srv) -> None:
    base, _app, _proc, _ = srv
    with httpx.Client() as c:
        r = c.get(base + "/")
        assert r.status_code == 200 and "agent³" in r.text and "/api/state" in r.text
        info = c.get(base + "/api/info").json()
        assert (
            info["model"] == "deepseek-flash"
            and info["security"] == "standard"
            and "version" in info
        )
        assert c.get(base + "/nope").status_code == 404


def test_chat_turn_and_busy(srv) -> None:
    base, _app, proc, _ = srv
    with httpx.Client() as c:
        r = c.post(base + "/api/chat", json={"session": "web:t", "message": "hi"})
        assert r.status_code == 202 and r.json()["ok"] is True
        st = _wait_done(c, base)
        assert st["answer"] == "echo:hi" and st["answer_seq"] >= 1 and st["approval"] is None
        assert proc.calls == [("web:t", "hi")]

        # busy guard
        def slow(key, text):
            time.sleep(0.4)
            return "slow"

        proc.hook = slow
        assert (
            c.post(base + "/api/chat", json={"session": "web:t", "message": "one"}).status_code
            == 202
        )
        r2 = c.post(base + "/api/chat", json={"session": "web:t", "message": "two"})
        assert r2.status_code == 409 and "busy" in r2.json()["error"]
        _wait_done(c, base)

        # empty message
        assert (
            c.post(base + "/api/chat", json={"session": "web:t", "message": "  "}).status_code
            == 409
        )


def test_approval_flow(srv) -> None:
    base, _app, proc, approver = srv

    def hook(key, text):
        ok = approver.ask("execute", {"command": "curl http://x"}, "network egress")
        return f"approved={ok}"

    proc.hook = hook
    with httpx.Client() as c:
        assert (
            c.post(base + "/api/chat", json={"session": "web:a", "message": "go"}).status_code
            == 202
        )
        t0 = time.time()
        while time.time() - t0 < 3:
            st = c.get(base + "/api/state", params={"session": "web:a"}).json()
            if st["approval"]:
                break
            time.sleep(0.05)
        assert st["approval"] and st["approval"]["tool"] == "execute"
        assert "curl http://x" in st["approval"]["summary"]
        r = c.post(base + "/api/approve", json={"session": "web:a", "allow": True}).json()
        assert r["ok"] is True
        st = _wait_done(c, base, "web:a")
        assert st["answer"] == "approved=True" and st["approval"] is None

    # deny path via the approver directly
    def deny_hook(key, text):
        return f"approved={approver.ask('execute', {'command': 'wget x'}, 'egress')}"

    proc.hook = deny_hook
    with httpx.Client() as c:
        c.post(base + "/api/chat", json={"session": "web:d", "message": "go"})
        t0 = time.time()
        while time.time() - t0 < 3:
            st = c.get(base + "/api/state", params={"session": "web:d"}).json()
            if st["approval"]:
                break
            time.sleep(0.05)
        assert st["approval"]
        assert (
            c.post(base + "/api/approve", json={"session": "web:d", "allow": False}).json()["ok"]
            is True
        )
        st = _wait_done(c, base, "web:d")
        assert st["answer"] == "approved=False"


def test_errors_and_token_auth(tmp_path: Path) -> None:
    class Boom(FakeProc):
        def _run_turn(self, key: str, text: str) -> str:
            raise RuntimeError("boom")

    proc = Boom(tmp_path)
    app = WebApp(proc, model="m", security="standard")
    httpd = __import__("http.server", fromlist=["ThreadingHTTPServer"]).ThreadingHTTPServer(
        ("127.0.0.1", 0), make_handler(app, "s3cret")
    )
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{httpd.server_address[1]}"
    try:
        with httpx.Client() as c:
            assert c.get(base + "/").status_code == 401
            assert c.get(base + "/", params={"token": "s3cret"}).status_code == 200
            h = {"X-Agent3-Token": "s3cret"}
            r = c.post(base + "/api/chat", headers=h, json={"session": "web:e", "message": "hi"})
            assert r.status_code == 202
            st = _wait_done(c, base, "web:e", headers=h)
            assert "RuntimeError: boom" in st["error"] and st["error_seq"] == 1
    finally:
        httpd.shutdown()
        httpd.server_close()


def test_make_web_processor_approver(tmp_path: Path) -> None:
    approver = WebApprover(timeout=1.0)
    proc = make_web_processor(approver=approver, output_dir=tmp_path)
    assert proc._make_approver("k") == approver.ask  # type: ignore[attr-defined]
    auto = make_web_processor(approver=approver, output_dir=tmp_path, auto_approve=True)
    assert auto._make_approver("k")("execute", {}, "x") is True  # type: ignore[attr-defined]


def test_cmd_web_wires_arguments(monkeypatch, tmp_path: Path) -> None:
    from agent3 import cli
    from agent3.channels import web as web_mod

    seen: dict = {}
    monkeypatch.setattr(web_mod, "serve_web", lambda **kw: seen.update(kw))
    assert (
        cli.main(["web", "--port", "8799", "--yes", "--token", "abc", "--output", str(tmp_path)])
        == 0
    )
    assert seen["port"] == 8799 and seen["auto_approve"] is True and seen["token"] == "abc"
    assert seen["host"] == "127.0.0.1" and str(seen["output_dir"]).endswith(str(tmp_path))
