"""Tests for the A2A v1.0 server (real HTTP on an ephemeral port, fake processor)."""

from __future__ import annotations

import json
import threading
import urllib.request

from agent3.channels.a2a import A2AServer, build_agent_card, extract_context_id, extract_text


class FakeProcessor:
    def __init__(self) -> None:
        self.calls: list[tuple[str, str]] = []

    def _run_turn(self, key: str, text: str) -> str:
        self.calls.append((key, text))
        return f"pong: {text}"


def _start(token: str | None = "tok") -> tuple[A2AServer, str, threading.Thread]:
    proc = FakeProcessor()
    card = build_agent_card("http://127.0.0.1:1", auth_required=bool(token))
    server = A2AServer(("127.0.0.1", 0), proc, card, token)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    host, port = server.server_address[:2]
    return server, f"http://{host}:{port}", thread


def _post(url: str, payload: dict, token: str | None = "tok") -> dict:
    headers = {"Content-Type": "application/json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    req = urllib.request.Request(
        url, data=json.dumps(payload).encode(), headers=headers, method="POST"
    )
    with urllib.request.urlopen(req, timeout=10) as resp:
        return json.loads(resp.read().decode())


def test_card_and_helpers() -> None:
    card = build_agent_card("http://127.0.0.1:9910")
    iface = card["supportedInterfaces"][0]
    assert iface["protocolBinding"] == "JSONRPC" and iface["url"] == "http://127.0.0.1:9910/a2a"
    assert card["skills"] and card["security"] == [{"bearer": []}]
    params = {
        "message": {
            "role": "ROLE_USER",
            "parts": [{"text": "hello"}],
            "contextId": "ctx-1",
            "messageId": "m1",
        }
    }
    assert extract_text(params) == "hello"
    assert extract_context_id(params) == "ctx-1"
    assert extract_context_id({"message": {"parts": []}}, "abcdef123456") == "ctx-abcdef123456"


def test_send_message_roundtrip_and_auth() -> None:
    server, base, _ = _start("tok")
    try:
        with urllib.request.urlopen(base + "/.well-known/agent-card.json", timeout=10) as resp:
            card = json.loads(resp.read().decode())
        assert card["name"] == "agent3"

        body = {
            "jsonrpc": "2.0",
            "id": "1",
            "method": "SendMessage",
            "params": {
                "message": {
                    "role": "ROLE_USER",
                    "parts": [{"text": "hi"}],
                    "contextId": "ctx-9",
                    "messageId": "m",
                }
            },
        }
        out = _post(base + "/a2a", body)
        task = out["result"]["task"]
        assert task["status"]["state"] == "TASK_STATE_COMPLETED"
        assert task["artifacts"][0]["parts"][0]["text"] == "pong: hi"
        # second message with the same contextId continues the same agent session
        body["params"]["message"]["parts"] = [{"text": "again"}]
        _post(base + "/a2a", body)
        assert server.processor.calls == [("a2a:ctx-9", "hi"), ("a2a:ctx-9", "again")]

        # tasks/get
        got = _post(
            base + "/a2a",
            {"jsonrpc": "2.0", "id": 2, "method": "tasks/get", "params": {"id": task["id"]}},
        )
        assert got["result"]["task"]["id"] == task["id"]

        # bad token → 401
        try:
            _post(base + "/a2a", body, token="wrong")
            raise AssertionError("expected 401")
        except urllib.error.HTTPError as exc:
            assert exc.code == 401
    finally:
        server.shutdown()
        server.server_close()
