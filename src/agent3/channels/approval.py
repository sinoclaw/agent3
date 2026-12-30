"""Chat-approval protocol: when the security policy returns ``ask`` and the IM
gateway has no local TTY, the gateway asks the user in chat and waits for a
reply.  This module holds the pure parts (word lists, parsing, the pending
request object) so they can be unit-tested without octop-gateway.
"""

from __future__ import annotations

import json
import threading
import uuid
from typing import Any

APPROVE_WORDS = frozenset(
    {
        "approve",
        "/approve",
        "y",
        "yes",
        "ok",
        "okay",
        "同意",
        "允许",
        "批准",
        "可以",
        "好的",
        "好",
        "行",
    }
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


#: Button-click choice ids (octop-gateway vocabulary) → verdict.
CHOICE_VERDICTS = {
    "approve": True,
    "allow_tools": True,
    "allow_all": True,
    "reject": False,
    "deny": False,
}


def verdict_from_choice(choice_id: str) -> bool | None:
    """``True`` = approve, ``False`` = deny, ``None`` = unknown choice id."""
    return CHOICE_VERDICTS.get(str(choice_id or "").strip().lower())


def approval_interaction(message: Any) -> tuple[str, str]:
    """``(request_id, choice_id)`` of a native approval-button click, else ``("", "")``.

    octop-gateway attaches ``metadata["interaction"]`` (plus legacy
    ``octop_hitl_*`` keys) to the inbound message it synthesises for a click.
    """
    meta = getattr(message, "metadata", None)
    if not isinstance(meta, dict):
        return "", ""
    interaction = meta.get("interaction")
    if not isinstance(interaction, dict):
        interaction = {}
    request_id = str(interaction.get("request_id") or meta.get("octop_hitl_request_id") or "")
    choice_id = str(interaction.get("choice_id") or meta.get("octop_hitl_choice_id") or "")
    return request_id, choice_id


class PendingApproval:
    """One security ``ask`` waiting for the user's chat reply or button click."""

    def __init__(self, tool: str, args: dict[str, Any], reason: str, request_id: str = "") -> None:
        self.tool = tool
        self.args = args or {}
        self.reason = reason
        self.request_id = request_id or uuid.uuid4().hex[:12]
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


def build_approval_prompt(req: PendingApproval, timeout_s: float):
    """octop-gateway ``ApprovalPrompt`` with 同意 / 拒绝 buttons for ``req``.

    Channels that render native cards (QQ inline keyboard, Feishu/WeCom/DingTalk
    interactive cards) show real buttons; the rest fall back to ``fallback_text``.
    The choice ``value`` is the plain-text reply, so a text-only channel (or a
    click whose callback metadata is missing) still resolves through
    :func:`parse_approval`.
    """
    from octop_gateway.approval import ApprovalChoice, ApprovalPrompt

    title = "⚠️ 需要你确认一个操作"
    body = (
        f"{req.summary()}\n\n"
        "点下面的按钮选择，或回复 /approve（同意）/ /deny（拒绝）。"
        f"{int(timeout_s)} 秒内有效，超时自动拒绝。"
    )
    choices = (
        ApprovalChoice("approve", "同意", style="primary", settled="已同意", value="/approve"),
        ApprovalChoice("deny", "拒绝", style="danger", settled="已拒绝", value="/deny"),
    )
    return ApprovalPrompt(
        request_id=req.request_id,
        kind="approval",
        title=title,
        body=body,
        choices=choices,
        ack="✅ 已同意，正在继续执行…",
        reject_ack="❌ 已拒绝，操作已取消。",
        fallback_text=f"{title}\n{body}",
    )
