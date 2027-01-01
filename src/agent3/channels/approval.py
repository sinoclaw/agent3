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

APPROVE_SESSION_WORDS = frozenset(
    {
        "/allow_tools",
        "allow_tools",
        "/allow_session",
        "allow_session",
        "本会话同意",
        "本次会话同意",
        "本会话允许",
        "session",
    }
)
APPROVE_ALWAYS_WORDS = frozenset(
    {
        "/allow_all",
        "allow_all",
        "/always",
        "/always_allow",
        "始终同意",
        "一直同意",
        "总是同意",
        "始终允许",
        "always",
    }
)


def _norm(text: str) -> str:
    return str(text or "").strip().lower().strip("。!！. ")


def is_approval_command(text: str) -> bool:
    """``True`` when the whole message is a bare /approve or /deny command."""
    return _norm(text) in APPROVAL_COMMANDS


def parse_approval_scope(text: str) -> tuple[bool, str] | None:
    """``(verdict, scope)`` for a text answer; scope is once/session/always/deny."""
    t = _norm(text)
    if t in APPROVE_ALWAYS_WORDS:
        return True, "always"
    if t in APPROVE_SESSION_WORDS:
        return True, "session"
    if t in APPROVE_WORDS:
        return True, "once"
    if t in DENY_WORDS:
        return False, "deny"
    return None


def parse_approval(text: str) -> bool | None:
    """``True`` = approve, ``False`` = deny, ``None`` = not an answer."""
    parsed = parse_approval_scope(text)
    return parsed[0] if parsed is not None else None


#: Button-click choice ids (octop-gateway vocabulary) → verdict.
CHOICE_VERDICTS = {
    "approve": True,
    "once": True,
    "allow_tools": True,
    "session": True,
    "allow_all": True,
    "always": True,
    "reject": False,
    "deny": False,
}
CHOICE_SCOPES = {
    "approve": "once",
    "once": "once",
    "allow_tools": "session",
    "session": "session",
    "allow_all": "always",
    "always": "always",
    "reject": "deny",
    "deny": "deny",
}


def verdict_from_choice(choice_id: str) -> bool | None:
    """``True`` = approve, ``False`` = deny, ``None`` = unknown choice id."""
    return CHOICE_VERDICTS.get(str(choice_id or "").strip().lower())


def scope_from_choice(choice_id: str) -> str | None:
    """``once`` / ``session`` / ``always`` / ``deny`` for a button choice id."""
    return CHOICE_SCOPES.get(str(choice_id or "").strip().lower())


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

    def __init__(
        self,
        tool: str,
        args: dict[str, Any],
        reason: str,
        request_id: str = "",
        tier: str = "local",
    ) -> None:
        self.tool = tool
        self.args = args or {}
        self.reason = reason
        self.request_id = request_id or uuid.uuid4().hex[:12]
        self.tier = tier
        self.event = threading.Event()
        self.approved: bool | None = None
        self.scope: str = "once"

    def summary(self) -> str:
        from ..core import guard

        args_text = guard.scrub(json.dumps(self.args, ensure_ascii=False))[:400]
        return (
            f"· 工具：`{self.tool}`\n"
            f"· 参数：`{args_text}`\n"
            f"· 原因：{guard.scrub(self.reason, pii=False)}"
        )


def _fence(text: str) -> str:
    import re

    runs = re.findall(r"`+", text)
    return "`" * max(3, max((len(run) for run in runs), default=0) + 1)


def build_approval_prompt(req: PendingApproval, timeout_s: float):
    """octop-gateway ``ApprovalPrompt`` with clear sections and 4 choices.

    The four choices mirror Hermes' tiers: once / this session / always / deny.
    Channels that render native cards (QQ inline keyboard, Feishu/WeCom/DingTalk
    interactive cards) show real buttons; the rest fall back to ``fallback_text``.
    """
    from octop_gateway.approval import ApprovalChoice, ApprovalPrompt

    from ..core import guard

    content = str(req.args.get("command") or req.args.get("code") or "").strip()
    if not content:
        content = json.dumps(req.args, ensure_ascii=False)
    content = guard.scrub(content)[:600]
    fence = _fence(content)
    reason = guard.scrub(req.reason, pii=False)
    high = req.tier == "high"
    title = "🔐 高风险操作需要你确认" if high else "🔐 需要你确认一个操作"
    risk_line = (
        "\n**风险等级** · 高风险：每次操作单独确认，不提供“本会话/始终同意”。\n" if high else ""
    )
    body = (
        f"**工具** · `{req.tool}`\n\n"
        f"**操作内容**\n{fence}text\n{content}\n{fence}\n\n"
        f"**触发原因** · {reason}\n"
        f"{risk_line}\n"
        f"⏳ 不操作 = 不执行；{int(timeout_s)} 秒内有效，超时自动拒绝。"
    )
    if high:
        choices = (
            ApprovalChoice(
                "approve",
                "仅本次同意",
                style="primary",
                settled="已同意（仅本次）",
                value="/approve",
            ),
            ApprovalChoice("deny", "拒绝", style="danger", settled="已拒绝", value="/deny"),
        )
    else:
        choices = (
            ApprovalChoice(
                "approve", "同意一次", style="primary", settled="已同意", value="/approve"
            ),
            ApprovalChoice(
                "allow_tools",
                "本会话同意",
                style="default",
                settled="本会话已同意",
                value="/allow_tools",
            ),
            ApprovalChoice(
                "allow_all",
                "始终同意",
                style="default",
                settled="始终已同意",
                value="/allow_all",
            ),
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
        fallback_text=(
            f"{title}\n{body}\n\n"
            + (
                "同意请回复 /approve；拒绝 /deny。"
                if high
                else "同意请回复 /approve；本会话同意 /allow_tools；始终同意 /allow_all；拒绝 /deny。"
            )
        ),
    )
