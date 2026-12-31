"""OSV dependency scan (mock transport + cache/offline) and approval-history review."""

from __future__ import annotations

import json
import stat
import time
from pathlib import Path

import httpx

from agent3.core import approvals_review as AR
from agent3.core import security_scan as SS


def test_normalize_parse_requirements_and_cache_io(tmp_path: Path) -> None:
    assert SS.normalize_name("Foo_Bar.Baz") == "foo-bar-baz"
    req = tmp_path / "requirements.txt"
    req.write_text(
        "# comment\nrequests==2.25.0\n"
        "foo_bar[extra]==1.2.3  # inline\n"
        "requests==2.25.0\n"
        "unpinned>=1.0\n"
        "-r other.txt\n"
        "https://example/x.whl\n",
        encoding="utf-8",
    )
    packages, warnings = SS.parse_requirements(req)
    assert [(p.name, p.version) for p in packages] == [("requests", "2.25.0"), ("foo_bar", "1.2.3")]
    assert len(warnings) == 1 and "unpinned" in warnings[0]
    assert SS.normalize_name(packages[0].name) == "requests"

    cache = tmp_path / "cache" / "osv.json"
    SS.save_cache(cache, {"queries": {"requests==2.25.0": {"vulns": ["X"]}}, "details": {}})
    assert stat.S_IMODE(cache.stat().st_mode) == 0o600
    loaded = SS.load_cache(cache)
    assert loaded["queries"]["requests==2.25.0"]["vulns"] == ["X"]
    cache.write_text("{bad json", encoding="utf-8")
    assert SS.load_cache(cache) == {"version": SS.CACHE_VERSION, "queries": {}, "details": {}}
    assert SS.installed_packages()  # the running interpreter has packages


def _mock_osv() -> tuple[httpx.MockTransport, dict]:
    calls: dict[str, int] = {"querybatch": 0, "vulns": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/v1/querybatch":
            calls["querybatch"] += 1
            body = json.loads(request.content)
            results = []
            for q in body["queries"]:
                name = q["package"]["name"]
                if name == "requests" and q["version"] == "2.25.0":
                    results.append({"vulns": [{"id": "GHSA-test-1"}, {"id": "GHSA-test-2"}]})
                else:
                    results.append({})
            return httpx.Response(200, json={"results": results})
        if request.url.path.startswith("/v1/vulns/"):
            calls["vulns"] += 1
            vid = request.url.path.rsplit("/", 1)[-1]
            if vid == "GHSA-test-1":
                return httpx.Response(
                    200,
                    json={
                        "id": vid,
                        "summary": "bad high issue",
                        "database_specific": {"severity": "HIGH"},
                        "aliases": ["CVE-2099-1"],
                        "affected": [
                            {
                                "package": {"name": "requests", "ecosystem": "PyPI"},
                                "ranges": [{"type": "ECOSYSTEM", "events": [{"fixed": "2.26.0"}]}],
                            }
                        ],
                    },
                )
            if vid == "GHSA-test-2":
                return httpx.Response(
                    200,
                    json={
                        "id": vid,
                        "summary": "medium issue",
                        "database_specific": {"severity": "MODERATE"},
                        "affected": [
                            {
                                "package": {"name": "Requests", "ecosystem": "PyPI"},
                                "ranges": [{"type": "ECOSYSTEM", "events": [{"fixed": "2.27.0"}]}],
                            }
                        ],
                    },
                )
            return httpx.Response(404)
        return httpx.Response(404)

    return httpx.MockTransport(handler), calls


def test_scan_online_cache_and_offline(tmp_path: Path) -> None:
    transport, calls = _mock_osv()
    cache = tmp_path / "osv.json"
    pkgs = [SS.Package("requests", "2.25.0"), SS.Package("cleanpkg", "1.0")]
    with httpx.Client(transport=transport) as client:
        rep = SS.scan_packages(pkgs, cache_path=cache, base_url="https://osv.test", client=client)
    assert calls == {"querybatch": 1, "vulns": 2} and rep.network_requests == 3
    assert len(rep.scanned) == 2 and not rep.unscanned and not rep.cache_used
    assert len(rep.findings) == 2
    first, second = rep.findings
    assert (first.vuln_id, first.severity, first.fixed, first.package) == (
        "GHSA-test-1",
        "high",
        ("2.26.0",),
        "requests",
    )
    assert (second.vuln_id, second.severity, second.fixed) == ("GHSA-test-2", "medium", ("2.27.0",))
    assert first.aliases == ("CVE-2099-1",)
    assert SS.meets_fail_threshold("high", "high") and not SS.meets_fail_threshold("medium", "high")
    assert SS.meets_fail_threshold("low", "any") and not SS.meets_fail_threshold("critical", "none")

    # second run is fully cached: no HTTP requests at all
    def no_network(request: httpx.Request) -> httpx.Response:
        raise AssertionError(f"unexpected network request {request.url}")

    with httpx.Client(transport=httpx.MockTransport(no_network)) as client:
        rep2 = SS.scan_packages(pkgs, cache_path=cache, base_url="https://osv.test", client=client)
    assert rep2.cache_used and rep2.network_requests == 0
    assert len(rep2.findings) == 2 and rep2.findings[0].vuln_id == "GHSA-test-1"

    # offline: cached packages scanned, unknown package reported unscanned
    rep3 = SS.scan_packages(
        [*pkgs, SS.Package("neverseen", "9.9")],
        cache_path=cache,
        base_url="https://osv.test",
        offline=True,
    )
    assert rep3.network_requests == 0
    assert [p.name for p in rep3.unscanned] == ["neverseen"]
    assert len(rep3.findings) == 2

    # refresh refetches the batch query (details remain cached)
    transport2, calls2 = _mock_osv()
    with httpx.Client(transport=transport2) as client:
        rep4 = SS.scan_packages(
            pkgs, cache_path=cache, base_url="https://osv.test", refresh=True, client=client
        )
    assert calls2 == {"querybatch": 1, "vulns": 0} and len(rep4.findings) == 2


def test_cli_security_scan_offline(tmp_path: Path, capsys) -> None:
    from agent3.cli.security import cmd_security

    cache = tmp_path / "osv.json"
    req = tmp_path / "req.txt"
    req.write_text("requests==2.25.0\n", encoding="utf-8")
    SS.save_cache(
        cache,
        {
            "queries": {"requests==2.25.0": {"vulns": ["GHSA-x"]}},
            "details": {
                "GHSA-x": {
                    "id": "GHSA-x",
                    "summary": "test vuln",
                    "severity": "high",
                    "aliases": [],
                    "fixed": {"requests": ["2.26.0"]},
                }
            },
        },
    )
    assert (
        cmd_security(["scan", "--requirements", str(req), "--offline", "--cache", str(cache)]) == 1
    )
    out = capsys.readouterr().out
    assert "GHSA-x" in out and "requests==2.25.0" in out and "fixed=2.26.0" in out
    assert (
        cmd_security(
            [
                "scan",
                "--requirements",
                str(req),
                "--offline",
                "--cache",
                str(cache),
                "--fail-on",
                "critical",
            ]
        )
        == 0
    )
    capsys.readouterr()
    assert (
        cmd_security(
            ["scan", "--requirements", str(req), "--offline", "--cache", str(cache), "--json"]
        )
        == 1
    )
    data = json.loads(capsys.readouterr().out)
    assert data["findings"][0]["id"] == "GHSA-x" and data["offline"] is True
    assert data["fail_on"] == "any" and data["counts"] == {"high": 1}

    # offline incomplete cache → exit 2 (unscanned is not clean)
    req2 = tmp_path / "req2.txt"
    req2.write_text("requests==2.25.0\notherpkg==1.0\n", encoding="utf-8")
    assert (
        cmd_security(["scan", "--requirements", str(req2), "--offline", "--cache", str(cache)]) == 1
    )
    assert "没有缓存结果" in capsys.readouterr().out
    clean_req = tmp_path / "clean.txt"
    clean_req.write_text("otherpkg==1.0\n", encoding="utf-8")
    assert (
        cmd_security(["scan", "--requirements", str(clean_req), "--offline", "--cache", str(cache)])
        == 2
    )
    assert "未扫描，不代表安全" in capsys.readouterr().out
    assert cmd_security(["scan", "--requirements", str(tmp_path / "nope.txt"), "--offline"]) == 2
    capsys.readouterr()


def _events(session_dir: Path, rows: list[dict]) -> None:
    session_dir.mkdir(parents=True)
    (session_dir / "events.jsonl").write_text(
        "\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8"
    )


def test_scan_approvals_and_suggestions(tmp_path: Path) -> None:
    out = tmp_path / "gateway_runs"
    now = time.time()
    _events(
        out / "sessions" / "aa",
        [
            {"ts": now, "kind": "approval", "tool": "execute", "approved": True},
            {"ts": now, "kind": "approval", "tool": "execute", "approved": True},
            {"ts": now, "kind": "approval", "tool": "execute", "approved": True},
            {"ts": now, "kind": "approval", "tool": "brave_search", "approved": True},
            {"ts": now, "kind": "approval", "tool": "brave_search", "approved": True},
            {"ts": now, "kind": "approval", "tool": "brave_search", "approved": True},
            {"ts": now, "kind": "approval", "tool": "danger", "approved": True},
            {"ts": now, "kind": "approval", "tool": "danger", "approved": False},
            {"ts": now, "kind": "approval", "tool": "flaky", "approved": True, "timeout": True},
            {
                "ts": now,
                "kind": "approval",
                "tool": "nochan",
                "approved": False,
                "reason": "no channel",
            },
            {"ts": now, "kind": "approval", "tool": "auto_tool", "approved": True, "auto": True},
            {"ts": now, "kind": "turn", "tool": "ignored"},
            {"ts": now - 90 * 86400, "kind": "approval", "tool": "old_tool", "approved": True},
        ],
    )
    review = AR.scan_approvals(out)
    assert review.sessions_scanned == 1 and review.events_scanned == 12
    assert review.tools["execute"].manual_approved == 3 and review.tools["execute"].total == 3
    assert review.tools["auto_tool"].auto == 1 and review.tools["auto_tool"].manual_approved == 0
    assert review.tools["nochan"].no_channel == 1 and review.tools["flaky"].timeout == 1

    suggestions, cautions = AR.suggest_whitelist(review, min_count=3, existing=("execute",))
    assert [s["tool"] for s in suggestions] == ["brave_search"]
    assert {c["tool"] for c in cautions} == {"danger", "flaky", "nochan"}
    # since_days filters old_tool
    recent = AR.scan_approvals(out, since_days=30)
    sug2, _ = AR.suggest_whitelist(recent, min_count=3, existing=("execute",))
    assert [s["tool"] for s in sug2] == ["brave_search"]
    # empty/nonexistent output dir is harmless for the library
    empty = AR.scan_approvals(tmp_path / "nothing")
    assert empty.tools == {} and empty.events_scanned == 0


def test_cli_approvals_review(tmp_path: Path, capsys) -> None:
    from agent3.cli.approvals import cmd_approvals

    out = tmp_path / "gateway_runs"
    now = time.time()
    _events(
        out / "sessions" / "s1",
        [
            {"ts": now, "kind": "approval", "tool": "web_fetch", "approved": True},
            {"ts": now, "kind": "approval", "tool": "web_fetch", "approved": True},
            {"ts": now, "kind": "approval", "tool": "web_fetch", "approved": True},
            {"ts": now, "kind": "approval", "tool": "risky", "approved": False},
        ],
    )
    assert (
        cmd_approvals(["review", "--output", str(out), "--whitelist", "execute,process_start"]) == 0
    )
    text = capsys.readouterr().out
    assert "web_fetch" in text and "建议加入白名单" in text and "只读建议" in text
    assert cmd_approvals(["review", "--output", str(out), "--json"]) == 0
    data = json.loads(capsys.readouterr().out)
    assert [s["tool"] for s in data["suggestions"]] == ["web_fetch"]
    assert [c["tool"] for c in data["cautions"]] == ["risky"]
    assert cmd_approvals(["review", "--output", str(tmp_path / "missing")]) == 2
