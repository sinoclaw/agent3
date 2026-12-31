"""``agent3 approvals review`` — read-only auto-approve whitelist suggestions from history."""

from __future__ import annotations

import argparse
import json
import time
from pathlib import Path

from .. import SLUG
from ..core import approvals_review as AR
from ..infra import config


def _review(args: argparse.Namespace) -> int:
    out = Path(args.output).expanduser()
    if not (out / "sessions").is_dir():
        print(f"✗ 没有找到会话目录：{out / 'sessions'}", flush=True)
        return 2
    review = AR.scan_approvals(out, since_days=args.since_days)
    if args.whitelist is None:
        existing = config.parse_tool_names(config.DEFAULT_AUTO_APPROVE_TOOLS)
    else:
        existing = config.parse_tool_names(args.whitelist)
    suggestions, cautions = AR.suggest_whitelist(
        review, min_count=args.min_count, existing=existing
    )
    if args.json:
        print(
            json.dumps(
                {
                    "output": str(out),
                    "sessions_scanned": review.sessions_scanned,
                    "events_scanned": review.events_scanned,
                    "existing_whitelist": list(existing),
                    "tools": [
                        {
                            "tool": t.tool,
                            "manual_approved": t.manual_approved,
                            "auto": t.auto,
                            "rejected": t.rejected,
                            "timeout": t.timeout,
                            "no_channel": t.no_channel,
                            "total": t.total,
                            "last_ts": t.last_ts,
                        }
                        for t in sorted(
                            review.tools.values(), key=lambda x: (-x.manual_approved, x.tool)
                        )
                    ],
                    "suggestions": suggestions,
                    "cautions": cautions,
                },
                ensure_ascii=False,
                indent=2,
            )
        )
        return 0
    print(
        f"审批历史：{review.sessions_scanned} 个会话 / {review.events_scanned} 条 approval 事件；"
        f"当前白名单：{', '.join(existing) or '（空）'}"
    )
    if not review.tools:
        print("没有发现审批事件。")
        return 0
    print(f"{'tool':<16} {'人工批准':>6} {'自动':>4} {'拒绝':>4} {'超时':>4} {'无通道':>5}  最近")
    for t in sorted(review.tools.values(), key=lambda x: (-x.manual_approved, x.tool)):
        recent = time.strftime("%m-%d %H:%M", time.localtime(t.last_ts)) if t.last_ts else "-"
        print(
            f"{t.tool:<16} {t.manual_approved:>8} {t.auto:>4} {t.rejected:>4} {t.timeout:>4} "
            f"{t.no_channel:>7}  {recent}"
        )
    if suggestions:
        print(f"\n建议加入白名单（人工批准 ≥{args.min_count} 且从未拒绝/超时/无通道）：")
        for s in suggestions:
            print(f"  + {s['tool']} — {s['why']}")
        print(
            f"  示例：--auto-approve-tools {','.join(list(existing) + [s['tool'] for s in suggestions])}"
        )
    else:
        print(
            f"\n没有满足条件的建议（门槛：人工批准 ≥{args.min_count} 且 0 拒绝/0 超时/0 无通道）。"
        )
    if cautions:
        print("\n不建议自动批准的工具：")
        for c in cautions:
            print(
                f"  ! {c['tool']} — 批准 {c['manual_approved']} / 拒绝 {c['rejected']} / "
                f"超时 {c['timeout']} / 无通道 {c['no_channel']}"
            )
    print(
        "\n⚠ 这只是只读建议：不会修改任何配置或策略。采纳前请人工核对参数范围，并在真实 IM 渠道验证。"
    )
    return 0


def cmd_approvals(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog=f"{SLUG} approvals", description="inspect approval history (read-only)"
    )
    sub = parser.add_subparsers(dest="action", required=True)
    p_review = sub.add_parser(
        "review", help="mine approval events and suggest auto-approve whitelist entries"
    )
    p_review.add_argument(
        "--output", default="gateway_runs", help="gateway output dir (holds sessions/)"
    )
    p_review.add_argument("--min-count", type=int, default=3)
    p_review.add_argument("--since-days", type=float, default=0.0, help="0 = all history")
    p_review.add_argument(
        "--whitelist",
        default=None,
        help="existing whitelist (default: config.DEFAULT_AUTO_APPROVE_TOOLS)",
    )
    p_review.add_argument("--json", action="store_true")
    p_review.set_defaults(func=_review)
    args = parser.parse_args(argv)
    return int(args.func(args))
