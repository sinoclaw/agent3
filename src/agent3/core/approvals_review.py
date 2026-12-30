"""Read-only mining of approval history → auto-approve whitelist suggestions.

Approval decisions are recorded by the gateway as ``{"kind": "approval", "tool": ...,
"approved": bool, "auto": bool, "timeout": bool, ...}`` rows in each session's
``events.jsonl``.  This module only reads those rows and suggests tool names for the
``--auto-approve-tools`` whitelist; it never edits configuration or policy.
"""

from __future__ import annotations

import json
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any


@dataclass
class ToolApprovals:
    tool: str
    manual_approved: int = 0
    auto: int = 0
    rejected: int = 0
    timeout: int = 0
    no_channel: int = 0
    last_ts: float = 0.0

    @property
    def total(self) -> int:
        return self.manual_approved + self.auto + self.rejected + self.timeout + self.no_channel


@dataclass
class ApprovalReview:
    events_scanned: int = 0
    sessions_scanned: int = 0
    tools: dict[str, ToolApprovals] = field(default_factory=dict)
    since_ts: float = 0.0


def scan_approvals(output_dir: Path | str, *, since_days: float = 0.0) -> ApprovalReview:
    """Aggregate ``approval`` events from ``<output_dir>/sessions/*/events.jsonl``."""
    root = Path(output_dir).expanduser() / "sessions"
    since_ts = time.time() - float(since_days) * 86400 if since_days and since_days > 0 else 0.0
    review = ApprovalReview(since_ts=since_ts)
    if not root.is_dir():
        return review
    for events_file in sorted(root.glob("*/events.jsonl")):
        review.sessions_scanned += 1
        try:
            lines = events_file.read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError:
            continue
        for line in lines:
            try:
                row = json.loads(line)
            except ValueError:
                continue
            if not isinstance(row, dict) or row.get("kind") != "approval":
                continue
            ts = float(row.get("ts") or 0.0)
            if since_ts and ts and ts < since_ts:
                continue
            tool = str(row.get("tool") or "").strip()
            if not tool:
                continue
            review.events_scanned += 1
            agg = review.tools.setdefault(tool, ToolApprovals(tool))
            agg.last_ts = max(agg.last_ts, ts)
            if row.get("timeout"):
                agg.timeout += 1
            elif row.get("auto") and row.get("approved"):
                agg.auto += 1
            elif str(row.get("reason") or "") == "no channel":
                agg.no_channel += 1
            elif row.get("approved"):
                agg.manual_approved += 1
            else:
                agg.rejected += 1
    return review


def suggest_whitelist(
    review: ApprovalReview,
    *,
    min_count: int = 3,
    existing: tuple[str, ...] | list[str] = (),
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Return ``(suggestions, cautions)`` — pure function over the review."""
    existing_lower = {str(t).strip().lower() for t in existing if str(t).strip()}
    suggestions: list[dict[str, Any]] = []
    cautions: list[dict[str, Any]] = []
    for tool, agg in sorted(review.tools.items(), key=lambda kv: (-kv[1].manual_approved, kv[0])):
        if tool.lower() in existing_lower:
            continue
        if agg.rejected or agg.timeout or agg.no_channel:
            cautions.append(
                {
                    "tool": tool,
                    "manual_approved": agg.manual_approved,
                    "rejected": agg.rejected,
                    "timeout": agg.timeout,
                    "no_channel": agg.no_channel,
                    "why": "过去出现过拒绝/超时/无通道，不建议自动批准",
                }
            )
            continue
        if agg.manual_approved >= int(min_count):
            suggestions.append(
                {
                    "tool": tool,
                    "manual_approved": agg.manual_approved,
                    "auto": agg.auto,
                    "why": f"{agg.manual_approved} 次人工批准，0 次拒绝/超时/无通道",
                }
            )
    return suggestions, cautions


__all__ = [
    "ApprovalReview",
    "ToolApprovals",
    "scan_approvals",
    "suggest_whitelist",
]
