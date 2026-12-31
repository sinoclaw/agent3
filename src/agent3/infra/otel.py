"""OTLP/HTTP span export for the local observability logs (no SDK dependency).

Everything agent³ records already lives on disk (``ledger.jsonl`` per output dir,
``trace.jsonl`` per session, ``events.jsonl`` per session).  This module turns those
rows into OTLP/JSON spans and POSTs them to any OpenTelemetry collector — so the same
traces show up in Grafana Tempo / Jaeger / Langfuse / a vendor backend without adding
an OpenTelemetry SDK dependency (only ``urllib``).

    OTEL_EXPORTER_OTLP_TRACES_ENDPOINT   http://collector:4318/v1/traces   (wins)
    OTEL_EXPORTER_OTLP_ENDPOINT          http://collector:4318             (+/v1/traces)
    AGENT3_OTEL_ENDPOINT                 same, agent3-specific fallback
    OTEL_EXPORTER_OTLP_HEADERS           "authorization=Bearer x,team=core"
    AGENT3_OTEL_EXPORT=1                 export every finished turn automatically

Span model: one ``turn`` span per ledger row (parent), ``llm``/``tool``/``compact``
spans from ``trace.jsonl`` under the turn span of the same ``(session, turn)``.
IDs are deterministic (sha256 of the row's identity), so re-exporting the same
window yields the same span ids and a collector can deduplicate.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import time
import urllib.request
from pathlib import Path
from typing import Any

log = logging.getLogger("agent3.otel")

SERVICE_NAME = "agent3"
DEFAULT_TIMEOUT = 10.0

#: OTLP SpanKind: 1 internal, 2 server, 3 client
_KIND_INTERNAL = 1
_KIND_CLIENT = 3


def _hex(seed: str, width: int) -> str:
    return hashlib.sha256(seed.encode("utf-8")).hexdigest()[:width]


def trace_id(session: str, turn: int) -> str:
    """Deterministic 32-hex trace id for one (session, turn)."""
    return _hex(f"{session}|{turn}", 32)


def span_id(*parts: Any) -> str:
    """Deterministic 16-hex span id for a row identity."""
    return _hex("|".join(str(p) for p in parts), 16)


def _attr(key: str, value: Any) -> dict[str, Any]:
    if isinstance(value, bool):
        return {"key": key, "value": {"boolValue": value}}
    if isinstance(value, int):
        return {"key": key, "value": {"intValue": str(value)}}
    if isinstance(value, float):
        return {"key": key, "value": {"doubleValue": value}}
    return {"key": key, "value": {"stringValue": str(value)}}


def _ns(ts: float) -> str:
    return str(int(float(ts or 0) * 1_000_000_000))


def _status(row: dict[str, Any]) -> dict[str, Any]:
    failed = row.get("status") == "error" or bool(row.get("error"))
    if failed:
        return {
            "code": 2,
            "message": str(row.get("error") or "error")[:300],
        }
    return {"code": 1}


def turn_span(row: dict[str, Any], *, service: str = SERVICE_NAME) -> dict[str, Any]:
    """OTLP span for one ledger row (the parent span of a turn)."""
    session = str(row.get("session") or "")
    turn = int(row.get("turn") or 0)
    end = float(row.get("ts") or 0.0)
    elapsed = float(row.get("elapsed_s") or 0.0)
    ts = end - max(elapsed, 0.0)
    attrs = [
        _attr("agent3.session", session),
        _attr("agent3.turn", turn),
        _attr("agent3.model", str(row.get("model") or "")),
        _attr("agent3.security", str(row.get("security") or "")),
        _attr("agent3.tool_calls", int(row.get("tool_calls") or 0)),
        _attr("agent3.model_calls", int(row.get("model_calls") or 0)),
        _attr("gen_ai.usage.input_tokens", int(row.get("prompt_tokens") or 0)),
        _attr("gen_ai.usage.output_tokens", int(row.get("completion_tokens") or 0)),
        _attr("agent3.cost_cny", float(row.get("cost_cny") or 0.0)),
    ]
    if row.get("provider"):
        attrs.append(_attr("gen_ai.system", str(row["provider"])))
    if row.get("error"):
        attrs.append(_attr("agent3.error", str(row["error"])[:300]))
    return {
        "traceId": trace_id(session, turn),
        "spanId": span_id("turn", session, turn),
        "name": f"turn {session or '?'} #{turn}",
        "kind": _KIND_INTERNAL,
        "startTimeUnixNano": _ns(ts),
        "endTimeUnixNano": _ns(end),
        "attributes": attrs,
        "status": _status(row),
    }


def call_span(row: dict[str, Any], *, parent_id: str | None = None) -> dict[str, Any]:
    """OTLP span for one trace row (``llm`` / ``tool`` / ``compact`` / ``turn``)."""
    session = str(row.get("session") or "")
    turn = int(row.get("turn") or 0)
    ts = float(row.get("ts") or 0.0)
    dur = float(row.get("duration_ms") or 0.0) / 1000.0
    kind = str(row.get("kind") or "call")
    name = str(row.get("name") or "?")
    attrs = [
        _attr("agent3.session", session),
        _attr("agent3.turn", turn),
        _attr("agent3.kind", kind),
    ]
    if row.get("model"):
        attrs.append(_attr("gen_ai.request.model", str(row["model"])))
    if row.get("purpose"):
        attrs.append(_attr("agent3.purpose", str(row["purpose"])))
    if row.get("prompt_tokens") is not None:
        attrs.append(_attr("gen_ai.usage.input_tokens", int(row.get("prompt_tokens") or 0)))
    if row.get("completion_tokens") is not None:
        attrs.append(_attr("gen_ai.usage.output_tokens", int(row.get("completion_tokens") or 0)))
    if row.get("cost_cny") is not None:
        attrs.append(_attr("agent3.cost_cny", float(row.get("cost_cny") or 0.0)))
    if row.get("error"):
        attrs.append(_attr("agent3.error", str(row["error"])[:300]))
    span: dict[str, Any] = {
        "traceId": trace_id(session, turn),
        "spanId": span_id(kind, session, turn, name, row.get("ts"), row.get("duration_ms")),
        "name": f"{kind}:{name}",
        "kind": _KIND_CLIENT if kind in ("llm", "tool") else _KIND_INTERNAL,
        "startTimeUnixNano": _ns(ts),
        "endTimeUnixNano": _ns(ts + dur),
        "attributes": attrs,
        "status": _status(row),
    }
    if parent_id:
        span["parentSpanId"] = parent_id
    return span


def build_payload(spans: list[dict[str, Any]], *, service: str = SERVICE_NAME) -> dict[str, Any]:
    """Wrap span dicts in an OTLP ``ExportTraceServiceRequest``."""
    resource = {
        "attributes": [
            {"key": "service.name", "value": {"stringValue": service}},
            {"key": "service.version", "value": {"stringValue": _version()}},
        ]
    }
    return {
        "resourceSpans": [
            {
                "resource": resource,
                "scopeSpans": [{"scope": {"name": "agent3"}, "spans": spans}],
            }
        ]
    }


def _version() -> str:
    try:
        from .. import __version__

        return str(__version__)
    except Exception:  # pragma: no cover - import cycle guard
        return ""


def endpoint_from_env() -> tuple[str, dict[str, str]] | None:
    """OTLP trace endpoint + headers from the standard env vars (None when unset)."""
    url = (
        os.environ.get("OTEL_EXPORTER_OTLP_TRACES_ENDPOINT")
        or os.environ.get("AGENT3_OTEL_ENDPOINT")
        or ""
    ).strip()
    if not url:
        base = (os.environ.get("OTEL_EXPORTER_OTLP_ENDPOINT") or "").strip()
        if base:
            url = base.rstrip("/") + "/v1/traces"
    if not url:
        return None
    return url, parse_headers(os.environ.get("OTEL_EXPORTER_OTLP_HEADERS") or "")


def parse_headers(raw: str) -> dict[str, str]:
    """``k=v,k2=v2`` (the ``OTEL_EXPORTER_OTLP_HEADERS`` format) → dict."""
    out: dict[str, str] = {}
    for part in str(raw or "").split(","):
        key, sep, value = part.partition("=")
        if sep and key.strip():
            out[key.strip()] = value.strip()
    return out


def post_payload(
    payload: dict[str, Any],
    *,
    endpoint: str,
    headers: dict[str, str] | None = None,
    timeout: float = DEFAULT_TIMEOUT,
) -> tuple[bool, str]:
    """POST an OTLP JSON payload.  Returns ``(ok, detail)``; never raises."""
    if not str(endpoint).lower().startswith(("http://", "https://")):
        return False, f"unsupported endpoint scheme: {endpoint!r}"
    body = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(endpoint, data=body, method="POST")  # noqa: S310
    req.add_header("Content-Type", "application/json")
    for k, v in (headers or {}).items():
        req.add_header(k, v)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:  # noqa: S310
            return True, f"HTTP {resp.status}"
    except Exception as exc:
        return False, f"{type(exc).__name__}: {exc}"


def collect_spans(
    output_dir: Path | str, *, since: float | None = None, sessions: set[str] | None = None
) -> list[dict[str, Any]]:
    """Build spans for everything under one output dir (turn spans + call spans)."""
    from . import ledger, trace

    out: list[dict[str, Any]] = []
    windows: dict[str, list[tuple[float, float, int, str]]] = {}
    for row in ledger.read_ledger(output_dir):
        if since is not None and float(row.get("ts") or 0) < since:
            continue
        session = str(row.get("session") or "")
        if sessions and session not in sessions:
            continue
        span = turn_span(row)
        turn = int(row.get("turn") or 0)
        end = float(row.get("ts") or 0.0)
        start = end - max(float(row.get("elapsed_s") or 0.0), 0.0)
        windows.setdefault(session, []).append((start, end, turn, span["spanId"]))
        out.append(span)
    for row in trace.read_all(output_dir):
        if since is not None and float(row.get("ts") or 0) < since:
            continue
        session = str(row.get("session") or "")
        if sessions and session not in sessions:
            continue
        if row.get("kind") == "turn":
            continue  # the ledger row is the turn span
        turn = int(row.get("turn") or 0)
        parent = None
        ts = float(row.get("ts") or 0.0)
        for start, end, t, sid in windows.get(session, []):
            if start - 1.0 <= ts <= end + 1.0 and turn in (0, t):
                turn, parent = t, sid
                break
        out.append(call_span({**row, "turn": turn}, parent_id=parent))
    out.sort(key=lambda s: int(s["startTimeUnixNano"]))
    return out


def export_output_dir(
    output_dirs: list[Path] | list[str],
    *,
    endpoint: str,
    headers: dict[str, str] | None = None,
    since: float | None = None,
    dry_run: bool = False,
    timeout: float = DEFAULT_TIMEOUT,
) -> dict[str, Any]:
    """Export every span under ``output_dirs`` in one OTLP request."""
    spans: list[dict[str, Any]] = []
    for d in output_dirs:
        spans.extend(collect_spans(d, since=since))
    payload = build_payload(spans)
    result: dict[str, Any] = {
        "spans": len(spans),
        "traces": len({s["traceId"] for s in spans}),
        "endpoint": endpoint,
        "bytes": len(json.dumps(payload)),
    }
    if dry_run:
        result["ok"] = True
        result["detail"] = "dry-run (nothing posted)"
        return result
    ok, detail = post_payload(payload, endpoint=endpoint, headers=headers, timeout=timeout)
    result["ok"] = ok
    result["detail"] = detail
    return result


def export_turn(session_dir: Path | str, manifest: dict[str, Any]) -> bool:
    """Export one finished turn (turn span + its trace spans) when exporting is enabled.

    Enabled by ``AGENT3_OTEL_EXPORT=1`` plus an endpoint (same env vars as the CLI).
    Runs in a daemon thread; every failure is logged and swallowed.
    """
    if os.environ.get("AGENT3_OTEL_EXPORT", "").strip().lower() not in ("1", "true", "on", "yes"):
        return False
    conf = endpoint_from_env()
    if conf is None:
        return False
    endpoint, headers = conf
    session = str(manifest.get("session") or "")
    turn = int(manifest.get("turn") or 0)
    spans = [turn_span(manifest)]
    parent = spans[0]["spanId"]
    end = float(manifest.get("ts") or 0.0)
    start = end - max(float(manifest.get("elapsed_s") or 0.0), 0.0) - 1.0
    from . import trace as _trace

    for row in _trace.read_spans(session_dir):
        if row.get("kind") == "turn":
            continue
        row_turn = int(row.get("turn") or 0)
        ts = float(row.get("ts") or 0.0)
        if row_turn != turn and not (start <= ts <= end + 1.0):
            continue
        spans.append(call_span({**row, "session": session, "turn": turn}, parent_id=parent))
    payload = build_payload(spans)

    def _work() -> None:
        try:
            ok, detail = post_payload(payload, endpoint=endpoint, headers=headers)
            if not ok:
                log.warning("otel export failed turn=%s:%s %s", session, turn, detail)
        except Exception:
            log.exception("otel export crashed")

    import threading

    threading.Thread(target=_work, name="agent3-otel", daemon=True).start()
    return True


def export_timestamp() -> float:
    """Now, as the ``since`` cursor a caller would persist after an incremental export."""
    return time.time()
