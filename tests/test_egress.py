"""Egress policy: metadata blocked always, optional allowlist, shell network ask."""

from __future__ import annotations

import pytest

from agent3.core import egress


def test_metadata_endpoints_always_blocked() -> None:
    for url in (
        "http://169.254.169.254/latest/meta-data/",
        "https://100.100.100.200/latest/meta-data",
        "http://metadata.google.internal/computeMetadata/v1/",
        "http://[fd00:ec2::254]/latest/meta-data/",
        "http://169.254.170.2/v2/credentials",
    ):
        with pytest.raises(egress.EgressBlocked):
            egress.check(url)
        assert egress.is_allowed(url) is False


def test_no_allowlist_only_blocks_metadata(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv(egress.ENV_ALLOW, raising=False)
    egress.check("https://api.deepseek.com/v1/chat")
    egress.check("http://127.0.0.1:18899/health")
    assert egress.host_of("api.example.com/x") == "api.example.com"
    assert egress.host_of("https://A.Example.COM:8443/x") == "a.example.com"


def test_allowlist_exact_wildcard_and_loopback(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(egress.ENV_ALLOW, "api.deepseek.com, *.sensenova.cn")
    egress.check("https://api.deepseek.com/v1")
    egress.check("https://upload.sensenova.cn/x")
    egress.check("http://localhost:8421/health")
    egress.check("http://127.0.0.1:9910/a2a")
    for bad in (
        "https://evil.example/x",
        "https://notsensenova.cn/x",
        "https://api.deepseek.com.evil.example/",
    ):
        with pytest.raises(egress.EgressBlocked):
            egress.check(bad)


def test_http_client_blocks_before_network(monkeypatch: pytest.MonkeyPatch) -> None:
    from agent3.infra import http

    def _boom(*a, **kw):  # pragma: no cover - must never be reached
        raise AssertionError("HTTP client must not be constructed for blocked egress")

    import httpx

    monkeypatch.setattr(httpx, "Client", _boom)
    with pytest.raises(egress.EgressBlocked):
        http.get("http://169.254.169.254/latest/meta-data/")


def test_system_mode_network_shell_needs_approval(tmp_path) -> None:
    from agent3.core.security import SecurityPolicy

    p = SecurityPolicy(mode="system", workspace=tmp_path, extra_paths=[tmp_path])
    for cmd in (
        "curl http://x",
        "wget http://x/y",
        "http GET http://x",
        "aria2c http://x",
        "ftp host",
    ):
        assert p.check("execute", {"command": cmd})[0] == "ask", cmd
    assert p.check("execute", {"command": "ls -la"})[0] == "allow"
