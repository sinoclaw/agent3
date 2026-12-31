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
GOAL_WORDS = ("/goal", "/目标")
LOOP_WORDS = ("/loop", "/循环")

ALL_WORDS = NEW_WORDS + MODEL_WORDS + USAGE_WORDS + COMPACT_WORDS + GOAL_WORDS + LOOP_WORDS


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
    if head in GOAL_WORDS:
        return ChatOp("goal", rest)
    if head in LOOP_WORDS:
        return ChatOp("loop", rest)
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


def parse_loop_arg(arg: str) -> tuple[str, str]:
    """Parse ``<schedule> [|] <prompt>`` (cron schedule semantics); raises ValueError."""
    from ..tools.cron import validate_schedule

    text = str(arg or "").strip()
    if not text:
        raise ValueError("缺少 schedule 和内容")
    if "|" in text:
        left, right = text.split("|", 1)
        schedule = validate_schedule(left.strip())
        prompt = right.strip()
        if not prompt:
            raise ValueError("缺少循环任务内容（在 | 后面写提示词）")
        return schedule, prompt
    tokens = text.split()
    head = tokens[0].lower()
    sizes = list(range(1, min(5, len(tokens)) + 1))
    if head in ("once", "at"):
        sizes = [n for n in (3, 2) if n <= len(tokens)]
    for n in sizes:
        try:
            schedule = validate_schedule(" ".join(tokens[:n]))
        except ValueError:
            continue
        prompt = " ".join(tokens[n:]).strip()
        if not prompt:
            raise ValueError("缺少循环任务内容")
        return schedule, prompt
    raise ValueError(
        "无法识别 schedule（例：/loop every 30m | 汇报进度；/loop daily 09:00 | 每日总结）"
    )


def _goal_reply(engine: object, key: str, arg: str) -> str:
    import time

    if not arg:
        goal = engine.goal_for(key)  # type: ignore[attr-defined]
        if not goal:
            return (
                "🎯 当前没有目标。\n"
                "用法：`/goal <目标描述>` 设置持久目标（每轮注入提示）；`/goal clear` 清除。"
            )
        when = time.strftime("%Y-%m-%d %H:%M", time.localtime(goal.get("created_at") or 0))
        return (
            f"🎯 当前目标（第 {goal.get('turns', 0)} 轮，设置于 {when}）：\n{goal['text']}\n"
            "修改：`/goal <新目标>`；清除：`/goal clear`"
        )
    if arg.lower() in ("clear", "done", "reset", "完成", "清除"):
        prev = engine.clear_goal(key)  # type: ignore[attr-defined]
        if not prev:
            return "当前没有目标。"
        text = prev["text"]
        if len(text) > 80:
            text = text[:77] + "…"
        return f"🎯 已清除目标：{text}"
    prev = engine.goal_for(key)  # type: ignore[attr-defined]
    try:
        goal = engine.set_goal(key, arg)  # type: ignore[attr-defined]
    except ValueError as exc:
        return f"✗ 目标未设置：{exc}"
    except Exception as exc:  # noqa: BLE001
        return f"✗ 设置目标失败：{type(exc).__name__}: {exc}"
    prefix = "已更新持久目标" if prev else "已记录持久目标"
    return (
        f"🎯 {prefix}：\n{goal['text']}\n"
        "（从下一轮开始每轮注入提示；`/goal` 查看，`/goal clear` 清除）"
    )


def _loop_reply(op: ChatOp, engine: object, key: str, context: dict | None) -> str:
    if not op.arg.strip():
        return (
            "🔁 用法：`/loop <schedule> | <提示词>`\n"
            "schedule 复用 cron：`every 30m`、`daily 09:00`、`once 2026-12-31 09:00`、`0 9 * * 1-5`\n"
            "例：`/loop every 2h | 检查任务进度并汇报`"
        )
    ctx = context or {}
    cron_store = ctx.get("cron_store")
    channel_id = str(ctx.get("channel_id") or "")
    subject = ctx.get("subject")
    if cron_store is None or not channel_id or not subject:
        return (
            "✗ /loop 需要在网关聊天中使用（需要 cron store 和可回传的通道）；"
            "命令行可用 `agent3 cron add ...`"
        )
    try:
        schedule, prompt = parse_loop_arg(op.arg)
    except ValueError as exc:
        return f"✗ {exc}"
    if len(prompt) > 2000:
        return f"✗ 循环任务内容过长（{len(prompt)} 字，最多 2000）"
    try:
        from ..tools.cron import fmt_time

        job = cron_store.add(
            schedule,
            prompt,
            key,
            channel_id=channel_id,
            subject=subject,
            label="loop",
        )
    except Exception as exc:  # noqa: BLE001
        return f"✗ 创建循环任务失败：{type(exc).__name__}: {exc}"
    return (
        f"🔁 已创建循环任务 `{job.id}`：{job.schedule} · 下次 {fmt_time(job.next_run)}\n"
        f"内容：{prompt[:160]}{'…' if len(prompt) > 160 else ''}\n"
        f"管理：`agent3 cron list` / `agent3 cron remove {job.id}`"
    )


def run_chat_op(
    op: ChatOp, engine: object, key: str, context: dict | None = None
) -> str:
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

    if op.name == "goal":
        return _goal_reply(engine, key, op.arg.strip())

    if op.name == "loop":
        return _loop_reply(op, engine, key, context)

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


__all__ = ["ChatOp", "parse_chat_op", "parse_loop_arg", "run_chat_op", "ALL_WORDS"]
