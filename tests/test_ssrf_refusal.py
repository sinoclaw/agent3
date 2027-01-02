"""Tests for agent-fetch SSRF guard and refusal passthrough middleware."""

from __future__ import annotations

import socket

import pytest

from agent3.core import ssrf
from agent3.tools import webtools


@pytest.mark.parametrize(
    "url",
    [
        "http://127.0.0.1:18899/health",
        "http://localhost/x",
        "http://169.254.169.254/latest/meta-data",
        "http://192.168.1.5/",
        "http://10.0.0.1/",
        "http://[::1]/",
        "http://metadata.google.internal/",
        "http://printer.local/",
    ],
)
def test_ssrf_blocks_local_and_private(url: str) -> None:
    with pytest.raises(ssrf.UnsafeAgentFetchUrlError):
        ssrf.validate_agent_fetch_url(url)


def test_ssrf_blocks_dns_resolving_to_private(monkeypatch) -> None:
    monkeypatch.setattr(
        socket,
        "getaddrinfo",
        lambda *a, **k: [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("10.1.2.3", 80))],
    )
    with pytest.raises(ssrf.UnsafeAgentFetchUrlError):
        ssrf.validate_agent_fetch_url("https://evil.example/x")


def test_ssrf_allows_public(monkeypatch) -> None:
    monkeypatch.setattr(
        socket,
        "getaddrinfo",
        lambda *a, **k: [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 443))],
    )
    assert ssrf.validate_agent_fetch_url("https://example.com/x") == "https://example.com/x"


def test_web_extract_rejects_private_url_before_fetch(monkeypatch) -> None:
    called = []

    def fake_get(*a, **k):
        called.append(1)
        raise AssertionError("must not fetch")

    monkeypatch.setattr(webtools._http, "get", fake_get)
    out = webtools.web_extract_text("http://127.0.0.1:9910/health")
    assert out.startswith("web_extract blocked:") and not called


def test_refusal_passthrough_calls_handler() -> None:
    from agent3.core.refusal import RefusalPassthroughMiddleware

    mw = RefusalPassthroughMiddleware()
    req = object()
    assert mw.name == "ModelRefusalMiddleware"
    assert mw.wrap_model_call(req, lambda r: ("ok", r)) == ("ok", req)
