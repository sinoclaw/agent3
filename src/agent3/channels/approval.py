"""Chat-approval protocol: when the security policy returns ``ask`` and the IM
gateway has no local TTY, the gateway asks the user in chat and waits for a
reply.  This module holds the pure parts (word lists, parsing, the pending
request object) so they can be unit-tested without octop-gateway.
"""

from __future__ import annotations

import json
import threading
from typing import Any

APPROVE_WORDS = frozenset(
    {"approve", "/approve", "y", "yes", "ok", "okay", "同意", "允许", "批准", "可以", "好的", "好", "行"}
)
DENY_WORDS = frozenset(
    {"deny", "/deny", "n", "no", "拒绝", "不同意", "不要", "不行", "取消", "cancel", "stop"}
)

#: Explicit command forms of the approval reply.  With nothing pending they get a
#: canned notice instead of being routed to the model (which would burn a turn).
APPROVAL_COMMANDS = frozenset({"/approve", "/deny", "approve", "deny"})


def _norm(text: str) -> str:
    return str(text or "").strip().lower().strip("。!！. ")


def is_approval_command(text: str) -> bool:
    """``True`` when the whole message is a bare /approve or /deny command."""
    return _norm(text) in APPROVAL_COMMANDS


def parse_approval(text: str) -> bool | None:
    """``True`` = approve, ``False`` = deny, ``None`` = not an answer."""
    t = _norm(text)
    if t in APPROVE_WORDS:
        return True
    if t in DENY_WORDS:
        return False
    return None


class PendingApproval:
    """One security ``ask`` waiting for the user's chat reply."""

    def __init__(self, tool: str, args: dict[str, Any], reason: str) -> None:
        self.tool = tool
        self.args = args or {}
        self.reason = reason
        self.event = threading.Event()
        self.approved: bool | None = None

    def summary(self) -> str:
        from ..core import guard

        args_text = guard.scrub(json.dumps(self.args, ensure_ascii=False))[:400]
        return (
            f"· 工具：`{self.tool}`\n"
            f"· 参数：`{args_text}`\n"
            f"· 原因：{guard.scrub(self.reason, pii=False)}"
        )
