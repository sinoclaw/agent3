"""Tests for MCP OAuth (PKCE, token store, refresh, client wiring)."""

from __future__ import annotations

import time

import pytest

from agent3.core import mcp_oauth
from agent3.tools import mcp


class Resp:
    def __init__(self, status_code: int, body: dict, text: str = "") -> None:
        self.status_code = status_code
        self._body = body
        self.text = text or str(body)

    def json(self):
        return self._body


def test_pkce_rfc7636_vector() -> None:
    verifier = "dBjftJeZ4CVP-mB92K27uhbUJU1p1r_wW1gFWFOEjXk"
    assert mcp_oauth.s256_challenge(verifier) == "E9Melhoa2OwvFrEMTJguCHaoeK1t8URWbuGJSstw-cM"
    v, c = mcp_oauth.new_pkce_pair()
    assert v != c and len(v) >= 40


def test_build_authorize_url_preserves_query() -> None:
    url = mcp_oauth.build_authorize_url(
        {"authorization_endpoint": "https://auth.example.com/authorize?prompt=consent"},
        client_id="cid",
        redirect_uri="http://127.0.0.1:8765/callback",
        state="st",
        code_challenge="ch",
        scope="read",
        resource="https://mcp.example.com",
    )
    assert "prompt=consent" in url and "code_challenge_method=S256" in url
    assert "scope=read" in url and "resource=https%3A%2F%2Fmcp.example.com" in url


def test_oauth_flow_store_refresh_and_headers(monkeypatch, tmp_path) -> None:
    monkeypatch.setenv("AGENT3_MCP_OAUTH_STORE", str(tmp_path / "oauth.json"))
    monkeypatch.setattr(mcp_oauth, "validate_agent_fetch_url", lambda url: url)
    metadata = {
        "issuer": "https://auth.example.com",
        "authorization_endpoint": "https://auth.example.com/authorize",
        "token_endpoint": "https://auth.example.com/token",
        "registration_endpoint": "https://auth.example.com/register",
        "token_endpoint_auth_methods_supported": ["none"],
    }
    monkeypatch.setattr(mcp_oauth, "discover_oauth_metadata", lambda *a, **k: metadata)
    calls = []

    def fake_request(method, url, **kw):
        calls.append((method, url, kw))
        if url.endswith("/register"):
            assert kw["json"]["token_endpoint_auth_method"] == "none"
            return Resp(201, {"client_id": "cid", "client_secret": ""})
        if url.endswith("/token"):
            data = kw.get("data") or {}
            if data.get("grant_type") == "refresh_token":
                return Resp(
                    200, {"access_token": "at2", "refresh_token": "rt2", "expires_in": 3600}
                )
            return Resp(200, {"access_token": "at1", "refresh_token": "rt1", "expires_in": 3600})
        raise AssertionError(url)

    monkeypatch.setattr(mcp_oauth, "_request", fake_request)
    started = mcp_oauth.start_auth("demo", "https://mcp.example.com/mcp", {})
    assert "client_id=cid" in started["authorize_url"]
    assert "code_challenge=" in started["authorize_url"]
    done = mcp_oauth.complete_auth("demo", "CODE")
    assert done["server"] == "demo"
    assert mcp_oauth.authorization_headers("demo") == {"Authorization": "Bearer at1"}

    store = mcp_oauth.load_store()
    store["servers"]["demo"]["expires_at"] = int(time.time()) - 10
    mcp_oauth.save_store(store)
    assert mcp_oauth.authorization_headers("demo") == {"Authorization": "Bearer at2"}
    assert [c for c in calls if c[2].get("data", {}).get("grant_type") == "refresh_token"]

    status = mcp_oauth.token_status("demo")
    assert status["authorized"] is True and status["has_refresh_token"] is True


def test_oauth_rejects_local_mcp(monkeypatch, tmp_path) -> None:
    monkeypatch.setenv("AGENT3_MCP_OAUTH_STORE", str(tmp_path / "oauth.json"))
    with pytest.raises(mcp_oauth.McpOAuthError, match="public HTTPS"):
        mcp_oauth.start_auth("local", "http://127.0.0.1:9000/mcp", {})


def test_mcp_server_config_and_client_injects_token(monkeypatch, tmp_path) -> None:
    cfg = tmp_path / "mcp.json"
    cfg.write_text(
        '{"servers":{"remote":{"url":"https://mcp.example.com/mcp","auth":"oauth"}}}',
        encoding="utf-8",
    )
    monkeypatch.setenv("AGENT3_MCP_CONFIG", str(cfg))
    monkeypatch.setenv("AGENT3_MCP_OAUTH_STORE", str(tmp_path / "oauth.json"))
    srv = mcp.load_mcp_servers()[0]
    assert srv.uses_oauth and srv.oauth == {}
    with pytest.raises(mcp.McpError, match="not authorized"):
        mcp.make_client(srv)
    mcp_oauth.save_store(
        {
            "version": 1,
            "pending": {},
            "servers": {
                "remote": {
                    "access_token": "tok",
                    "token_type": "Bearer",
                    "expires_at": None,
                }
            },
        }
    )
    client = mcp.make_client(srv)
    assert client.headers["Authorization"] == "Bearer tok"
