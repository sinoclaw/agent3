"""A2A client tests against a real local A2AServer (ephemeral port)."""

from __future__ import annotations

import json
import threading
from pathlib import Path

import pytest

from agent3.channels import a2aclient
from agent3.channels.a2a import A2AServer, build_agent_card


class FakeProcessor:
    def __init__(self) -> None:
        self.calls: list[tuple[str, str]] = []

    def _run_turn(self, key: str, text: str) -> str:
        self.calls.append((key, text))
        return f"hermes says: {text}"


def _server(token: str = "tok") -> tuple[A2AServer, str]:
    card = build_agent_card("http://127.0.0.1:1")
    server = A2AServer(("127.0.0.1", 0), FakeProcessor(), card, token)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    host, port = server.server_address[:2]
    return server, f"http://{host}:{port}"


def test_load_peers_and_call(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    server, base = _server("tok")
    try:
        peers_file = tmp_path / "peers.json"
        peers_file.write_text(
            json.dumps({"hermes": {"url": base, "token": "tok", "description": "the boss"}})
        )
        monkeypatch.setattr(a2aclient, "PEERS_FILE", peers_file)
        monkeypatch.delenv("AGENT3_A2A_PEERS", raising=False)
        peers = a2aclient.load_peers()
        assert peers["hermes"]["url"] == base

        text, state, _ctx = a2aclient.call_peer("hermes", "ping", context_id="ctx-1")
        assert text == "hermes says: ping" and state == "TASK_STATE_COMPLETED"

        tools = {t.name: t for t in a2aclient.make_a2a_tools()}
        assert "hermes" in tools["a2a_peers"].invoke({})
        assert "hermes says: hi" in tools["a2a_call"].invoke({"agent": "hermes", "message": "hi"})
        assert "unknown A2A peer" in tools["a2a_call"].invoke({"agent": "nobody", "message": "hi"})
        assert "hermes" in tools["a2a_discover"].invoke({"url": base}) or "agent3" in tools[
            "a2a_discover"
        ].invoke({"url": base})
    finally:
        server.shutdown()
        server.server_close()


def test_bad_token_raises_permission_error(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    server, base = _server("right")
    try:
        peers_file = tmp_path / "peers.json"
        peers_file.write_text(json.dumps({"hermes": {"url": base, "token": "wrong"}}))
        monkeypatch.setattr(a2aclient, "PEERS_FILE", peers_file)
        with pytest.raises(PermissionError):
            a2aclient.call_peer("hermes", "ping")
    finally:
        server.shutdown()
        server.server_close()
