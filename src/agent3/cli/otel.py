"""``agent3 metrics`` and ``agent3 otel`` — aggregated dashboard + OTLP export.

``metrics`` reads the on-disk observability logs (ledger, trace spans, events) and
prints one roll-up: turn health, latency percentiles, cost/tokens, per-model split,
top tools and lifecycle events.

``otel export`` converts the same rows to OTLP/JSON spans and POSTs them to a
collector (``OTEL_EXPORTER_OTLP_TRACES_ENDPOINT`` / ``OTEL_EXPORTER_OTLP_ENDPOINT`` /
``AGENT3_OTEL_ENDPOINT``, headers from ``OTEL_EXPORTER_OTLP_HEADERS``).  With
``AGENT3_OTEL_EXPORT=1`` every finished gateway turn is exported as it completes.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

from .. import SLUG


def _dirs(output: Path | None) -> list[Path]:
    if output is not None:
        return [Path(output)]
    from ..infra import config

    return [
        config.REPO_ROOT / "gateway_runs",
        config.REPO_ROOT / "a2a_runs",
        config.REPO_ROOT / "web_runs",
        config.REPO_ROOT / "tui_runs",
        Path("runs"),
    ]


def cmd_metrics(argv: list[str] | None = None) -> int:
    from ..infra import metrics

    parser = argparse.ArgumentParser(
        prog=f"{SLUG} metrics",
        description="Aggregated dashboard: turn health, latency, cost, tools, events.",
    )
    parser.add_argument("--output", type=Path, default=None, help="output dir (default: all runs)")
    parser.add_argument(
        "--days", type=float, default=0.0, help="look-back window in days (0 = all)"
    )
    parser.add_argument("--tools", type=int, default=8, help="how many tools to list")
    parser.add_argument(
        "--reprice",
        action="store_true",
        help="also estimate the real bill for legacy list-price rows (cache-hit ratio in traces)",
    )
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    data = metrics.aggregate(_dirs(args.output), days=args.days, reprice=args.reprice)
    if args.json:
        print(json.dumps(data, ensure_ascii=False, indent=2))
    else:
        print(metrics.render_text(data, top_tools=args.tools))
    return 0


def cmd_otel(argv: list[str] | None = None) -> int:
    from ..infra import otel

    parser = argparse.ArgumentParser(
        prog=f"{SLUG} otel", description="OTLP/HTTP span export for the local observability logs."
    )
    sub = parser.add_subparsers(dest="action")
    p_exp = sub.add_parser("export", help="build OTLP spans from ledger+trace and POST them")
    p_exp.add_argument("--output", type=Path, default=None, help="output dir (default: all runs)")
    p_exp.add_argument("--days", type=float, default=0.0, help="only spans newer than N days")
    p_exp.add_argument("--endpoint", default="", help="OTLP traces URL (default: from env)")
    p_exp.add_argument(
        "--header", action="append", default=[], help="extra header k=v (repeatable)"
    )
    p_exp.add_argument(
        "--dry-run", action="store_true", help="build spans, print counts, post nothing"
    )
    p_exp.add_argument("--json", action="store_true")
    sub.add_parser("status", help="show the configured endpoint and how many spans are available")
    args = parser.parse_args(argv)

    if args.action == "status" or args.action is None:
        import os

        conf = otel.endpoint_from_env()
        dirs = _dirs(None)
        spans = 0
        for d in dirs:
            spans += len(otel.collect_spans(d))
        info = {
            "endpoint": conf[0] if conf else "",
            "headers": sorted((conf[1] if conf else {}).keys()),
            "auto_export": os.environ.get("AGENT3_OTEL_EXPORT", "") or "0",
            "available_spans": spans,
        }
        print(json.dumps(info, ensure_ascii=False, indent=2))
        return 0

    endpoint = args.endpoint.strip()
    headers: dict[str, str] = {}
    if not endpoint:
        conf = otel.endpoint_from_env()
        if conf is not None:
            endpoint, headers = conf
        elif not args.dry_run:
            print(
                "no OTLP endpoint: set OTEL_EXPORTER_OTLP_TRACES_ENDPOINT or "
                "OTEL_EXPORTER_OTLP_ENDPOINT (or pass --endpoint)",
                file=sys.stderr,
            )
            return 2
    for raw in args.header:
        key, sep, value = str(raw).partition("=")
        if sep and key.strip():
            headers[key.strip()] = value.strip()

    since = time.time() - args.days * 86400 if args.days and args.days > 0 else None
    result = otel.export_output_dir(
        _dirs(args.output), endpoint=endpoint, headers=headers, since=since, dry_run=args.dry_run
    )
    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    else:
        state = "ok" if result.get("ok") else "FAILED"
        print(
            f"otel export {state}: spans={result['spans']} traces={result['traces']} "
            f"bytes={result['bytes']} -> {result['endpoint']} ({result['detail']})"
        )
    return 0 if result.get("ok") else 1
