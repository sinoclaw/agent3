"""A2A server HTTP edge cases + client error branches (ephemeral local server)."""

from __future__ import annotations

import json
import threading
import uuid
from pathlib import Path

import httpx
import pytest

from agent3.channels import a2a, a2aclient
from agent3.channels.a2a import A2AServer, build_agent_card
from agent3.infra import http


class FakeProcessor:
    def __init__(self, fail: bool = False) -> None:
        self.fail = fail
        self.calls: list[tuple[str, str]] = []

    def _run_turn(self, key: str, text: str) -> str:
        self.calls.append((key, text))
        if self.fail:
            raise RuntimeError("processor exploded")
        return "" if text == "empty-answer" else f"echo:{text}"


def _server(token: str | None = "tok", fail: bool = False) -> tuple[A2AServer, str]:
    card = build_agent_card("http://127.0.0.1:1", auth_required=bool(token))
    server = A2AServer(("127.0.0.1", 0), FakeProcessor(fail=fail), card, token)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    host, port = server.server_address[:2]
    return server, f"http://{host}:{port}"


def _post(url: str, payload: object, token: str | None = "tok") -> httpx.Response:
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    content = payload if isinstance(payload, (bytes, str)) else json.dumps(payload)
    return httpx.post(url, content=content, headers=headers, timeout=10)


def test_get_routes_card_health_404() -> None:
    server, base = _server()
    try:
        r = httpx.get(base + "/.well-known/agent-card.json", timeout=10)
        assert r.status_code == 200 and r.json()["name"] == "agent3"
        assert httpx.get(base + "/.well-known/agent.json", timeout=10).status_code == 200
        h = httpx.get(base + "/health", timeout=10)
        assert h.status_code == 200 and h.json() == {"ok": True, "name": "agent3"}
        assert httpx.get(base + "/nope", timeout=10).status_code == 404
        assert httpx.get(base + "/health?x=1", timeout=10).status_code == 200  # query stripped
    finally:
        server.shutdown()
        server.server_close()


def test_post_auth_json_and_method_errors() -> None:
    server, base = _server()
    try:
        assert (
            _post(base + "/other", {"jsonrpc": "2.0", "id": 1, "method": "SendMessage"}).status_code
            == 404
        )
        assert _post(base + "/a2a", {"jsonrpc": "2.0", "id": 1}, token=None).status_code == 401
        assert _post(base + "/a2a", {"jsonrpc": "2.0", "id": 1}, token="wrong").status_code == 401
        assert _post(base + "/a2a", "{not-json").status_code == 400

        bad_method = _post(base + "/a2a", {"jsonrpc": "2.0", "id": 7, "method": "Nope"}).json()
        assert bad_method["id"] == 7 and bad_method["error"]["code"] == -32601

        missing = _post(
            base + "/a2a",
            {"jsonrpc": "2.0", "id": 8, "method": "tasks/get", "params": {"id": "nope"}},
        ).json()
        assert missing["error"]["code"] == -32001
    finally:
        server.shutdown()
        server.server_close()


def test_send_message_variants_and_tasks_get() -> None:
    server, base = _server()
    try:
        # message/send with message contextId; task completed, artifact present
        payload = {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "message/send",
            "params": {
                "message": {
                    "role": "ROLE_USER",
                    "messageId": "m" + uuid.uuid4().hex[:8],
                    "contextId": "ctx-A",
                    "parts": [{"text": "hello"}, {"text": ""}, "not-a-dict", {"no_text": 1}],
                }
            },
        }
        res = _post(base + "/a2a", payload).json()["result"]
        task = res["task"]
        assert task["status"]["state"] == "TASK_STATE_COMPLETED"
        assert task["contextId"] == "ctx-A"
        assert task["artifacts"][0]["parts"][0]["text"] == "echo:hello"
        assert server.processor.calls[-1] == ("a2a:ctx-A", "hello")

        # legacy SendMessage with top-level contextId
        payload2 = {
            "jsonrpc": "2.0",
            "id": 2,
            "method": "SendMessage",
            "params": {"contextId": "top-ctx", "message": {"parts": [{"text": "legacy"}]}},
        }
        task2 = _post(base + "/a2a", payload2).json()["result"]["task"]
        assert task2["contextId"] == "top-ctx" and server.processor.calls[-1][0] == "a2a:top-ctx"

        # empty text → failed task without calling processor
        n_before = len(server.processor.calls)
        payload3 = {
            "jsonrpc": "2.0",
            "id": 3,
            "method": "SendMessage",
            "params": {"message": {"messageId": "mid123", "parts": [{"text": "   "}]}},
        }
        task3 = _post(base + "/a2a", payload3).json()["result"]["task"]
        assert task3["status"]["state"] == "TASK_STATE_FAILED"
        assert task3["status"]["message"]["parts"][0]["text"] == "empty message"
        assert task3["contextId"] == "ctx-mid123"
        assert len(server.processor.calls) == n_before

        # empty answer → "(no answer)"
        payload4 = {
            "jsonrpc": "2.0",
            "id": 4,
            "method": "SendMessage",
            "params": {"message": {"contextId": "ctx-E", "parts": [{"text": "empty-answer"}]}},
        }
        task4 = _post(base + "/a2a", payload4).json()["result"]["task"]
        assert task4["artifacts"][0]["parts"][0]["text"] == "(no answer)"

        # tasks/get returns a stored task; also accepts taskId param
        got = _post(
            base + "/a2a",
            {"jsonrpc": "2.0", "id": 5, "method": "tasks/get", "params": {"taskId": task["id"]}},
        ).json()
        assert got["result"]["task"]["id"] == task["id"]
    finally:
        server.shutdown()
        server.server_close()


def test_send_message_processor_exception() -> None:
    server, base = _server(fail=True)
    try:
        payload = {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "SendMessage",
            "params": {"message": {"contextId": "ctx-F", "parts": [{"text": "boom"}]}},
        }
        task = _post(base + "/a2a", payload).json()["result"]["task"]
        assert task["status"]["state"] == "TASK_STATE_FAILED"
        assert (
            "error: RuntimeError: processor exploded"
            in task["status"]["message"]["parts"][0]["text"]
        )
    finally:
        server.shutdown()
        server.server_close()


def test_no_token_server_accepts_without_auth() -> None:
    server, base = _server(token=None)
    try:
        payload = {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "SendMessage",
            "params": {"message": {"contextId": "ctx-N", "parts": [{"text": "x"}]}},
        }
        assert _post(base + "/a2a", payload, token=None).status_code == 200
        assert "securitySchemes" not in server.card
    finally:
        server.shutdown()
        server.server_close()


def test_helpers_extract_and_build_task() -> None:
    assert (
        a2a.extract_text(
            {"message": {"parts": [{"text": "a"}, {"text": ""}, "bad", {"text": "b"}]}}
        )
        == "a\nb"
    )
    assert a2a.extract_text({}) == ""
    assert a2a.extract_context_id({"message": {"contextId": "c1"}}) == "c1"
    assert a2a.extract_context_id({"contextId": "c2"}) == "c2"
    assert a2a.extract_context_id({}, "abcdef0123456789xyz") == "ctx-abcdef0123456789"
    random_ctx = a2a.extract_context_id({})
    assert random_ctx.startswith("ctx-") and len(random_ctx) == 20

    t = a2a.build_task("t1", "c", a2a.STATE_FAILED, "nope")
    assert "artifacts" not in t and t["status"]["message"]["parts"][0]["text"] == "nope"
    t2 = a2a.build_task("t1", "c", a2a.STATE_COMPLETED, "ok")
    assert t2["artifacts"] and t2["status"]["message"]["role"] == a2a.ROLE_AGENT

    card = a2a.build_agent_card("http://x/", name="n", description="d", auth_required=False)
    assert card["url"] == "http://x/a2a" and card["description"] == "d" and "security" not in card
    assert card["supportedInterfaces"][0]["url"] == "http://x/a2a"


def test_load_token_precedence(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr(a2a.os, "environ", {"AGENT3_A2A_TOKEN": "envtok"})
    assert a2a._load_token("argtok", None) == "argtok"
    assert a2a._load_token(None, None) == "envtok"
    monkeypatch.setattr(a2a.os, "environ", {})
    f = tmp_path / "tok"
    f.write_text(" filetok \n")
    assert a2a._load_token(None, str(f)) == "filetok"
    assert a2a._load_token(None, str(tmp_path / "missing")) is None


def test_serve_refuses_non_loopback_without_token(monkeypatch) -> None:
    monkeypatch.setattr(a2a, "_load_token", lambda t, f: None)
    with pytest.raises(SystemExit, match="non-loopback"):
        a2a.serve(FakeProcessor(), host="0.0.0.0", port=1)


def test_serve_builds_card_and_runs(monkeypatch) -> None:
    seen: dict = {}

    class FakeServer:
        def __init__(self, addr, processor, card, token, peer_tokens=None, peer_profiles=None):
            seen.update(
                addr=addr,
                card=card,
                token=token,
                peer_tokens=peer_tokens,
                peer_profiles=peer_profiles,
            )

        def serve_forever(self):
            seen["served"] = True

    monkeypatch.setattr(a2a, "A2AServer", FakeServer)
    monkeypatch.setattr(a2a, "_load_token", lambda t, f: "tok")
    a2a.serve(FakeProcessor(), host="127.0.0.1", port=1234, public_url="http://pub:1")
    assert seen["served"] and seen["token"] == "tok" and seen["card"]["url"] == "http://pub:1/a2a"


# ---- client error branches ----------------------------------------------------


def test_client_http_error_mapping(monkeypatch) -> None:
    def _raise(exc):
        def fake_post(*a, **k):
            raise exc

        return fake_post

    monkeypatch.setattr(a2aclient.http, "post", _raise(http.HttpError("POST", "u", 401, "no")))
    with pytest.raises(PermissionError, match="401 unauthorized"):
        a2aclient.send_message("http://x", "hi")

    monkeypatch.setattr(
        a2aclient.http, "post", _raise(http.HttpError("POST", "u", 403, "denied body"))
    )
    with pytest.raises(PermissionError, match="403 forbidden"):
        a2aclient.send_message("http://x", "hi")

    monkeypatch.setattr(a2aclient.http, "post", _raise(http.HttpError("POST", "u", 500, "oops")))
    with pytest.raises(http.HttpError):
        a2aclient.send_message("http://x", "hi")

    class _Resp:
        def json(self):
            return {"error": {"code": -32000, "message": "bad thing"}}

    monkeypatch.setattr(a2aclient.http, "post", lambda *a, **k: _Resp())
    with pytest.raises(RuntimeError, match="A2A error -32000: bad thing"):
        a2aclient.send_message("http://x", "hi")


def test_client_reply_shapes_and_tools(monkeypatch) -> None:
    assert a2aclient.extract_reply({}) == ("{}", "", "")
    msg_only = {"message": {"contextId": "c", "parts": [{"text": "he"}, {"text": "llo"}, {"x": 1}]}}
    assert a2aclient.extract_reply(msg_only) == ("hello", "message", "c")
    art_only = {
        "task": {
            "contextId": "c2",
            "status": {"state": "S"},
            "artifacts": [{"parts": [{"text": "art"}]}],
        }
    }
    assert a2aclient.extract_reply(art_only) == ("art", "S", "c2")
    status_msg = {
        "task": {"status": {"state": "ok", "message": {"parts": [{"text": "from-status"}]}}}
    }
    assert a2aclient.extract_reply(status_msg) == ("from-status", "ok", "")

    # peers table: string form, dict form, bad JSON env fallback, non-URL entries dropped
    monkeypatch.setenv("AGENT3_A2A_PEERS", "{bad json")
    f = Path("/tmp/a2a_peers_probe.json")
    f.write_text(
        json.dumps(
            {
                "a": "http://a/",
                "b": {"url": "http://b/", "token": "t", "description": "d"},
                "c": {"token": "x"},
            }
        )
    )
    peers = a2aclient.load_peers(f)
    assert (
        peers["a"] == {"url": "http://a/", "token": ""}
        and peers["b"]["url"] == "http://b"
        and peers["b"]["description"] == "d"
        and "c" not in peers
    )
    monkeypatch.setenv("AGENT3_A2A_PEERS", json.dumps({"envpeer": {"url": "http://e"}}))
    assert "envpeer" in a2aclient.load_peers(None)

    tools = a2aclient.make_a2a_tools()
    by = {t.name: t for t in tools}
    monkeypatch.setattr(a2aclient, "load_peers", lambda: {})
    assert by["a2a_peers"].invoke({}) == "(no A2A peers configured)"

    def flaky(url, text, token="", context_id="", timeout=300.0):
        raise KeyError("unknown peer")

    monkeypatch.setattr(a2aclient, "call_peer", flaky)
    out = by["a2a_call"].invoke({"agent": "nope", "message": "hi"})
    assert out.startswith("a2a_call error: KeyError") and "[state=" not in out

    monkeypatch.setattr(a2aclient, "call_peer", lambda *a, **k: ("", "S", "C"))
    assert (
        by["a2a_call"].invoke({"agent": "x", "message": "y"}) == "(empty reply) [state=S context=C]"
    )

    monkeypatch.setattr(
        a2aclient,
        "discover",
        lambda url: {"name": "N", "description": "D", "skills": [{"name": "s1"}]},
    )
    assert by["a2a_discover"].invoke({"url": "http://x"}) == "N — D\nskills: s1"

    def bad_discover(url):
        raise OSError("dns")

    monkeypatch.setattr(a2aclient, "discover", bad_discover)
    assert by["a2a_discover"].invoke({"url": "http://x"}) == "a2a_discover error: OSError: dns"

    monkeypatch.setattr(a2aclient, "call_peer", lambda *a, **k: ("text", "", ""))
    assert by["a2a_call"].invoke({"agent": "x", "message": "y"}) == "text"


def test_per_peer_tokens_isolate_sessions_and_tasks() -> None:
    card = build_agent_card("http://127.0.0.1:1", auth_required=True)
    server = A2AServer(
        ("127.0.0.1", 0),
        FakeProcessor(),
        card,
        None,
        {"alice": "tokA", "bob": "tokB"},
    )
    threading.Thread(target=server.serve_forever, daemon=True).start()
    host, port = server.server_address[:2]
    base = f"http://{host}:{port}"
    try:
        payload = {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "SendMessage",
            "params": {
                "message": {"parts": [{"text": "hi"}], "contextId": "shared-ctx"},
            },
        }
        assert _post(base + "/a2a", payload, token=None).status_code == 401
        assert _post(base + "/a2a", payload, token="wrong").status_code == 401
        assert _post(base + "/a2a", payload, token="tok").status_code == 401
        a = _post(base + "/a2a", payload, token="tokA").json()["result"]["task"]
        b = _post(base + "/a2a", payload, token="tokB").json()["result"]["task"]
        assert a["status"]["state"] == "TASK_STATE_COMPLETED"
        assert b["status"]["state"] == "TASK_STATE_COMPLETED"
        assert server.processor.calls[-2:] == [
            ("a2a:alice:shared-ctx", "hi"),
            ("a2a:bob:shared-ctx", "hi"),
        ]
        get = {"jsonrpc": "2.0", "id": 2, "method": "tasks/get", "params": {"id": a["id"]}}
        denied = _post(base + "/a2a", get, token="tokB").json()
        assert denied["error"]["code"] == -32001
        own = _post(base + "/a2a", get, token="tokA").json()["result"]["task"]
        assert own["id"] == a["id"] and own["artifacts"][0]["parts"][0]["text"] == "echo:hi"
    finally:
        server.shutdown()
        server.server_close()


def test_peer_profile_routes_a2a_turn_to_profile_processor() -> None:
    from agent3.channels.profile_router import ProfileRouterProcessor

    class _Proc:
        def __init__(self, name: str) -> None:
            self.profile_name = name
            self.calls: list[tuple[str, str]] = []

        def _run_turn(self, key: str, text: str, on_delta=None) -> str:
            self.calls.append((key, text))
            return f"{self.profile_name}:{text}"

    base, work = _Proc("base"), _Proc("work")
    router = ProfileRouterProcessor(base, {"work": work}, [])
    card = build_agent_card("http://127.0.0.1:1", auth_required=True)
    server = A2AServer(
        ("127.0.0.1", 0),
        router,
        card,
        None,
        {"alice": "tokA", "bob": "tokB"},
        {"alice": "work"},
    )
    threading.Thread(target=server.serve_forever, daemon=True).start()
    host, port = server.server_address[:2]
    base_url = f"http://{host}:{port}"
    try:
        payload = {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "SendMessage",
            "params": {
                "message": {"parts": [{"text": "hi"}], "contextId": "ctx"},
            },
        }
        a = _post(base_url + "/a2a", payload, token="tokA").json()["result"]["task"]
        b = _post(base_url + "/a2a", payload, token="tokB").json()["result"]["task"]
        assert work.calls == [("a2a:alice:ctx", "hi")]
        assert base.calls == [("a2a:bob:ctx", "hi")]
        assert a["artifacts"][0]["parts"][0]["text"] == "work:hi"
        assert b["artifacts"][0]["parts"][0]["text"] == "base:hi"
    finally:
        server.shutdown()
        server.server_close()


def test_load_peer_tokens_env_and_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(
        "AGENT3_A2A_PEER_TOKENS",
        json.dumps({"alice": "tokA", "bob": {"token": "tokB"}}),
    )
    assert a2a._load_peer_tokens() == {"alice": "tokA", "bob": "tokB"}

    monkeypatch.setenv("AGENT3_A2A_PEER_TOKENS", json.dumps({"alice": "same", "bob": "same"}))
    with pytest.raises(ValueError, match="duplicate token"):
        a2a._load_peer_tokens()

    monkeypatch.setenv("AGENT3_A2A_PEER_TOKENS", "{not-json")
    with pytest.raises(ValueError, match="invalid AGENT3_A2A_PEER_TOKENS"):
        a2a._load_peer_tokens()

    peers_file = tmp_path / "peers.json"
    peers_file.write_text(json.dumps({"carol": "tokC"}), encoding="utf-8")
    monkeypatch.delenv("AGENT3_A2A_PEER_TOKENS", raising=False)
    monkeypatch.setenv("AGENT3_A2A_PEER_TOKENS_FILE", str(peers_file))
    assert a2a._load_peer_tokens() == {"carol": "tokC"}
    assert a2a._load_peer_tokens(str(peers_file)) == {"carol": "tokC"}

    monkeypatch.setenv("AGENT3_A2A_PEER_TOKENS_FILE", str(tmp_path / "missing.json"))
    with pytest.raises(ValueError, match="not found"):
        a2a._load_peer_tokens()

    monkeypatch.setenv("AGENT3_A2A_PEER_TOKENS_FILE", str(peers_file))
    monkeypatch.setenv("AGENT3_A2A_PEER_TOKENS", str(peers_file))
    assert a2a._load_peer_tokens() == {"carol": "tokC"}
