"""HTTP API server (`agent3 serve`): OpenAI-compatible + native endpoints, auth, SSE, paused."""

from __future__ import annotations

import json
import threading
import time
from http.server import ThreadingHTTPServer
from pathlib import Path

import httpx
import pytest

from agent3.channels import serve as S
from agent3.core import switch


class FakeProcessor:
    model = "fake/model"

    def __init__(self, output_dir: Path) -> None:
        self.output_dir = output_dir
        self.calls: list[tuple[str, str]] = []

    def _run_turn(self, key: str, text: str) -> str:
        self.calls.append((key, text))
        if "boom" in text:
            raise ValueError("kaboom detail")
        return f"ANSWER[{key}]: {text}"


@pytest.fixture()
def server(tmp_path: Path):
    out = tmp_path / "runs"
    (out / "sessions" / "s1").mkdir(parents=True)
    rows = [
        {
            "ts": time.time() - 5,
            "session": "s1",
            "model": "fake/model",
            "prompt_tokens": 4,
            "completion_tokens": 2,
            "cost_cny": 0.01,
            "tool_calls": 0,
        },
        {
            "ts": time.time() - 1,
            "session": "serve:default",
            "model": "fake/model",
            "prompt_tokens": 3,
            "completion_tokens": 1,
            "cost_cny": 0.02,
            "tool_calls": 1,
            "error": "x",
        },
    ]
    (out / "ledger.jsonl").write_text(
        "\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8"
    )
    proc = FakeProcessor(out)
    api = S.ServeApi(proc, model="fake/model", security="standard", token="tok")
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), S.make_handler(api, "tok"))
    httpd.daemon_threads = True
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{httpd.server_address[1]}"
    try:
        yield base, proc
    finally:
        httpd.shutdown()
        httpd.server_close()


def test_health_auth_models_info(server) -> None:
    base, _proc = server
    with httpx.Client(timeout=10) as c:
        r = c.get(f"{base}/health")
        assert r.status_code == 200 and r.json()["ok"] is True
        assert "version" in r.json() and r.json()["model"] == "fake/model"
        for path in ("/v1/models", "/api/info", "/api/sessions", "/health/no"):
            if path == "/health/no":
                continue
            r = c.get(f"{base}{path}")
            assert r.status_code == 401 and r.json()["error"] == "unauthorized"
        hdr = {"Authorization": "Bearer wrong"}
        assert c.get(f"{base}/api/info", headers=hdr).status_code == 401
        hdr = {"Authorization": "Bearer tok"}
        r = c.get(f"{base}/v1/models", headers=hdr)
        assert r.status_code == 200 and r.json()["data"][0]["id"] == "fake/model"
        r = c.get(f"{base}/api/info", headers=hdr)
        d = r.json()
        assert d["ok"] and d["auth_required"] is True and d["model"] == "fake/model"
        assert d["sessions"] == 1
        r = c.get(f"{base}/api/sessions", headers={"X-Agent3-Token": "tok"})
        s = r.json()
        assert s["total"]["turns"] == 2
        ids = [x["id"] for x in s["sessions"]]
        assert ids == ["serve:default", "s1"]
        assert s["sessions"][0]["turns"] == 1 and s["sessions"][0]["cost_cny"] == 0.02
        assert c.get(f"{base}/x", headers=hdr).status_code == 404


def test_chat_completions_native_and_stream(server) -> None:
    base, proc = server
    hdr = {"Authorization": "Bearer tok"}
    with httpx.Client(timeout=10) as c:
        body = {
            "model": "m",
            "messages": [
                {"role": "system", "content": "be brief"},
                {"role": "user", "content": "hello"},
            ],
        }
        r = c.post(f"{base}/v1/chat/completions", json=body, headers=hdr)
        assert r.status_code == 200
        d = r.json()
        assert d["object"] == "chat.completion" and d["model"] == "m"
        assert d["choices"][0]["message"] == {
            "role": "assistant",
            "content": "ANSWER[serve:default]: [client system] be brief\n\nhello",
        }
        assert d["choices"][0]["finish_reason"] == "stop"
        assert d["x_agent3_session"] == "serve:default"
        assert proc.calls[-1][0] == "serve:default"
        # session from header and from body; content parts list
        r = c.post(
            f"{base}/v1/chat/completions",
            json={
                "messages": [
                    {
                        "role": "user",
                        "content": [
                            {"type": "text", "text": "part1"},
                            {"type": "image_url", "image_url": {"url": "x"}},
                        ],
                    }
                ]
            },
            headers={**hdr, "X-Agent3-Session": "qq-main:u1"},
        )
        assert r.status_code == 200 and "part1" in r.json()["choices"][0]["message"]["content"]
        assert proc.calls[-1][0] == "qq-main:u1"
        r = c.post(
            f"{base}/v1/chat/completions",
            json={"session": "s:body", "messages": [{"role": "user", "content": "hi"}]},
            headers=hdr,
        )
        assert r.status_code == 200 and proc.calls[-1][0] == "s:body"
        # streaming SSE framing
        r = c.post(
            f"{base}/v1/chat/completions",
            json={"messages": [{"role": "user", "content": "streamme"}], "stream": True},
            headers=hdr,
        )
        assert r.status_code == 200 and r.headers["content-type"].startswith("text/event-stream")
        lines = [ln for ln in r.text.splitlines() if ln.startswith("data: ")]
        assert lines[-1] == "data: [DONE]"
        chunks = [json.loads(ln[6:]) for ln in lines[:-1]]
        assert chunks[0]["object"] == "chat.completion.chunk"
        assert "streamme" in chunks[0]["choices"][0]["delta"]["content"]
        assert chunks[-1]["choices"][0]["finish_reason"] == "stop"
        # native /api/turn
        r = c.post(f"{base}/api/turn", json={"session": "s:t", "message": "native hi"}, headers=hdr)
        assert r.status_code == 200
        n = r.json()
        assert (
            n["ok"] and n["session"] == "s:t" and "native hi" in n["answer"] and n["elapsed_s"] >= 0
        )
        # validation errors
        assert (
            c.post(
                f"{base}/v1/chat/completions",
                content=b"{bad",
                headers={**hdr, "Content-Type": "application/json"},
            ).status_code
            == 400
        )
        r = c.post(f"{base}/v1/chat/completions", json={"messages": []}, headers=hdr)
        assert r.status_code == 400 and "non-empty" in r.json()["error"]
        r = c.post(
            f"{base}/v1/chat/completions",
            json={"messages": [{"role": "user", "content": ""}]},
            headers=hdr,
        )
        assert r.status_code == 400 and "no user message" in r.json()["error"]
        r = c.post(
            f"{base}/v1/chat/completions",
            json={"session": "bad session!", "messages": [{"role": "user", "content": "x"}]},
            headers=hdr,
        )
        assert r.status_code == 400 and "invalid session" in r.json()["error"]
        r = c.post(f"{base}/api/turn", json={"message": "   "}, headers=hdr)
        assert r.status_code == 400 and "missing message" in r.json()["error"]
        # oversized body → 413
        r = c.post(
            f"{base}/api/turn",
            content=b"x" * (S.MAX_BODY_BYTES + 1),
            headers={**hdr, "Content-Type": "application/json"},
        )
        assert r.status_code == 413
        # turn failure → 500 generic (no internals leaked)
        r = c.post(f"{base}/api/turn", json={"message": "boom"}, headers=hdr)
        assert r.status_code == 500 and r.json()["error"] == "turn failed (ValueError)"
        assert "kaboom" not in r.text
        # paused switch → 503 and no turn
        switch.pause(reason="maintenance", by="test")
        n0 = len(proc.calls)
        r = c.post(f"{base}/api/turn", json={"message": "hi"}, headers=hdr)
        assert r.status_code == 503 and r.json()["error"] == "paused"
        r = c.post(
            f"{base}/v1/chat/completions",
            json={"messages": [{"role": "user", "content": "hi"}]},
            headers=hdr,
        )
        assert r.status_code == 503 and len(proc.calls) == n0
        switch.resume(by="test")


def test_serve_api_startup_token_rules_and_cli(tmp_path: Path, monkeypatch) -> None:
    proc = FakeProcessor(tmp_path / "r")
    # non-loopback without token is refused before binding anything
    with pytest.raises(
        RuntimeError, match="refusing to bind a non-loopback address without a token"
    ):
        S.serve_api(proc, host="0.0.0.0", port=0, token="")
    captured: dict = {}
    th = threading.Thread(
        target=S.serve_api,
        args=(proc,),
        kwargs={
            "host": "127.0.0.1",
            "port": 0,
            "token": "",
            "ready_callback": lambda h: captured.update(h=h),
        },
        daemon=True,
    )
    th.start()
    deadline = time.time() + 5
    while "h" not in captured and time.time() < deadline:
        time.sleep(0.01)
    httpd = captured["h"]
    try:
        base = f"http://127.0.0.1:{httpd.server_address[1]}"
        with httpx.Client(timeout=10) as c:
            assert c.get(f"{base}/health").status_code == 200
            # no token configured on loopback → open
            assert c.get(f"{base}/api/info").status_code == 200
    finally:
        httpd.shutdown()
        httpd.server_close()

    # CLI wiring: builds processor and passes args to serve_api
    from agent3 import cli
    from agent3.channels import serve as serve_mod

    seen: dict = {}

    def fake_serve(processor, **kw):
        seen.update(processor=processor, **kw)

    monkeypatch.setattr(serve_mod, "serve_api", fake_serve)
    rc = cli.main(
        [
            "serve",
            "--host",
            "127.0.0.1",
            "--port",
            "8777",
            "--token",
            "tok",
            "--model",
            "m",
            "--output",
            str(tmp_path / "cliout"),
            "--yes",
            "--security",
            "standard",
            "--allow-path",
            str(tmp_path),
        ]
    )
    assert rc == 0
    assert seen["host"] == "127.0.0.1" and seen["port"] == 8777 and seen["token"] == "tok"
    assert seen["model"] == "m" and seen["security"] == "standard"
    assert seen["processor"].auto_approve is True
    assert seen["processor"].model == "m"
    assert "serve" in cli._COMMANDS
