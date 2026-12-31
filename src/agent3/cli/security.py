"""``agent3 security scan`` — OSV dependency vulnerability scan (online + cached offline)."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from .. import SLUG
from ..core import security_scan as SS


def _scan(args: argparse.Namespace) -> int:
    warnings: list[str] = []
    if args.requirements:
        req = Path(args.requirements).expanduser()
        if not req.is_file():
            print(f"✗ requirements 文件不存在：{req}", file=sys.stderr, flush=True)
            return 2
        packages, warnings = SS.parse_requirements(req)
    else:
        packages = SS.installed_packages()
    if not packages:
        print("没有可扫描的包", file=sys.stderr, flush=True)
        return 2
    try:
        report = SS.scan_packages(
            packages,
            offline=args.offline,
            refresh=args.refresh,
            cache_path=args.cache,
        )
    except Exception as exc:
        print(f"✗ 扫描失败：{type(exc).__name__}: {exc}", file=sys.stderr, flush=True)
        return 2
    threshold = args.fail_on
    failing = [f for f in report.findings if SS.meets_fail_threshold(f.severity, threshold)]
    counts: dict[str, int] = {}
    for f in report.findings:
        counts[f.severity] = counts.get(f.severity, 0) + 1
    if args.json:
        print(
            json.dumps(
                {
                    "packages": len(report.packages),
                    "scanned": len(report.scanned),
                    "unscanned": [f"{p.name}=={p.version}" for p in report.unscanned],
                    "cache": report.cache_path,
                    "cache_used": report.cache_used,
                    "offline": bool(args.offline),
                    "counts": counts,
                    "fail_on": threshold,
                    "failing": len(failing),
                    "findings": [
                        {
                            "package": f.package,
                            "version": f.version,
                            "id": f.vuln_id,
                            "severity": f.severity,
                            "summary": f.summary,
                            "aliases": list(f.aliases),
                            "fixed": list(f.fixed),
                        }
                        for f in report.findings
                    ],
                    "warnings": warnings,
                },
                ensure_ascii=False,
                indent=2,
            )
        )
    else:
        for w in warnings:
            print(f"⚠ {w}")
        print(
            f"扫描 {len(report.packages)} 个包：已扫 {len(report.scanned)}，未扫 {len(report.unscanned)}"
            f"（OSV 缓存 {report.cache_path}，{'离线' if args.offline else '在线'}，"
            f"网络请求 {report.network_requests}）"
        )
        if report.findings:
            sev = " ".join(f"{k}={v}" for k, v in sorted(counts.items()))
            print(
                f"发现 {len(report.findings)} 条漏洞（{sev}）；达到 {threshold} 阈值 {len(failing)} 条"
            )
            for f in report.findings[: max(0, args.limit)]:
                fixed = f"fixed={','.join(f.fixed)}" if f.fixed else "no fixed version listed"
                print(f"  [{f.severity.upper()}] {f.vuln_id} {f.package}=={f.version} {fixed}")
                if f.summary:
                    print(f"      {f.summary[:160]}")
            if len(report.findings) > args.limit:
                print(
                    f"  …（还有 {len(report.findings) - args.limit} 条，用 --limit 或 --json 查看全部）"
                )
        else:
            print("✅ 未发现已知漏洞")
        if report.unscanned:
            names = ", ".join(f"{p.name}=={p.version}" for p in report.unscanned[:10])
            more = f" …(+{len(report.unscanned) - 10})" if len(report.unscanned) > 10 else ""
            print(f"⚠ 离线模式下这些包没有缓存结果（未扫描，不代表安全）：{names}{more}")
    if args.offline and report.unscanned and not failing:
        return 2
    if failing:
        return 1
    return 0


def cmd_security(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog=f"{SLUG} security", description="dependency vulnerability scanning (OSV)"
    )
    sub = parser.add_subparsers(dest="action", required=True)
    p_scan = sub.add_parser(
        "scan", help="scan installed packages or a requirements file via OSV (online, cached)"
    )
    p_scan.add_argument(
        "--requirements", default=None, help="pinned requirements file (name==version)"
    )
    p_scan.add_argument("--offline", action="store_true", help="use only the local OSV cache")
    p_scan.add_argument("--refresh", action="store_true", help="ignore cached query results")
    p_scan.add_argument(
        "--cache", default=None, help="OSV cache path (default ~/.agent3/cache/osv.json)"
    )
    p_scan.add_argument(
        "--fail-on",
        choices=("any", "low", "medium", "high", "critical", "none"),
        default="any",
        help="exit 1 when any finding at/above this severity exists (default: any)",
    )
    p_scan.add_argument("--limit", type=int, default=50)
    p_scan.add_argument("--json", action="store_true")
    p_scan.set_defaults(func=_scan)
    args = parser.parse_args(argv)
    return int(args.func(args))
