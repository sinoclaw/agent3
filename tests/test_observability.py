"""Aggregated metrics dashboard + OTLP export of the on-disk observability logs."""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any

from agent3.infra import ledger, metrics, obs, otel, store, trace


def _seed_output(root: Path, *, session: str = "qq-main:u1", turn: int = 1) -> Path:
    sdir = root / "sessions" / "s1"
    sdir.mkdir(parents=True, exist_ok=True)
    store.save_session_meta(sdir, {"session": session})
    row = ledger.build_manifest(
        session=session,
        turn=turn,
        model="deepseek-flash",
        provider="deepseek",
        security="standard",
        workspace=sdir,
        prompt="hi",
        usage={"prompt_tokens": 100, "completion_tokens": 20},
        cost_cny=0.001,
        elapsed_s=2.5,
        tool_calls=1,
        model_calls=2,
    )
    ledger.record(root, row)
    token = obs.set_session_dir(sdir)
    trace_token = trace.set_dir(sdir)
    try:
        trace.record_span(
            "llm",
            "deepseek-flash",
            duration_ms=1200,
            prompt_tokens=100,
            completion_tokens=20,
            cost_cny=0.001,
            status="ok",
        )
        trace.record_span("tool", "execute", duration_ms=300, status="ok")
        trace.record_span("tool", "read_file", duration_ms=50, status="error", error="denied")
        obs.record("turn_timeout", timeout=90)
        obs.record("turn_resume", turn=turn)
    finally:
        trace.reset(trace_token)
        obs.reset(token)
    return sdir


def test_collect_spans_builds_turn_tree(tmp_path: Path) -> None:
    _seed_output(tmp_path)
    spans = otel.collect_spans(tmp_path)
    turns = [s for s in spans if s["name"].startswith("turn ")]
    assert len(turns) == 1
    parent = turns[0]["spanId"]
    calls = [s for s in spans if s["name"].startswith(("llm:", "tool:"))]
    assert len(calls) == 3
    assert all(c.get("parentSpanId") == parent for c in calls)
    assert all(c["traceId"] == turns[0]["traceId"] for c in calls)
    assert len(turns[0]["traceId"]) == 32 and len(parent) == 16
    attrs = {a["key"]: a["value"] for a in turns[0]["attributes"]}
    assert attrs["agent3.session"]["stringValue"] == "qq-main:u1"
    assert attrs["gen_ai.usage.input_tokens"]["intValue"] == "100"
    # deterministic ids: a second pass yields the same spans
    assert [s["spanId"] for s in otel.collect_spans(tmp_path)] == [s["spanId"] for s in spans]
    # errors are marked
    failed = [c for c in calls if c["status"]["code"] == 2]
    assert failed and failed[0]["status"]["message"] == "denied"


def test_payload_and_headers(tmp_path: Path) -> None:
    _seed_output(tmp_path)
    payload = otel.build_payload(otel.collect_spans(tmp_path))
    rs = payload["resourceSpans"][0]
    assert any(a["key"] == "service.name" for a in rs["resource"]["attributes"])
    assert rs["scopeSpans"][0]["spans"]
    assert otel.parse_headers("authorization=Bearer x, team=core") == {
        "authorization": "Bearer x",
        "team": "core",
    }
    assert otel.parse_headers("") == {}


def test_export_dry_run_and_failure(tmp_path: Path) -> None:
    _seed_output(tmp_path)
    res = otel.export_output_dir([tmp_path], endpoint="http://127.0.0.1:1/v1/traces", dry_run=True)
    assert res["ok"] and res["spans"] == 4 and res["traces"] == 1
    # a refused connection is reported, not raised
    bad = otel.export_output_dir([tmp_path], endpoint="http://127.0.0.1:1/v1/traces", timeout=0.3)
    assert bad["ok"] is False and bad["detail"]
    # a non-http endpoint is rejected before any socket is opened
    plain = otel.export_output_dir([tmp_path], endpoint="file:///tmp/x")
    assert plain["ok"] is False and "scheme" in plain["detail"]


def test_endpoint_from_env(monkeypatch: Any) -> None:
    for key in (
        "OTEL_EXPORTER_OTLP_TRACES_ENDPOINT",
        "OTEL_EXPORTER_OTLP_ENDPOINT",
        "AGENT3_OTEL_ENDPOINT",
        "OTEL_EXPORTER_OTLP_HEADERS",
    ):
        monkeypatch.delenv(key, raising=False)
    assert otel.endpoint_from_env() is None
    monkeypatch.setenv("OTEL_EXPORTER_OTLP_ENDPOINT", "http://collector:4318")
    monkeypatch.setenv("OTEL_EXPORTER_OTLP_HEADERS", "x-api-key=secret")
    url, headers = otel.endpoint_from_env()  # type: ignore[misc]
    assert url == "http://collector:4318/v1/traces" and headers == {"x-api-key": "secret"}
    monkeypatch.setenv("OTEL_EXPORTER_OTLP_TRACES_ENDPOINT", "http://other:4318/v1/traces")
    assert otel.endpoint_from_env()[0] == "http://other:4318/v1/traces"  # type: ignore[index]


def test_export_turn_threads_when_enabled(tmp_path: Path, monkeypatch: Any) -> None:
    captured: list[dict[str, Any]] = []
    monkeypatch.setenv("AGENT3_OTEL_EXPORT", "1")
    monkeypatch.setenv("AGENT3_OTEL_ENDPOINT", "http://collector:4318/v1/traces")
    monkeypatch.setattr(
        otel, "post_payload", lambda payload, **kw: captured.append(payload) or (True, "ok")
    )
    sdir = _seed_output(tmp_path)
    manifest = ledger.read_ledger(tmp_path)[0]
    assert otel.export_turn(sdir, manifest) is True
    deadline = time.time() + 2.0
    while not captured and time.time() < deadline:
        time.sleep(0.02)
    assert captured, "export thread did not post"
    spans = captured[0]["resourceSpans"][0]["scopeSpans"][0]["spans"]
    assert any(s["name"].startswith("turn ") for s in spans)
    monkeypatch.setenv("AGENT3_OTEL_EXPORT", "0")
    assert otel.export_turn(sdir, manifest) is False


def test_metrics_aggregate_and_render(tmp_path: Path) -> None:
    _seed_output(tmp_path)
    data = metrics.aggregate([tmp_path])
    assert data["turns"] == 1 and data["errors"] == 0
    assert data["cost_cny"] == 0.001
    assert data["prompt_tokens"] == 100 and data["completion_tokens"] == 20
    assert data["turn_s"]["p50"] == 2.5 and data["turn_s"]["max"] == 2.5
    assert "deepseek-flash" in data["by_model"]
    assert data["tools"]["execute"]["calls"] == 1
    assert data["event_rollup"]["turn_timeout"] == 1
    assert data["event_rollup"]["turn_resume"] == 1
    text = metrics.render_text(data)
    assert "turns 1" in text and "by model:" in text and "tools:" in text
    # a daily window filter can drop everything
    old = metrics.aggregate([tmp_path], days=0.000001, now=time.time() + 10 * 86400)
    assert old["turns"] == 0 and old["turn_s"]["max"] == 0.0


def test_metrics_groups_by_channel(tmp_path: Path) -> None:
    now = time.time()
    for session, elapsed, tools in (
        ("qq-main:u1", 2.0, 1),
        ("qq-main:u1", 4.0, 3),
        ("a2a:alice:ctx", 10.0, 2),
        ("serve", 1.0, 0),
    ):
        ledger.record(
            tmp_path,
            {
                "ts": now,
                "session": session,
                "turn": 1,
                "model": "deepseek-flash",
                "prompt_tokens": 100,
                "completion_tokens": 20,
                "cache_read_tokens": 50,
                "cost_cny": 0.001,
                "elapsed_s": elapsed,
                "tool_calls": tools,
            },
        )
    data = metrics.aggregate([tmp_path])
    channels = data["by_channel"]
    assert set(channels) == {"qq-main", "a2a:alice", "serve"}
    qq = channels["qq-main"]
    assert qq["turns"] == 2 and qq["tool_calls"] == 4
    assert qq["turn_s"]["p50"] == 2.0 and qq["turn_s"]["max"] == 4.0
    assert channels["a2a:alice"]["turn_s"]["max"] == 10.0
    text = metrics.render_text(data)
    assert "by channel:" in text
    assert "qq-main" in text and "a2a:alice" in text


def test_metrics_reports_cache_hit_and_unknown_days(tmp_path: Path) -> None:
    now = time.time()
    # a row written before cache_read_tokens existed (no key) and one that reports a hit
    ledger.record(
        tmp_path,
        {
            "ts": now - 2 * 86400,
            "session": "s",
            "turn": 1,
            "model": "deepseek-flash",
            "prompt_tokens": 1000,
            "completion_tokens": 10,
            "cost_cny": 0.01,
            "elapsed_s": 1.0,
        },
    )
    ledger.record(
        tmp_path,
        {
            "ts": now,
            "session": "s",
            "turn": 2,
            "model": "deepseek-flash",
            "prompt_tokens": 1000,
            "completion_tokens": 10,
            "cache_read_tokens": 900,
            "cost_cny": 0.002,
            "elapsed_s": 1.0,
        },
    )
    legacy_day = time.strftime("%Y-%m-%d", time.localtime(now - 2 * 86400))
    today = time.strftime("%Y-%m-%d", time.localtime(now))
    data = metrics.aggregate([tmp_path])
    ch = data["cache_hit"]
    assert ch["priced_rows"] == 1 and ch["legacy_rows"] == 1
    assert ch["hit_share"] == 0.9
    assert ch["unknown_days"] == [legacy_day]
    assert data["by_day"][today]["hit_share"] == 0.9
    assert data["by_day"][legacy_day]["hit_share"] is None
    text = metrics.render_text(data)
    assert "cache-hit 90% of 1 rows; 1 older rows predate cache_read_tokens (list price)" in text
    assert "hit=n/a" in text and "hit=90%" in text
    assert f"cache-hit n/a on 1 day(s): {legacy_day}" in text


def test_metrics_reprice_estimates_legacy_rows(tmp_path: Path) -> None:
    now = time.time()
    token = trace.set_dir(tmp_path)
    try:
        # a trace span that DID report a cache hit: 90% of 100k prompt tokens, completion 1k
        trace.record_span(
            "llm",
            "deepseek-flash",
            duration_ms=10,
            prompt_tokens=100_000,
            completion_tokens=1_000,
            cache_read_tokens=90_000,
            ts=now,
            status="ok",
        )
    finally:
        trace.reset(token)
    ledger.record(
        tmp_path,
        {
            "ts": now - 2 * 86400,
            "session": "s",
            "turn": 1,
            "model": "deepseek-flash",
            "prompt_tokens": 1000,
            "completion_tokens": 10,
            "cost_cny": 10.0,  # legacy list-price row, no cache_read_tokens key
            "elapsed_s": 1.0,
        },
    )
    ledger.record(
        tmp_path,
        {
            "ts": now,
            "session": "s",
            "turn": 2,
            "model": "deepseek-flash",
            "prompt_tokens": 1000,
            "completion_tokens": 10,
            "cache_read_tokens": 900,
            "cost_cny": 1.0,
            "elapsed_s": 1.0,
        },
    )
    plain = metrics.aggregate([tmp_path])
    assert plain["reprice"] is None
    assert "--reprice estimates the real bill" in metrics.render_text(plain)

    data = metrics.aggregate([tmp_path], reprice=True)
    rep = data["reprice"]
    factor = rep["measured"][time.strftime("%Y-%m-%d", time.localtime(now))]["factor"]
    assert 0.0 < factor < 0.5  # a 90% hit share is billed far below list price
    legacy_day, today = sorted(rep["days"], key=lambda d: d["day"])
    assert legacy_day["billed"] == 10.0 and legacy_day["legacy_billed"] == 10.0
    assert legacy_day["measured"] is False and legacy_day["factor_day"] == today["day"]
    assert legacy_day["estimate"] == round(10.0 * factor, 6)
    assert today["measured"] is True
    assert today["estimate"] == round(1.0 + 0.0 * factor, 6)  # priced row taken at face value
    assert rep["total"]["billed"] == 11.0
    text = metrics.render_text(data)
    assert "reprice (legacy rows scaled by the cache-hit ratio measured in traces):" in text
    assert "total billed ¥11.0000 → est" in text
    assert "--reprice estimates the real bill" not in text


def test_cli_metrics_reprice_flag(tmp_path: Path, capsys: Any) -> None:
    sdir = _seed_output(tmp_path)  # its llm span predates the hit field
    token = trace.set_dir(sdir)
    try:
        trace.record_span(
            "llm",
            "deepseek-flash",
            duration_ms=5,
            prompt_tokens=100_000,
            completion_tokens=100,
            cache_read_tokens=90_000,
            status="ok",
        )
    finally:
        trace.reset(token)
    from agent3.cli.otel import cmd_metrics as metrics_main

    assert metrics_main(["--output", str(tmp_path), "--json"]) == 0
    plain = json.loads(capsys.readouterr().out)
    assert plain["reprice"] is None  # only on request
    assert metrics_main(["--output", str(tmp_path), "--reprice", "--json"]) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["reprice"]["total"]["billed"] == 0.001
    # the seeded row came from build_manifest, so it already carries cache_read_tokens:
    # it is taken at face value (only rows that predate the field are scaled)
    assert out["reprice"]["total"]["estimate"] == 0.001
    assert out["reprice"]["days"][0]["measured"] is True
    assert out["reprice"]["days"][0]["factor"] < 0.5
    assert metrics_main(["--output", str(tmp_path), "--reprice"]) == 0
    assert "reprice (" in capsys.readouterr().out


def test_cli_metrics_and_otel(tmp_path: Path, capsys: Any) -> None:
    _seed_output(tmp_path)
    from agent3.cli.otel import cmd_metrics as metrics_main
    from agent3.cli.otel import cmd_otel as otel_main

    assert metrics_main(["--output", str(tmp_path), "--json"]) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["turns"] == 1
    assert metrics_main(["--output", str(tmp_path)]) == 0
    assert "agent³ metrics" in capsys.readouterr().out

    assert otel_main(["export", "--output", str(tmp_path), "--dry-run", "--json"]) == 0
    res = json.loads(capsys.readouterr().out)
    assert res["spans"] == 4 and res["ok"] is True
    assert (
        otel_main(["export", "--output", str(tmp_path), "--endpoint", "http://127.0.0.1:1/x"]) == 1
    )
    capsys.readouterr()
    assert otel_main(["status"]) == 0
    assert "available_spans" in capsys.readouterr().out
