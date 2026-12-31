"""Everyday chat commands — ``/new`` ``/model`` ``/usage`` ``/compact``.

Answered in the gateway's pre-lock admission hook (like ``/stop``) so they respond
immediately even while another turn is running; state-changing commands (``/new``,
``/compact``, ``/model <name>``) refuse when the session is busy so they never race with
an in-flight turn.  Pure parsing + formatting; the actual state lives in
:class:`agent3.core.turn_engine.TurnEngine`.
"""

from __future__ import annotations

from dataclasses import dataclass

NEW_WORDS = ("/new", "/新会话")
MODEL_WORDS = ("/model", "/模型")
USAGE_WORDS = ("/usage", "/用量")
COMPACT_WORDS = ("/compact", "/压缩")

ALL_WORDS = NEW_WORDS + MODEL_WORDS + USAGE_WORDS + COMPACT_WORDS


@dataclass
class ChatOp:
    name: str  # new | model | usage | compact
    arg: str = ""


def parse_chat_op(text: str) -> ChatOp | None:
    """Parse a chat command, or ``None`` when the message is ordinary text."""
    cleaned = str(text or "").strip()
    if not cleaned:
        return None
    head, _, rest = cleaned.partition(" ")
    head = head.strip().lower()
    rest = rest.strip()
    if head in NEW_WORDS and not rest:
        return ChatOp("new")
    if head in USAGE_WORDS and not rest:
        return ChatOp("usage")
    if head in COMPACT_WORDS and not rest:
        return ChatOp("compact")
    if head in MODEL_WORDS:
        return ChatOp("model", rest)
    return None


def _busy_reply(what: str) -> str:
    return f"⏳ 当前有回合正在运行，{what}要等它结束；急着换的话先发 /stop。"


def _usage_reply(u: dict) -> str:
    model_line = f"🧠 模型：`{u['model']}`"
    if u.get("override"):
        model_line += f"（本会话覆盖；默认 `{u['default_model']}`，/model reset 恢复）"
    lines = [
        "📊 本会话用量",
        model_line,
        f"轮次：{u['turns']} · 上下文消息：{u['messages']} 条",
        f"tokens：入 {u['prompt_tokens']} / 出 {u['completion_tokens']}（共 {u['total_tokens']}）",
        f"估算费用：¥{float(u['cost_cny']):.4f}",
    ]
    if u.get("memory_bank"):
        lines.append(f"长期记忆：Hindsight bank `{u['memory_bank']}`")
    return "\n".join(lines)


def run_chat_op(op: ChatOp, engine: object, key: str) -> str:
    """Execute one parsed chat command and return the reply text."""
    if op.name == "usage":
        return _usage_reply(engine.session_usage(key))  # type: ignore[attr-defined]

    if op.name == "model":
        if not op.arg:
            u = engine.session_usage(key)  # type: ignore[attr-defined]
            lines = [
                f"🧠 当前模型：`{u['model']}`",
                f"默认模型：`{u['default_model']}`",
                "用法：`/model <模型名>` 只为本会话切换模型（下一条消息生效）；`/model reset` 恢复默认。",
            ]
            return "\n".join(lines)
        if engine.is_active(key):  # type: ignore[attr-defined]
            return _busy_reply("切换模型")
        before = engine.model_for(key)  # type: ignore[attr-defined]
        try:
            after = engine.set_model(key, op.arg)  # type: ignore[attr-defined]
        except ValueError as exc:
            return f"✗ {exc}"
        except Exception as exc:  # noqa: BLE001
            return f"✗ 切换模型失败：{type(exc).__name__}: {exc}"
        if after == before and (op.arg or "").strip().lower() in ("reset", "default", "默认"):
            return f"🧠 已恢复默认模型：`{after}`"
        return f"🧠 本会话模型已切换：`{before}` → `{after}`（下一条消息生效；`/model reset` 恢复默认）"

    if op.name == "new":
        if engine.is_active(key):  # type: ignore[attr-defined]
            return _busy_reply("开新会话")
        try:
            res = engine.reset_session(key)  # type: ignore[attr-defined]
        except Exception as exc:  # noqa: BLE001
            return f"✗ 开新会话失败：{type(exc).__name__}: {exc}"
        return (
            f"🆕 已开始新会话：清空 {res.get('archived', 0)} 条上下文消息并归档；"
            "轮次/用量计数已归零。工作区文件与长期记忆保留。"
        )

    if op.name == "compact":
        if engine.is_active(key):  # type: ignore[attr-defined]
            return _busy_reply("手动压缩")
        try:
            res = engine.compact_session(key)  # type: ignore[attr-defined]
        except Exception as exc:  # noqa: BLE001
            return f"✗ 压缩失败：{type(exc).__name__}: {exc}"
        if res.get("compacted"):
            profile = f" · 策略 {res['profile']}" if res.get("profile") else ""
            return (
                f"🗜 已压缩历史：{res['before_messages']} → {res['after_messages']} 条消息，"
                f"折叠 {res['dropped_messages']} 条旧消息；字符 {res['chars_before']} → {res['chars_after']}"
                f"（摘要 {res['summary_chars']} 字{profile}）。原始消息已归档到 messages.archive.jsonl。"
            )
        if res.get("reason") == "empty":
            return "没有可压缩的历史（当前上下文为空）。"
        if res.get("reason") == "too_short":
            return f"历史太短，暂不需要压缩（当前只有 {res.get('messages', 0)} 条消息）。"
        return f"✗ 压缩失败：{res.get('error') or res.get('reason') or '未知原因'}"

    return "（未知命令）"


__all__ = ["ChatOp", "parse_chat_op", "run_chat_op", "ALL_WORDS"]
