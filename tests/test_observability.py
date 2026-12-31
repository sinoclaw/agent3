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
