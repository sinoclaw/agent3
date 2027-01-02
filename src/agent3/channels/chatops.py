"""Everyday chat commands — ``/new`` ``/model`` ``/usage`` ``/compact``.

Answered in the gateway's pre-lock admission hook (like ``/stop``) so they respond
immediately even while another turn is running; state-changing commands (``/new``,
``/compact``, ``/model <name>``) refuse when the session is busy so they never race with
an in-flight turn.  Pure parsing + formatting; the actual state lives in
:class:`agent3.core.turn_engine.TurnEngine`.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

NEW_WORDS = ("/new", "/新会话")
MODEL_WORDS = ("/model", "/模型")
USAGE_WORDS = ("/usage", "/用量")
COMPACT_WORDS = ("/compact", "/compress", "/压缩")
GOAL_WORDS = ("/goal", "/目标")
LOOP_WORDS = ("/loop", "/循环")
HELP_WORDS = ("/help", "/帮助")
VERSION_WORDS = ("/version", "/v", "/版本")
CONTEXT_WORDS = ("/context", "/ctx", "/上下文")
TITLE_WORDS = ("/title", "/标题")
SAVE_WORDS = ("/save", "/导出")
MEMORY_WORDS = ("/memory", "/记忆")
APPROVALS_WORDS = ("/approvals", "/审批")
UNDO_WORDS = ("/undo", "/撤销")
RETRY_WORDS = ("/retry", "/重试")
QUEUE_WORDS = ("/queue", "/q", "/队列")
STEER_WORDS = ("/steer", "/s", "/纠正")
BTW_WORDS = ("/btw", "/旁问")
REFINE_WORDS = ("/refine", "/提炼")
AGENTS_WORDS = ("/agents", "/tasks", "/任务")
LEARN_WORDS = ("/learn", "/学习")
PLAN_WORDS = ("/plan", "/计划")
BUSY_WORDS = ("/busy", "/忙时")
KANBAN_WORDS = ("/kanban", "/看板")
FOOTER_WORDS = ("/footer", "/页脚")
RELOAD_WORDS = ("/reload", "/重载")
BG_WORDS = ("/bg", "/后台")
BRANCH_WORDS = ("/branch", "/分支")
REVIEW_WORDS = ("/review", "/审查")
VOICE_WORDS = ("/voice", "/语音")
RESUME_CONVO_WORDS = ("/resume", "/召回")
INIT_WORDS = ("/init", "/初始化")
PERSONALITY_WORDS = ("/personality", "/人格")
DISCARD_WORDS = ("/discard", "/丢弃")
AUTOPRUNE_WORDS = ("/autoprune", "/自动清理")
BLUEPRINT_WORDS = ("/blueprint", "/蓝图")
CURATOR_WORDS = ("/curator", "/技能维护")
SUGGESTIONS_WORDS = ("/suggestions", "/建议")
REASONING_WORDS = ("/reasoning", "/推理")
FAST_WORDS = ("/fast", "/加速")
MOA_WORDS = ("/moa", "/集成")
ROLLBACK_WORDS = ("/rollback", "/回滚")

# canonical command name -> (alias words, whether the command accepts an argument)
_COMMAND_WORDS: dict[str, tuple[tuple[str, ...], bool]] = {
    "new": (NEW_WORDS, False),
    "model": (MODEL_WORDS, True),
    "usage": (USAGE_WORDS, False),
    "compact": (COMPACT_WORDS, False),
    "goal": (GOAL_WORDS, True),
    "loop": (LOOP_WORDS, True),
    "help": (HELP_WORDS, True),
    "version": (VERSION_WORDS, False),
    "context": (CONTEXT_WORDS, False),
    "title": (TITLE_WORDS, True),
    "save": (SAVE_WORDS, True),
    "memory": (MEMORY_WORDS, True),
    "approvals": (APPROVALS_WORDS, True),
    "undo": (UNDO_WORDS, True),
    "retry": (RETRY_WORDS, False),
    "queue": (QUEUE_WORDS, True),
    "steer": (STEER_WORDS, True),
    "btw": (BTW_WORDS, True),
    "refine": (REFINE_WORDS, False),
    "agents": (AGENTS_WORDS, False),
    "learn": (LEARN_WORDS, True),
    "plan": (PLAN_WORDS, True),
    "busy": (BUSY_WORDS, True),
    "kanban": (KANBAN_WORDS, True),
    "footer": (FOOTER_WORDS, True),
    "reload": (RELOAD_WORDS, True),
    "bg": (BG_WORDS, True),
    "branch": (BRANCH_WORDS, True),
    "review": (REVIEW_WORDS, True),
    "voice": (VOICE_WORDS, True),
    "resume": (RESUME_CONVO_WORDS, True),
    "init": (INIT_WORDS, True),
    "personality": (PERSONALITY_WORDS, True),
    "discard": (DISCARD_WORDS, True),
    "autoprune": (AUTOPRUNE_WORDS, True),
    "blueprint": (BLUEPRINT_WORDS, True),
    "curator": (CURATOR_WORDS, True),
    "suggestions": (SUGGESTIONS_WORDS, True),
    "reasoning": (REASONING_WORDS, True),
    "fast": (FAST_WORDS, True),
    "moa": (MOA_WORDS, True),
    "rollback": (ROLLBACK_WORDS, True),
}

# alias word -> (canonical command name, accepts_arg)
_COMMAND_BY_WORD: dict[str, tuple[str, bool]] = {
    word: (name, takes_arg) for name, (words, takes_arg) in _COMMAND_WORDS.items() for word in words
}

ALL_WORDS = tuple(_COMMAND_BY_WORD)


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
    spec = _COMMAND_BY_WORD.get(head)
    if spec is None:
        return None
    name, takes_arg = spec
    if not takes_arg and rest:
        return None
    return ChatOp(name, rest)


def _busy_reply(what: str) -> str:
    return f"⏳ 当前有回合正在运行，{what}要等它结束；急着换的话先发 /stop。"


def _hit_pct(cache_read: Any, prompt_tokens: Any) -> str:
    """Cache-hit share of the input tokens, e.g. ``"93%"``."""
    pt = int(prompt_tokens or 0)
    if not pt:
        return "0%"
    return f"{100.0 * int(cache_read or 0) / pt:.0f}%"


def _usage_reply(u: dict) -> str:
    model_line = f"🧠 模型：`{u['model']}`"
    if u.get("override"):
        model_line += f"（本会话覆盖；默认 `{u['default_model']}`，/model reset 恢复）"
    lines = [
        "📊 本会话用量",
        model_line,
        f"轮次：{u['turns']} · 上下文消息：{u['messages']} 条",
        f"tokens：入 {u['prompt_tokens']} / 出 {u['completion_tokens']}（共 {u['total_tokens']}）"
        + (
            f" · 输入缓存命中 {int(u.get('cache_read_tokens') or 0)}"
            f"（{_hit_pct(u.get('cache_read_tokens'), u['prompt_tokens'])}）"
            if u.get("prompt_tokens")
            else ""
        ),
        f"估算费用：¥{float(u['cost_cny']):.4f}（缓存命中按 1/10 计价）",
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
    except Exception as exc:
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
    except Exception as exc:
        return f"✗ 创建循环任务失败：{type(exc).__name__}: {exc}"
    return (
        f"🔁 已创建循环任务 `{job.id}`：{job.schedule} · 下次 {fmt_time(job.next_run)}\n"
        f"内容：{prompt[:160]}{'…' if len(prompt) > 160 else ''}\n"
        f"管理：`agent3 cron list` / `agent3 cron remove {job.id}`"
    )


HELP_TEXT = """🤖 agent³ 聊天命令
会话：/new 新会话 · /title [标题] 改名 · /save [md|json] [文件名] 导出 · /undo [N] 撤销最近 N 轮 · /retry 重试上一条
上下文：/context (/ctx) 占用 · /compact (/compress) 立即压缩 · /model [名字|reset] 模型
记忆：/memory [查询] 长期记忆 · /approvals 审批策略 · /refine 立即复盘写技能
控制：/status · /stop · /pause [分钟|off] [原因] · /unpause · /restart
目标/任务：/goal [目标|clear] · /loop <schedule> | <提示词> · /queue [内容|clear] · /steer <修正> · /btw <问题> · /agents 运行中任务
技能/计划：/learn <描述> 从描述学技能 · /plan <任务> 写 markdown 计划（不执行）
忙碌模式：/busy [steer|queue] 忙时普通消息是中途纠正还是排队
看板：/kanban [list|add|show|move|done|comment] 工作区任务板（kanban.json）
页脚：/footer [on|off|status] 回复末尾显示模型/耗时/用量/费用
重载：/reload skills 重新读取技能列表并重建当前会话的 agent
后台：/bg <prompt> 在独立后台会话运行提示词，完成后把结果发回本聊天
分支：/branch [save <名>|list|use <名>|delete <名>] 当前对话的本地分支快照
审查：/review [说明] 用独立无上下文的一次模型调用审查最近的对话/工作
语音：/voice [on|off|tts|status] 回复附带 TTS 语音（on=仅语音，tts=文字+语音）
召回：/resume [list|search q|名字|#N] 召回历史会话（分支快照 / 归档对话）
初始化：/init [说明] 扫描当前工作区生成/更新 AGENTS.md（调用一次模型）
人格：/personality [名字|文本|none] 查看/设置本会话人格覆盖（PERSONALITY.md）
丢弃：/discard 丢弃最近一条中断回合通知（不重跑）
自动清理：/autoprune [on [天数]|off|status] 旧会话自动清理策略（下次启动生效）
蓝图：/blueprint <任务> 生成多步自动化蓝图 markdown（调用一次模型，不执行）
技能维护：/curator [status|list|run] 技能清单/触发复盘
建议：/suggestions [accept N|dismiss N|catalog|clear] 自动化建议（采纳会创建 cron 任务）
推理：/reasoning [级别|off|status] 本会话 provider 推理强度透传（reasoning_effort）
加速：/fast [on|off|status] 本会话 provider 优先档（service_tier=priority）
集成：/moa <提示词> 多模型提议 + 汇总（Mixture of Agents，多次模型调用）
回滚：/rollback [检查点] [--all] 列出/恢复工作区文件检查点（每回合自动快照，保留最近 10 个）
用量：/usage 本会话用量 · /version 版本
其他：/approve /deny 审批回复；/help 本帮助"""


def _help_reply(arg: str) -> str:
    if not arg:
        return HELP_TEXT
    needle = arg.strip().lower()
    lines = [ln for ln in HELP_TEXT.splitlines() if needle in ln.lower()]
    return "\n".join(lines) if lines else f"没有匹配 `{arg}` 的命令。\n{HELP_TEXT}"


def _context_reply(engine: object, key: str) -> str:
    info = engine.context_info(key)  # type: ignore[attr-defined]
    pct = 0.0
    if info["threshold_chars"]:
        pct = min(100.0, info["chars"] * 100.0 / info["threshold_chars"])
    lines = [
        "📊 上下文占用",
        f"模型：`{info['model']}` · 消息 {info['messages']} 条（用户轮 {info['user_turns']}）· 字符 {info['chars']}",
        f"压缩策略：`{info['profile']}` · 阈值 {info['threshold_chars']} 字符（当前 {pct:.1f}%）",
        f"本会话累计 tokens：{info['total_tokens']}（入 {info['last_prompt_tokens']} / 出 {info['last_completion_tokens']}）· 估算 ¥{info['cost_cny']:.4f}",
    ]
    if info.get("title"):
        lines.append(f"标题：{info['title']}")
    if info.get("goal"):
        lines.append("已有持久目标：/goal 查看")
    return "\n".join(lines)


def _title_reply(engine: object, key: str, arg: str) -> str:
    if not arg:
        current = engine.get_title(key)  # type: ignore[attr-defined]
        return (
            f"🏷 当前标题：{current}"
            if current
            else "🏷 当前没有标题。用法：`/title <标题>`；清除：`/title clear`"
        )
    try:
        title = engine.set_title(key, arg)  # type: ignore[attr-defined]
    except Exception as exc:
        return f"✗ 设置标题失败：{exc}"
    return "🏷 已清除会话标题。" if not title else f"🏷 会话标题已设置：{title}"


def _save_reply(engine: object, key: str, arg: str) -> str:
    parts = arg.split()
    fmt = "md"
    name = ""
    if parts and parts[0].lower() in ("md", "markdown", "json"):
        fmt = parts.pop(0).lower()
    if parts:
        name = parts[0]
    if len(parts) > 1:
        return "用法：`/save [md|json] [文件名]`"
    try:
        path = engine.export_session(key, fmt=fmt, name=name)  # type: ignore[attr-defined]
    except Exception as exc:
        return f"✗ 导出失败：{exc}"
    return f"💾 已导出当前会话：`{path}`（{path.stat().st_size if hasattr(path, 'stat') else '?'} bytes）"


def _memory_reply(engine: object, key: str, arg: str, context: dict | None) -> str:
    bank = getattr(engine, "memory_bank", None) or (context or {}).get("memory_bank")
    if not arg.strip():
        if not bank:
            return "🧠 长期记忆未启用（启动网关时加 `--memory-bank <bank>`）。"
        return (
            f"🧠 长期记忆 bank：`{bank}`（Hindsight）。\n"
            "用法：`/memory <查询词>` 检索长期记忆；读取/写入由 `memory_recall` / `memory_save` 工具完成。"
        )
    if not bank:
        return "🧠 长期记忆未启用，无法查询（启动网关时加 `--memory-bank <bank>`）。"
    try:
        from ..tools import memory as memory_mod

        text = memory_mod.recall_text(arg.strip(), bank_id=bank)
    except Exception as exc:
        return f"✗ 记忆查询失败：{type(exc).__name__}: {exc}"
    text = str(text or "").strip()
    if len(text) > 3000:
        text = text[:3000] + "…"
    return text or "（长期记忆里没有相关记录）"


def _approvals_reply(engine: object, key: str, context: dict | None) -> str:
    ctx = context or {}
    security = ctx.get("security") or getattr(engine, "security", "?")
    tools = ctx.get("auto_approve_tools")
    if tools is None:
        tools = []
    names = "、".join(f"`{t}`" for t in tools) if tools else "（无）"
    lines = [
        "🛡 审批策略（只读）",
        f"安全模式：`{security}`",
        f"免审批工具：{names}",
        "待确认操作可回复 `/approve` 或 `/deny`；查看历史与白名单建议：`agent3 approvals review`。",
    ]
    return "\n".join(lines)


def _agents_reply(engine: object, key: str, context: dict | None) -> str:
    ctx = context or {}
    active = []
    if hasattr(engine, "active_sessions"):
        try:
            active = list(engine.active_sessions())  # type: ignore[attr-defined]
        except Exception:
            active = []
    lines = ["👥 运行中回合：" + ("无" if not active else "、".join(f"`{s}`" for s in active))]
    store = ctx.get("cron_store")
    if store is not None:
        try:
            jobs = list(store.list())
        except Exception:
            jobs = []
        if jobs:
            lines.append("⏰ 定时任务：")
            for job in jobs:
                prompt = str(getattr(job, "prompt", "") or "").replace("\n", " ")[:60]
                lines.append(
                    f"- `{getattr(job, 'id', '?')}` {getattr(job, 'schedule', '?')} · {prompt}"
                )
        else:
            lines.append("⏰ 定时任务：无")
    pending_approvals = ctx.get("pending_approvals") or []
    pending_clarifies = ctx.get("pending_clarifies") or []
    if pending_approvals:
        lines.append("🛡 待确认操作：" + "、".join(f"`{k}`" for k in pending_approvals))
    if pending_clarifies:
        lines.append("❓ 待回答问题：" + "、".join(f"`{k}`" for k in pending_clarifies))
    return "\n".join(lines)


def _kanban_parse_options(tokens: list[str], allowed: set[str]) -> tuple[list[str], dict[str, str]]:
    rest: list[str] = []
    opts: dict[str, str] = {}
    i = 0
    while i < len(tokens):
        tok = tokens[i]
        if tok.startswith("--") and len(tok) > 2 and i + 1 < len(tokens):
            name = tok[2:]
            if name in allowed:
                opts[name] = tokens[i + 1]
                i += 2
                continue
        rest.append(tok)
        i += 1
    return rest, opts


def _kanban_reply(engine: object, key: str, arg: str) -> str:
    from ..tools import kanban as kb

    ws = engine.workspace_for(key)  # type: ignore[attr-defined]
    tokens = arg.split()
    sub = tokens[0].lower() if tokens else "list"
    rest_tokens = tokens[1:]

    if sub in ("list", "ls", "列表"):
        status = rest_tokens[0].lower() if rest_tokens else ""
        try:
            data = kb.list_tasks(ws, status=status, limit=30)
        except Exception as exc:
            return f"✗ 看板列表失败：{exc}"
        counts = data.get("counts") or {}
        head = " · ".join(f"{k}:{v}" for k, v in counts.items() if v)
        lines = [f"🗂 看板（共 {data.get('total', 0)} 张" + (f"；{head}" if head else "") + "）"]
        if not data.get("tasks"):
            lines.append("（没有卡片；用 `/kanban add <标题>` 新建）")
        for t in data.get("tasks", []):
            tags = f" #{' #'.join(t.get('tags') or [])}" if t.get("tags") else ""
            lines.append(f"- `{t['id']}` [{t['status']}/{t['priority']}] {t['title']}{tags}")
        if data.get("total", 0) > data.get("shown", 0):
            lines.append(f"（仅显示 {data.get('shown')} / {data.get('total')} 张）")
        return "\n".join(lines)

    if sub in ("add", "new", "新增", "添加"):
        title_tokens, opts = _kanban_parse_options(
            rest_tokens, {"priority", "status", "tags", "assignee"}
        )
        title = " ".join(title_tokens).strip()
        if not title:
            return "用法：`/kanban add <标题> [--priority high|normal|low] [--status todo|doing|review|done|blocked] [--tags a,b] [--assignee 名字]`"
        try:
            task = kb.add_task(ws, title, **opts)
        except Exception as exc:
            return f"✗ 新建卡片失败：{exc}"
        return f"🗂 已新建 `{task['id']}` [{task['status']}/{task['priority']}] {task['title']}"

    if sub in ("show", "查看", "详情"):
        if not rest_tokens:
            return "用法：`/kanban show <id>`"
        try:
            t = kb.show_task(ws, rest_tokens[0])
        except Exception as exc:
            return f"✗ 查看卡片失败：{exc}"
        lines = [
            f"🗂 `{t['id']}` {t['title']}",
            f"状态：{t['status']} · 优先级：{t['priority']} · 负责人：{t.get('assignee') or '-'} · 标签：{' '.join(t.get('tags') or []) or '-'}",
        ]
        if t.get("description"):
            lines.append("描述：" + str(t["description"])[:800])
        comments = t.get("comments") or []
        lines.append(f"评论（{len(comments)}）：")
        for c in comments[-5:]:
            lines.append(f"- {c.get('ts', '')} {str(c.get('text', ''))[:200]}")
        return "\n".join(lines)

    if sub in ("move", "移动", "update", "更新"):
        if len(rest_tokens) < 2:
            return "用法：`/kanban move <id> <todo|doing|review|done|blocked>`"
        tid, status = rest_tokens[0], rest_tokens[1].lower()
        try:
            t = kb.update_task(ws, tid, status=status)
        except Exception as exc:
            return f"✗ 移动卡片失败：{exc}"
        return f"🗂 `{t['id']}` 已移动到 `{t['status']}`：{t['title']}"

    if sub in ("done", "完成"):
        if not rest_tokens:
            return "用法：`/kanban done <id>`"
        try:
            t = kb.update_task(ws, rest_tokens[0], status="done")
        except Exception as exc:
            return f"✗ 完成卡片失败：{exc}"
        return f"✅ `{t['id']}` 已完成：{t['title']}"

    if sub in ("comment", "评论"):
        if len(rest_tokens) < 2:
            return "用法：`/kanban comment <id> <内容>`"
        tid, text = rest_tokens[0], " ".join(rest_tokens[1:]).strip()
        try:
            t = kb.comment_task(ws, tid, text)
        except Exception as exc:
            return f"✗ 评论失败：{exc}"
        return f"💬 已给 `{t['id']}` 添加评论（共 {len(t.get('comments') or [])} 条）"

    if sub in ("help", "帮助"):
        return (
            "🗂 /kanban 用法（工作区任务板，本地文件 `.agent3/kanban.json`）\n"
            "`/kanban` 或 `/kanban list [status]` 列表 · `/kanban add <标题> [--priority …] [--status …] [--tags a,b]`\n"
            "`/kanban show <id>` 详情 · `/kanban move <id> <status>` 改状态 · `/kanban done <id>` 完成 · `/kanban comment <id> <内容>`"
        )
    return "（未知 /kanban 子命令；可用：list add show move done comment）"


def format_runtime_footer(
    *,
    model: str,
    elapsed_s: float,
    prompt_tokens: int,
    completion_tokens: int,
    cost_cny: float,
    cache_read_tokens: int = 0,
    turns: int = 0,
    tool_calls: int = 0,
) -> str:
    """One-line runtime metadata footer (off unless the chat enabled /footer)."""
    short_model = str(model or "").rsplit("/", 1)[-1]
    parts = [short_model] if short_model else []
    parts.append(f"{elapsed_s:.1f}s" if elapsed_s >= 1 else "<1s")
    parts.append(f"{prompt_tokens:,} in / {completion_tokens:,} out")
    if cache_read_tokens:
        parts.append(f"hit {_hit_pct(cache_read_tokens, prompt_tokens)}")
    parts.append(f"¥{cost_cny:.4f}")
    if turns:
        parts.append(f"turn {turns}")
    if tool_calls:
        parts.append(f"tools {tool_calls}")
    return "🧭 " + " · ".join(parts)


def _branch_reply(engine: object, key: str, arg: str) -> str:
    tokens = arg.split()
    sub = tokens[0].lower() if tokens else "save"
    rest = tokens[1:]

    if sub in ("list", "ls", "列表"):
        try:
            branches = engine.list_branches(key)  # type: ignore[attr-defined]
        except Exception as exc:
            return f"✗ 读取分支失败：{exc}"
        if not branches:
            return "🌿 还没有分支快照；用 `/branch [名字]` 保存当前对话。"
        lines = [f"🌿 分支（{len(branches)} 个）："]
        for b in branches:
            when = time.strftime("%m-%d %H:%M", time.localtime(b.get("ts") or 0))
            lines.append(
                f"- `{b['name']}` · {b.get('messages', 0)} 条消息 / {b.get('turns', 0)} 轮 · {when}"
            )
        return "\n".join(lines)

    if sub in ("use", "switch", "用", "切换"):
        if not rest:
            return "用法：`/branch use <名字>`"
        if engine.is_active(key):  # type: ignore[attr-defined]
            return _busy_reply("切换分支")
        try:
            res = engine.use_branch(key, rest[0])  # type: ignore[attr-defined]
        except Exception as exc:
            return f"✗ 切换分支失败：{exc}"
        return (
            f"🌿 已切换到分支 `{res['name']}`（{res['messages']} 条消息 / {res['turns']} 轮）；"
            "原对话已归档到 messages.archive.jsonl。"
        )

    if sub in ("delete", "rm", "del", "删除"):
        if not rest:
            return "用法：`/branch delete <名字>`"
        try:
            engine.delete_branch(key, rest[0])  # type: ignore[attr-defined]
        except Exception as exc:
            return f"✗ 删除分支失败：{exc}"
        return f"🧹 已删除分支 `{rest[0]}`。"

    if sub in ("--here",) or sub in ("save", "保存"):
        name = rest[0] if rest else ""
    elif len(tokens) == 1:
        name = tokens[0]
    else:
        return (
            "用法：`/branch [名字]` 保存快照（自动名 branch-N）· `/branch list` · "
            "`/branch use <名字>` · `/branch delete <名字>`"
        )
    try:
        res = engine.save_branch(key, name)  # type: ignore[attr-defined]
    except Exception as exc:
        return f"✗ 保存分支失败：{exc}"
    return (
        f"🌿 已保存分支 `{res['name']}`（{res['messages']} 条消息 / {res['turns']} 轮）。"
        "用 `/branch use <名字>` 可切回。"
    )


def _fmt_when(ts: float) -> str:
    return time.strftime("%m-%d %H:%M", time.localtime(ts)) if ts else "?"


def _rollback_reply(engine: object, key: str, arg: str) -> str:
    tokens = arg.split()
    all_files = "--all" in tokens
    rest = [t for t in tokens if t != "--all"]
    if not rest:
        try:
            cps = engine.list_checkpoints(key)  # type: ignore[attr-defined]
        except Exception as exc:
            return f"✗ 读取检查点失败：{exc}"
        if not cps:
            return "📦 还没有检查点（每个回合开始会自动创建，保留最近 10 个）。"
        lines = [f"📦 工作区检查点（{len(cps)} 个）："]
        for cp in reversed(cps):
            when = time.strftime("%m-%d %H:%M", time.localtime(float(cp.get("ts") or 0)))
            lines.append(
                f"- `{cp.get('id')}` · turn {cp.get('turn')} · {when} · {cp.get('files', 0)} 文件"
            )
        lines.append(
            "用法：`/rollback <检查点>` 恢复（默认跳过疑似手改文件）；`/rollback <检查点> --all` 强制覆盖并删除多余文件。"
        )
        return "\n".join(lines)
    if engine.is_active(key):  # type: ignore[attr-defined]
        return _busy_reply("回滚工作区")
    try:
        res = engine.rollback_checkpoint(key, rest[0], all_files=all_files)  # type: ignore[attr-defined]
    except Exception as exc:
        return f"✗ 回滚失败：{exc}"
    tail = f"，跳过疑似手改 {res['skipped']} 个" if res.get("skipped") else ""
    deleted = f"，删除多余文件 {res['deleted']} 个" if res.get("deleted") else ""
    return f"⏪ 已恢复检查点 `{res['id']}`：重写 {res['restored']} 个文件{tail}{deleted}。"


def _reasoning_reply(engine: object, key: str, arg: str) -> str:
    raw = arg.strip().lower()
    try:
        current = engine.reasoning_effort(key)  # type: ignore[attr-defined]
    except Exception:
        current = ""
    if raw in ("", "status", "状态"):
        return (
            f"🧠 推理强度：`{current or 'off'}`（透传 provider 字段 reasoning_effort）\n"
            "用法：`/reasoning none|minimal|low|medium|high|xhigh|max|ultra` 或 `/reasoning off`；"
            "需上游模型支持该参数，不支持会被上游拒绝（可随时 off 关闭）。"
        )
    if engine.is_active(key):  # type: ignore[attr-defined]
        return _busy_reply("修改推理强度")
    try:
        level = engine.set_reasoning_effort(key, raw)  # type: ignore[attr-defined]
    except Exception as exc:
        return f"✗ 设置推理强度失败：{exc}"
    return (
        f"🧠 推理强度已设为 `{level or 'off'}`（下一回合生效；透传 reasoning_effort；"
        "上游不支持时会报错，可用 `/reasoning off` 关闭）。"
    )


def _fast_reply(engine: object, key: str, arg: str) -> str:
    raw = arg.strip().lower()
    try:
        on = engine.fast_mode(key)  # type: ignore[attr-defined]
    except Exception:
        on = False
    if raw in ("", "status", "状态"):
        return (
            f"⚡ 加速模式：`{'on' if on else 'off'}`（透传 provider 字段 service_tier=priority）\n"
            "用法：`/fast on`、`/fast off`（需 provider 支持 priority/service_tier，否则上游可能拒绝）。"
        )
    if raw in ("on", "enable", "开", "开启", "true", "1"):
        target = True
    elif raw in ("off", "disable", "关", "关闭", "false", "0"):
        target = False
    else:
        return "用法：`/fast [on|off|status]`"
    if engine.is_active(key):  # type: ignore[attr-defined]
        return _busy_reply("修改加速模式")
    try:
        now = engine.set_fast_mode(key, target)  # type: ignore[attr-defined]
    except Exception as exc:
        return f"✗ 设置加速模式失败：{exc}"
    if now:
        return "⚡ 加速模式已开启（下一回合生效；透传 service_tier=priority，需上游支持）。"
    return "⚡ 加速模式已关闭。"


def _suggestions_reply(engine: object, key: str, arg: str, context: dict | None) -> str:
    parts = arg.split()
    sub = parts[0].lower() if parts else ""
    rest = " ".join(parts[1:]).strip()
    if sub in ("", "list"):
        try:
            items = engine.suggestions_list(key)  # type: ignore[attr-defined]
        except Exception as exc:
            return f"✗ 读取建议失败：{exc}"
        if not items:
            return (
                "💡 当前没有待处理的自动化建议。\n"
                "用 `/suggestions catalog` 加入内置起始建议（每日早报/每周复盘/待办巡检）。"
            )
        lines = [
            "💡 自动化建议（`/suggestions accept N` 创建定时任务，`/suggestions dismiss N` 忽略）："
        ]
        for i, it in enumerate(items, 1):
            desc = f" — {it['description']}" if it.get("description") else ""
            lines.append(f"{i}. `{it.get('id')}` {it.get('title')} [{it.get('schedule')}]{desc}")
        return "\n".join(lines)

    if sub in ("catalog", "推荐", "目录"):
        try:
            added = engine.seed_suggestions(key)  # type: ignore[attr-defined]
        except Exception as exc:
            return f"✗ 加载建议目录失败：{exc}"
        if not added:
            return "💡 内置起始建议已经全部在列表里（或已处理），用 `/suggestions` 查看。"
        names = "、".join(str(x.get("title")) for x in added)
        return f"💡 已加入 {len(added)} 条建议：{names}。用 `/suggestions` 查看。"

    if sub in ("accept", "add", "schedule", "采纳"):
        if not rest:
            return "用法：`/suggestions accept <序号|id>`（需要网关 cron store 才能创建定时任务）"
        try:
            pending = engine.suggestions_list(key)  # type: ignore[attr-defined]
            target = rest
            # resolve against pending list first (index or id); do not mutate until cron add succeeds
            item = None
            if target.lower().startswith("s") and target[1:].isdigit():
                item = next((x for x in pending if str(x.get("id")) == target.lower()), None)
            elif target.isdigit():
                idx = int(target) - 1
                if 0 <= idx < len(pending):
                    item = pending[idx]
            if item is None:
                return f"✗ 没有匹配的待处理建议 {rest!r}。"
            ctx = context or {}
            cron_store = ctx.get("cron_store")
            channel_id = str(ctx.get("channel_id") or "")
            subject = ctx.get("subject")
            if cron_store is None or not channel_id or not subject:
                return (
                    "✗ /suggestions accept 需要在网关聊天中使用（需要 cron store 和可回传的通道）。"
                )
            from ..tools.cron import fmt_time

            job = cron_store.add(
                str(item.get("schedule") or ""),
                str(item.get("prompt") or ""),
                key,
                channel_id=channel_id,
                subject=subject,
                label="suggestion",
            )
            engine.resolve_suggestion(key, str(item.get("id")), "accept")  # type: ignore[attr-defined]
        except Exception as exc:
            return f"✗ 采纳建议失败：{type(exc).__name__}: {exc}"
        return (
            f"✅ 已采纳 `{item.get('title')}` 并创建定时任务 `{job.id}`：{job.schedule}"
            f" · 下次 {fmt_time(job.next_run)}"
        )

    if sub in ("dismiss", "no", "reject", "忽略", "拒绝"):
        if not rest:
            return "用法：`/suggestions dismiss <序号|id>`"
        try:
            item = engine.resolve_suggestion(key, rest, "dismiss")  # type: ignore[attr-defined]
        except Exception as exc:
            return f"✗ 忽略建议失败：{exc}"
        if item is None:
            return f"✗ 没有匹配的待处理建议 {rest!r}。"
        return f"🧹 已忽略建议 `{item.get('title')}`，不会再提示。"

    if sub in ("clear", "清理"):
        try:
            n = engine.clear_resolved_suggestions(key)  # type: ignore[attr-defined]
        except Exception as exc:
            return f"✗ 清理建议失败：{exc}"
        return f"🧹 已清理 {n} 条已处理的建议记录。"

    return "用法：`/suggestions` · `accept <N|id>` · `dismiss <N|id>` · `catalog` · `clear`"


def _skills_root(engine: object) -> object:
    root_fn = getattr(engine, "_user_skills_root", None)
    if callable(root_fn):
        return root_fn()
    from ..infra import config

    return config.user_skills_dir()


def _curator_reply(engine: object, key: str, arg: str) -> str:  # noqa: PLR0911, PLR0912, PLR0915
    from ..core import skills as SK
    from ..infra import config

    tokens = arg.split()
    sub = tokens[0].lower() if tokens else "status"
    if sub in ("status", "状态", ""):
        try:
            info = engine.curator_status(key)  # type: ignore[attr-defined]
            root = _skills_root(engine)
            usage = SK.load_usage(root)
            rows = SK.library_entries(root)
        except Exception as exc:
            return f"✗ 读取技能状态失败：{exc}"
        tail = f"；最近复盘 {info['last_review']}" if info.get("last_review") else ""
        state_doc = SK.read_curator_state(root)
        auto_enabled = config.curator_enabled()
        auto_state = (
            "off" if not auto_enabled else ("paused" if state_doc.get("paused") else "running")
        )
        states: dict[str, int] = {}
        names = {str(r.get("name")) for r in rows} | set(usage)
        for name in names:
            state = str((usage.get(name) or {}).get("state") or "untracked")
            states[state] = states.get(state, 0) + 1
        tracked = len(rows)
        untracked = sum(1 for r in rows if r.get("state") == "untracked")
        pinned = sum(1 for r in rows if r.get("pinned"))
        disabled = sum(1 for r in rows if r.get("disabled"))
        revoked = sum(1 for r in rows if r.get("revoked"))
        locked = len(SK.locked_skill_names(root))
        from ..core import self_review as SR

        pending_count = len(SR.list_pending(root))
        backups = SK.list_library_backups(root.parent / SK.BACKUP_DIR)
        lifecycle = (
            f"生命周期：active {states.get('active', 0)} / stale {states.get('stale', 0)} / "
            f"archived {states.get('archived', 0)} / untracked {untracked}；"
            f"pinned {pinned} / locked {locked} / disabled {disabled} / revoked {revoked}"
            f"（库内 {tracked}）"
        )
        last_run = (
            f"；最近 curate {state_doc['last_run_at']}" if state_doc.get("last_run_at") else ""
        )
        gates = (
            f"写入审批 {'on' if config.write_approval_skills() else 'off'} / "
            f"创建守卫 {'on' if config.guard_agent_created_skills() else 'off'} / "
            f"LLM 合并 {'on' if config.curator_consolidate() else 'off'} / "
            f"清理内置 {'on' if config.curator_prune_builtins() else 'off'}"
        )
        audit = SK.skill_audit_stats(root.parent)
        return (
            f"🧹 技能维护：共 {info['count']} 个技能"
            f"（工作区 {info['workspace_count']} / 用户库 {info['user_count']}）{tail}\n"
            f"{lifecycle}；待审批 {pending_count} / 备份 {len(backups)}；"
            f"自动策展 {auto_state}；{gates}；安全审计 {audit['rows']}（拦截 {audit['blocked']}；损坏 {audit.get('invalid', 0)}）{last_run}\n"
            "用法：`/curator list|check|duplicates`；`/curator pin|unpin|lock|unlock <name>`；"
            "`/curator curate [apply] [--stale-days N] [--archive-days N]`；"
            "`/curator pause|resume`；`/curator restore <name>`；`/curator list-archived`；"
            "`/curator inspect <name>`；`/curator pending|approve <id>|reject <id>`；`/curator ledger [N]`；"
            "`/curator audit-log [N] [ACTION] [--action X] [--skill NAME]`；"
            "`/curator usage|unmanaged|adopt [apply]|prune [days] [apply]|purge <days> [apply]`；"
            "`/curator backup`；`/curator rollback [apply] [--entry <id>]`；"
            "`/curator run` 触发一次自改进复盘（会调用一次模型）。"
        )
    if sub in ("list", "ls", "列表"):
        try:
            info = engine.curator_status(key)  # type: ignore[attr-defined]
        except Exception as exc:
            return f"✗ 列出技能失败：{exc}"
        items = info.get("skills") or []
        if not items:
            return "🧹 当前没有技能。"
        lines = [f"🧹 技能（{len(items)}）："]
        for it in items:
            desc = f" — {it['description']}" if it.get("description") else ""
            lines.append(f"- `{it['name']}` ({it['source']}){desc}")
        return "\n".join(lines)
    if sub in ("run", "运行"):
        return "（/curator run 由网关执行：触发一次自改进复盘，会调用一次模型）"
    if sub in ("pin", "unpin"):
        if len(tokens) < 2:
            return f"用法：`/curator {sub} <name>`"
        try:
            result = SK.set_skill_pin(_skills_root(engine), tokens[1], sub == "pin")
        except (ValueError, OSError) as exc:
            return f"✗ {exc}"
        return f"🧹 `{result['name']}`: {'pinned' if result['pinned'] else 'unpinned'}"
    if sub in ("lock", "unlock", "锁定", "解锁"):
        if len(tokens) < 2:
            return f"用法：`/curator {sub} <name>`"
        try:
            result = SK.set_skill_locked(_skills_root(engine), tokens[1], sub in ("lock", "锁定"))
        except (ValueError, OSError) as exc:
            return f"✗ {exc}"
        return f"🧹 `{result['name']}`: {'locked' if result['locked'] else 'unlocked'}"
    if sub in ("backup", "备份"):
        try:
            result = SK.create_library_backup(_skills_root(engine))
        except (ValueError, OSError) as exc:
            return f"✗ 备份失败：{exc}"
        return (
            f"🧹 技能库已备份：`{result['path']}` "
            f"（{result['skills']} 个技能 / {result['files']} 个文件 / {result['bytes']} bytes）"
        )
    if sub in ("rollback", "回滚"):
        root = _skills_root(engine)
        apply = any(t in ("apply", "--apply", "应用") for t in tokens[1:])
        entry = ""
        if "--entry" in tokens:
            idx = tokens.index("--entry")
            if idx + 1 < len(tokens):
                entry = tokens[idx + 1]
        try:
            if entry:
                result = SK.rollback_curator_entry(root, entry, apply=apply)
                if not apply:
                    names = [a["name"] for a in result["actions"]]
                    return (
                        f"🧹 ledger `{result['entry_id']}` 可恢复 {len(names)} 个："
                        f"{', '.join(names) or '-'}（dry-run，加 `apply` 执行）"
                    )
                return (
                    f"🧹 ledger `{result['entry_id']}` 回滚完成：恢复 "
                    f"{', '.join(result['restored']) or '-'}；跳过 {len(result['skipped'])}"
                )
            rows = SK.list_library_backups(root.parent / SK.BACKUP_DIR)
            if not rows:
                return "✗ 没有可用备份，无法 rollback"
            archive = str(Path(str(rows[0]["path"])))
            result = SK.restore_library_backup(root, archive, apply=apply)
        except (ValueError, OSError) as exc:
            return f"✗ rollback 失败：{exc}"
        if not apply:
            return (
                f"🧹 最近备份 {Path(archive).name} 含 {len(result['skills'])} 个技能"
                "（dry-run，加 `apply` 执行 rollback）"
            )
        return f"🧹 rollback 完成：恢复 {len(result['restored'])} 个技能 ← {Path(archive).name}"
    if sub in ("ledger", "台账"):
        limit = 10
        if len(tokens) > 1:
            try:
                limit = max(1, min(int(tokens[1]), 50))
            except ValueError:
                limit = 10
        rows = SK.read_curator_ledger(_skills_root(engine), limit=limit)
        if not rows:
            return "🧹 暂无 curator 台账记录。"
        lines = [f"🧹 curator 台账（最近 {len(rows)} 条）："]
        for doc in reversed(rows):
            actions = doc.get("actions") if isinstance(doc.get("actions"), list) else []
            names = ", ".join(
                f"{a.get('action', '?')} {a.get('name', '?')}"
                for a in actions
                if isinstance(a, dict)
            )
            lines.append(f"- `{doc.get('id', '')}` {doc.get('date', '')}: {names or '-'}")
        return "\n".join(lines)
    if sub in ("audit-log", "auditlog", "安全审计"):
        limit = 10
        action: str | None = None
        skill_name: str | None = None
        verdict: str | None = None
        since: str | None = None
        until: str | None = None
        idx = 1
        while idx < len(tokens):
            arg = tokens[idx]
            if arg == "--limit":
                if idx + 1 >= len(tokens):
                    return "✗ --limit 缺少参数值"
                value = tokens[idx + 1]
                if not value.isdigit():
                    return "✗ --limit 需要正整数"
                limit = max(1, min(int(value), 50))
                idx += 2
                continue
            if arg in ("--action", "--skill", "--verdict", "--since", "--until"):
                if idx + 1 >= len(tokens):
                    return f"✗ {arg} 缺少参数值"
                value = tokens[idx + 1]
                if arg == "--action":
                    action = value
                elif arg == "--skill":
                    skill_name = value
                elif arg == "--verdict":
                    verdict = value
                elif arg == "--since":
                    since = value
                else:
                    until = value
                idx += 2
                continue
            if arg.startswith("--"):
                return f"✗ 未知参数 {arg}；支持 --action / --skill / --verdict / --since / --until"
            if arg.isdigit():
                limit = max(1, min(int(arg), 50))
            elif action is None:
                action = arg
            else:
                skill_name = arg
            idx += 1
        audit_home = _skills_root(engine).parent
        try:
            rows = SK.read_skill_audit(
                audit_home,
                limit=limit,
                action=action,
                skill_name=skill_name,
                verdict=verdict,
                since=since,
                until=until,
            )
        except ValueError as exc:
            return f"✗ {exc}"
        if not rows:
            return "🧹 暂无技能安全审计记录。"
        total = SK.skill_audit_stats(
            audit_home,
            action=action,
            skill_name=skill_name,
            verdict=verdict,
            since=since,
            until=until,
        )["rows"]
        lines = [f"🧹 技能安全审计（最近 {len(rows)} 条）："]
        for row in rows:
            source = str(row.get("source") or "")
            suffix = f" source={source}" if source else ""
            lines.append(
                f"- {row.get('ts', '-')} {row.get('action', '-')} {row.get('skill', '-')} "
                f"[{row.get('trust_level', '-')}/{row.get('verdict', '-')}] "
                f"{row.get('detail', '')}{suffix}"
            )
        if total > len(rows):
            lines.append(
                f"（共 {total} 条匹配，此处仅显示最近 {len(rows)} 条；"
                f"完整列表用 `agent3 skills audit-log --limit {total}`）"
            )
        return "\n".join(lines)
    if sub in ("inspect", "查看", "详情"):
        if len(tokens) < 2:
            return "🧹 用法：`/curator inspect <name>`"
        name = tokens[1]
        try:
            info = SK.skill_info(_skills_root(engine), name)
        except ValueError as exc:
            roots = list(config.external_skills_dirs())
            create_dir = config.skill_create_dir()
            if create_dir is not None:
                roots.insert(0, create_dir)
            roots.append(config.bundled_skills_dir())
            found = SK.find_readonly_skill(roots, name)
            if found is None:
                return f"✗ {exc}；可用 `agent3 skills inspect {name}` 查看只读/tap 预览"
            source_root, skill = found
            bundled = config.bundled_skills_dir().resolve()
            try:
                is_builtin = Path(source_root).resolve() == bundled
            except OSError:
                is_builtin = False
            info = SK.readonly_skill_info(
                source_root, skill, trust_level="builtin" if is_builtin else "read-only"
            )
        flags = [
            label
            for key, label in (
                ("disabled", "disabled"),
                ("revoked", "revoked"),
                ("locked", "locked"),
                ("pinned", "pinned"),
            )
            if info.get(key)
        ]
        lines = [
            f"🧹 `{info['name']}`",
            f"说明: {info['description']}",
            f"状态: {info['status']} / {info['trust_level']}",
            f"标记: {', '.join(flags) or '-'}",
            f"来源: {info['origin'] or '-'}",
            f"文件: {len(info['files'])} ({info['bytes']} bytes)",
        ]
        preview_lines = str(info.get("preview") or "").splitlines()
        if preview_lines:
            lines.append("SKILL.md (前 8 行):")
            lines.extend(preview_lines[:8])
            if len(preview_lines) > 8:
                lines.append(f"…（完整预览用 `agent3 skills inspect {name}`）")
        return "\n".join(lines)
    if sub in ("pending", "待审批"):
        from ..core import self_review as SR

        rows = SR.list_pending(_skills_root(engine))
        if not rows:
            return "🧹 没有待审批的技能改动。"
        lines = [f"🧹 待审批技能改动（{len(rows)}）："]
        for row in rows[:20]:
            names = ", ".join(
                f"{a.get('op', '?')} {a.get('name', '?')}" for a in row.get("actions", [])
            )
            lines.append(f"- `{row['id']}` ({row.get('source', '')}): {names}")
        return "\n".join(lines)
    if sub in ("approve", "reject", "批准", "拒绝"):
        if len(tokens) < 2:
            return f"用法：`/curator {sub} <pending-id>`"
        from ..core import self_review as SR

        try:
            if sub in ("approve", "批准"):
                result = SR.approve_pending(_skills_root(engine), tokens[1])
                names = ", ".join(f"{c['op']} {c['name']}" for c in result["changes"]) or "-"
                return f"🧹 已批准 `{result['id']}`：{names}"
            SR.reject_pending(_skills_root(engine), tokens[1])
            return f"🧹 已拒绝 `{tokens[1]}`"
        except (ValueError, OSError) as exc:
            return f"✗ {exc}"
    if sub in ("curate",):
        apply = any(t in ("apply", "--apply", "应用") for t in tokens[1:])
        stale_days = config.curator_stale_after_days()
        archive_days = config.curator_archive_after_days()
        try:
            if "--stale-days" in tokens:
                stale_days = float(tokens[tokens.index("--stale-days") + 1])
            if "--archive-days" in tokens:
                archive_days = float(tokens[tokens.index("--archive-days") + 1])
            report = SK.curate_library(
                _skills_root(engine),
                stale_days=stale_days,
                archive_days=archive_days,
                apply=apply,
            )
        except (ValueError, OSError) as exc:
            return f"✗ 策展失败：{exc}"
        active = [a for a in report["actions"] if a["action"] not in ("keep", "pinned_keep")]
        mode = "已应用" if apply else "dry-run（未改动；加 `apply` 才归档）"
        lines = [
            f"🧹 策展 {len(report['actions'])} 个已跟踪技能，"
            f"stale={stale_days}d archive={archive_days}d · {mode}"
        ]
        for item in active[:20]:
            lines.append(
                f"- {item['action']} `{item['name']}` (state={item['state']}, age={item['age_days']}d)"
            )
        if not active:
            lines.append("没有需要变更的技能。")
        return "\n".join(lines)
    if sub in ("archive", "归档"):
        if len(tokens) < 2:
            return "用法：`/curator archive <name>`"
        try:
            result = SK.archive_curator_skill(_skills_root(engine), tokens[1])
        except (ValueError, OSError) as exc:
            return f"✗ 归档失败：{exc}"
        return f"🧹 已归档 `{result.get('name', tokens[1])}` → `{result.get('archived')}`"
    if sub in ("adopt", "纳管"):
        args = tokens[1:]
        apply = any(a in ("apply", "--apply") for a in args)
        names = [a for a in args if a not in ("apply", "--apply")]
        try:
            result = SK.curator_adopt_skills(
                _skills_root(engine), names, all_unmanaged=not names, apply=apply
            )
        except (ValueError, OSError) as exc:
            return f"✗ 纳管失败：{exc}"
        if result["apply"]:
            adopted = result.get("adopted") or []
            return f"🧹 已纳管 {result['count']} 个技能：{', '.join(adopted) or '-'}"
        if not result["count"]:
            return "🧹 没有需要纳管的技能。"
        would = result.get("would_adopt") or []
        lines = [f"🧹 将纳管 {result['count']} 个技能（dry-run，加 `apply` 才写入）："]
        lines.extend(f"- `{n}`" for n in would[:50])
        return "\n".join(lines)
    if sub in ("prune", "清理空闲", "批量归档"):
        args = tokens[1:]
        apply = any(a in ("apply", "--apply") for a in args)
        days = config.curator_archive_after_days()
        for a in args:
            if a in ("apply", "--apply"):
                continue
            try:
                days = float(a)
                break
            except ValueError:
                continue
        try:
            report = SK.curator_prune(_skills_root(engine), days=days, apply=apply)
        except (ValueError, OSError) as exc:
            return f"✗ 批量归档失败：{exc}"
        if not report["actions"]:
            return f"🧹 没有空闲 >= {report['days']}d 的可归档技能。"
        lines = [
            f"🧹 批量归档 {len(report['actions'])} 个技能（days={report['days']}，{'已应用' if apply else 'dry-run'}）："
        ]
        for row in report["actions"][:20]:
            lines.append(f"- {row['action']} `{row['name']}` age={row['age_days']}d")
        if not apply:
            lines.append("未改动；加 `apply` 才归档。")
        return "\n".join(lines)
    if sub in ("purge", "删除归档"):
        args = tokens[1:]
        apply = any(a in ("apply", "--apply") for a in args)
        days = config.curator_archive_ttl_days()
        for a in args:
            if a in ("apply", "--apply"):
                continue
            try:
                days = float(a)
                break
            except ValueError:
                continue
        try:
            report = SK.curator_purge_archives(_skills_root(engine), days=days, apply=apply)
        except (ValueError, OSError) as exc:
            return f"✗ 删除归档失败：{exc}"
        if report["apply"]:
            return f"🧹 已删除 {len(report['purged'])} 个归档目录（> {report['days']}d）。"
        items = report.get("would_purge") or []
        if not items:
            return f"🧹 没有超过 {report['days']}d 的归档。"
        lines = [f"🧹 将删除 {len(items)} 个归档（> {report['days']}d，dry-run）："]
        lines.extend(f"- `{row['name']}` age={row['age_days']}d" for row in items[:50])
        lines.append("未删除；加 `apply` 才删除。")
        return "\n".join(lines)
    if sub in ("usage", "用量", "使用"):
        rows = SK.curator_usage_rows(_skills_root(engine))
        if not rows:
            return "🧹 技能库为空。"
        rows.sort(key=lambda r: (-int(r.get("used_count") or 0), str(r.get("name") or "")))
        lines = [f"🧹 技能用量（{len(rows)}，按使用次数排序）："]
        for r in rows[:20]:
            flags = []
            if r.get("pinned"):
                flags.append("pinned")
            if r.get("locked"):
                flags.append("locked")
            suffix = f" [{'/'.join(flags)}]" if flags else ""
            last = r.get("last_used_at") or "-"
            lines.append(
                f"- `{r['name']}` state={r.get('state')} used={r.get('used_count', 0)} "
                f"last={last}{suffix}"
            )
        return "\n".join(lines)
    if sub in ("unmanaged", "未纳管"):
        rows = [
            r for r in SK.library_entries(_skills_root(engine)) if r.get("status") == "unmanaged"
        ]
        if not rows:
            return "🧹 没有未纳管技能。"
        lines = [f"🧹 未纳管技能（{len(rows)}）："]
        lines.extend(f"- `{r.get('name')}`" for r in rows[:50])
        if len(rows) > 50:
            lines.append(
                f"… 其余 {len(rows) - 50} 个用 CLI `agent3 skills curator list-unmanaged` 查看"
            )
        return "\n".join(lines)
    if sub in ("pause", "暂停", "resume", "继续"):
        paused = sub in ("pause", "暂停")
        try:
            SK.set_curator_paused(_skills_root(engine), paused)
        except OSError as exc:
            return f"✗ {exc}"
        return (
            f"🧹 自动策展已{'暂停' if paused else '恢复'}（手动 `/curator curate apply` 不受影响）"
        )
    if sub in ("restore", "恢复"):
        if len(tokens) < 2:
            return "用法：`/curator restore <name>`"
        try:
            result = SK.restore_skill(_skills_root(engine), tokens[1])
        except (ValueError, FileExistsError, OSError) as exc:
            return f"✗ {exc}"
        return f"🧹 已恢复 `{result['name']}` ← {result['archive']}"
    if sub in ("list-archived", "archives", "归档列表"):
        archives = SK.list_archives(_skills_root(engine))
        if not archives:
            return "🧹 没有归档技能。"
        lines = [f"🧹 归档技能（{len(archives)}）："]
        lines.extend(f"- {p.name}" for p in archives[:50])
        return "\n".join(lines)
    if sub in ("check", "检查"):
        report = SK.library_check(_skills_root(engine))
        summary = report["summary"]
        lines = [
            f"🧹 技能检查：{summary['skills']} 个，"
            f"{summary['errors']} error / {summary['warnings']} warning "
            f"(modified={summary['modified']} unmanaged={summary['unmanaged']} "
            f"invalid={summary['invalid']} revoked={summary['revoked']})"
        ]
        for issue in report["issues"][:15]:
            lines.append(f"- {issue['severity']} `{issue['name']}` [{issue['code']}]")
        return "\n".join(lines)
    if sub in ("duplicates", "重复"):
        report = SK.find_duplicates(_skills_root(engine))
        summary = report["summary"]
        lines = [
            f"🧹 重复排查：{summary['near_duplicate_clusters']} 个近似重复簇，"
            f"{summary['topic_clusters']} 个同主题簇"
        ]
        for cluster in report["near_duplicates"][:10]:
            lines.append("- 近似: " + ", ".join(f"`{n}`" for n in cluster["skills"]))
        for cluster in report["topic_clusters"][:5]:
            lines.append(f"- 同主题[{cluster['token']}]: " + ", ".join(cluster["skills"]))
        return "\n".join(lines)
    return (
        "用法：`/curator [status|list|check|duplicates|run]`；"
        "`pin|unpin <name>`；`curate [apply]`；`restore <name>`；`list-archived`"
    )


def _personality_reply(engine: object, key: str, arg: str) -> str:
    raw = arg.strip()
    if not raw or raw.lower() in ("status", "状态"):
        active = engine.personality_text(key)  # type: ignore[attr-defined]
        presets = engine.list_personalities(key)  # type: ignore[attr-defined]
        lines = [
            "🎭 人格覆盖："
            + (f"`{' '.join(active.split())[:80]}`" if active else "未设置（默认身份）")
        ]
        if presets:
            lines.append("可用预设：" + "、".join(f"`{p['name']}`" for p in presets))
        else:
            lines.append(
                "可用预设：无（把 .md 放进工作区 personalities/ 或 ~/.agent3/personalities/ 即可）"
            )
        lines.append("用法：`/personality <预设名|文本>` 设置，`/personality none` 清除。")
        return "\n".join(lines)
    if engine.is_active(key):  # type: ignore[attr-defined]
        return _busy_reply("修改人格")
    try:
        res = engine.set_personality(key, raw)  # type: ignore[attr-defined]
    except Exception as exc:
        return f"✗ 设置人格失败：{exc}"
    if res.get("name") == "none":
        return "🎭 已清除人格覆盖，恢复默认身份。"
    preview = " ".join(str(res.get("text") or "").split())[:120]
    return f"🎭 已设置人格覆盖（{res.get('name')}）：{preview}…"


def _discard_reply(engine: object, key: str) -> str:
    try:
        res = engine.discard_last_interrupted(key)  # type: ignore[attr-defined]
    except Exception as exc:
        return f"✗ 丢弃失败：{exc}"
    if not res.get("discarded"):
        return "🗑 没有需要丢弃的中断回合。"
    return f"🗑 已丢弃中断回合 #{res.get('turn', 0)} 的通知行（剩余 {res.get('remaining', 0)} 行 transcript）。"


def _resume_reply(engine: object, key: str, arg: str) -> str:
    tokens = arg.split()
    sub = tokens[0].lower() if tokens else "list"
    rest = tokens[1:]

    if sub in ("list", "ls", "列表", "all", "full"):
        try:
            branches = engine.list_branches(key)  # type: ignore[attr-defined]
            archives = engine.list_archives(key)  # type: ignore[attr-defined]
        except Exception as exc:
            return f"✗ 读取可召回会话失败：{exc}"
        lines: list[str] = []
        if branches:
            lines.append(f"🌿 分支快照（{len(branches)}）：")
            lines.extend(
                f"- `{b['name']}` · {b.get('messages', 0)} 条 / {b.get('turns', 0)} 轮 · {_fmt_when(b.get('ts', 0))}"
                for b in branches
            )
        if archives:
            lines.append(f"🗄 归档对话（{len(archives)}）：")
            for a in sorted(archives, key=lambda x: x["index"], reverse=True):
                prev = f" · {a['preview']}" if a.get("preview") else ""
                lines.append(
                    f"- `#{a['index']}` · {a.get('messages', 0)} 条 / {a.get('turns', 0)} 轮 · {_fmt_when(a.get('ts', 0))}{prev}"
                )
        if not lines:
            return "📚 还没有可召回的会话。`/new` 会把当前对话归档到 `messages.archive.jsonl`，之后用 `/resume #序号` 召回；`/branch <名字>` 可保存命名快照。"
        return (
            "📚 可召回的会话：\n"
            + "\n".join(lines)
            + "\n用 `/resume <分支名|#序号>` 切换；`/resume search <关键词>` 搜索。"
        )

    if sub in ("search", "搜", "搜索"):
        query = " ".join(rest).strip()
        if not query:
            return "用法：`/resume search <关键词>`"
        try:
            hits = engine.search_conversations(key, query)  # type: ignore[attr-defined]
        except Exception as exc:
            return f"✗ 搜索会话失败：{exc}"
        if not hits:
            return f"🔍 没有找到包含 {query!r} 的可召回会话。"
        lines = [f"🔍 找到 {len(hits)} 个会话："]
        for h in hits:
            label = h["name"] if h["kind"] == "branch" else f"#{h['name'].lstrip('#')}"
            prev = f" · {h.get('preview')}" if h.get("preview") else ""
            lines.append(f"- `{label}` · {h['kind']} · {h.get('messages', 0)} 条{prev}")
        return "\n".join(lines)

    if sub in ("help", "帮助"):
        return "用法：`/resume` 列表 · `/resume search <关键词>` · `/resume <分支名>` · `/resume #归档序号`（回合运行中拒绝切换）"
    target = " ".join(tokens).strip()
    if engine.is_active(key):  # type: ignore[attr-defined]
        return _busy_reply("召回会话")
    try:
        res = engine.resume_conversation(key, target)  # type: ignore[attr-defined]
    except Exception as exc:
        return f"✗ 召回会话失败：{exc}"
    kind = "分支" if res.get("kind") == "branch" else "归档"
    return (
        f"📚 已召回{kind} `{res['name']}`（{res.get('messages', 0)} 条 / {res.get('turns', 0)} 轮）；"
        "原对话已归档，可用 /resume 再切回。"
    )


def _voice_reply(engine: object, key: str, arg: str) -> str:
    word = " ".join(arg.split()).lower()
    try:
        mode = engine.voice_mode(key)  # type: ignore[attr-defined]
    except Exception:
        mode = "off"
    labels = {
        "off": "关闭（只发文字）",
        "voice_only": "仅语音（把回复转成语音发送）",
        "all": "文字 + 语音",
    }
    if word in ("", "status", "状态"):
        return f"🔊 语音模式：`{mode}`（{labels.get(mode, mode)}）\n用法：`/voice on` 仅语音 · `/voice tts` 文字+语音 · `/voice off` 关闭"
    if word in ("on", "enable", "开", "开启", "voice_only"):
        target = "on"
    elif word in ("tts", "all", "both", "语音+文字"):
        target = "tts"
    elif word in ("off", "disable", "关", "关闭"):
        target = "off"
    else:
        return (
            "用法：`/voice [on|off|tts|status]`（on=仅语音，tts=文字+语音，off=关闭，status=查看）"
        )
    try:
        mode = engine.set_voice_mode(key, target)  # type: ignore[attr-defined]
    except Exception as exc:
        return f"✗ 设置语音模式失败：{exc}"
    return f"🔊 语音模式已设为 `{mode}`（{labels.get(mode, mode)}）。"


def _reload_reply(engine: object, key: str, arg: str) -> str:
    what = " ".join(arg.split()).lower()
    if what in ("", "help", "帮助"):
        return "用法：`/reload skills`（重新读取技能列表并重建当前会话 agent；当前仅支持 skills）"
    if what in ("skills", "skill", "技能"):
        try:
            info = engine.reload_skills(key)  # type: ignore[attr-defined]
        except Exception as exc:
            return f"✗ 重载技能失败：{exc}"
        names = info.get("skills") or []
        errors = info.get("errors") or []
        if errors:
            return "✗ 重载技能遇到问题：" + "；".join(errors[:3])
        shown = ", ".join(names[:20]) if names else "（空）"
        more = f" … 共 {len(names)} 个" if len(names) > 20 else ""
        rebuilt = "，已重建当前会话 agent" if info.get("rebuilt") else ""
        return f"🔄 技能已重载（{len(names)} 个）：{shown}{more}{rebuilt}"
    return "用法：`/reload skills`（当前仅支持 skills）"


def _footer_reply(engine: object, key: str, arg: str) -> str:
    state = engine.footer_enabled(key)  # type: ignore[attr-defined]
    word = (arg.strip().split() or [""])[0].lower()
    if word in ("", "toggle"):
        state = not state
        engine.set_footer(key, state)  # type: ignore[attr-defined]
        return (
            "🧭 页脚已开启：回复末尾显示 模型 · 耗时 · 输入/输出 tokens · 费用"
            if state
            else "🧭 页脚已关闭"
        )
    if word in ("on", "开", "开启", "true", "1"):
        engine.set_footer(key, True)  # type: ignore[attr-defined]
        return "🧭 页脚已开启：回复末尾显示 模型 · 耗时 · 输入/输出 tokens · 费用"
    if word in ("off", "关", "关闭", "false", "0"):
        engine.set_footer(key, False)  # type: ignore[attr-defined]
        return "🧭 页脚已关闭"
    if word in ("status", "状态"):
        return "🧭 页脚当前：开启" if state else "🧭 页脚当前：关闭（/footer on 开启）"
    return "用法：`/footer [on|off|status]`（不带参数切换开关）"


def _busy_mode_reply(engine: object, key: str, arg: str) -> str:
    if not arg.strip():
        mode = engine.busy_mode(key)  # type: ignore[attr-defined]
        label = "中途纠正" if mode == "steer" else "排队"
        return (
            f"⚙️ 忙碌模式：`{mode}`（{label}）\n"
            "忙时普通消息默认会作为中途纠正注入当前回合；`/busy queue` 改为排队、当前回合结束后执行。\n"
            "切换：`/busy steer` 或 `/busy queue`（显式 `/steer`、`/queue` 命令始终可用）"
        )
    try:
        mode = engine.set_busy_mode(key, arg.strip())  # type: ignore[attr-defined]
    except Exception as exc:
        return f"✗ 设置忙碌模式失败：{exc}"
    label = "中途纠正" if mode == "steer" else "排队"
    return f"⚙️ 忙碌模式已设为 `{mode}`（{label}）。"


def _queue_reply(engine: object, key: str, arg: str) -> str:
    low = arg.strip().lower()
    if low in ("clear", "reset", "清空"):
        n = engine.queue_clear(key)  # type: ignore[attr-defined]
        return f"🧹 已清空排队：{n} 条。"
    if not arg.strip():
        items = engine.queue_list(key)  # type: ignore[attr-defined]
        if not items:
            return "📋 当前队列为空。忙时可用 `/queue <内容>` 排队，当前回合结束后自动执行。"
        lines = ["📋 当前排队："] + [f"{i}. {t[:120]}" for i, t in enumerate(items, 1)]
        return "\n".join(lines)
    if not engine.is_active(key):  # type: ignore[attr-defined]
        if engine.queue_list(key):  # type: ignore[attr-defined]
            return (
                "当前没有运行中的回合，但队列里已有内容；先用 `/queue` 查看或 `/queue clear` 清空。"
            )
        return "当前没有运行中的回合，直接发送内容即可（不需要 `/queue`）。"
    try:
        n = engine.queue_add(key, arg)  # type: ignore[attr-defined]
    except Exception as exc:
        return f"✗ 排队失败：{exc}"
    return f"📋 已排队（第 {n} 位）：{arg[:160]}；当前回合结束后自动执行。"


def _steer_reply(engine: object, key: str, arg: str) -> str:
    if not engine.is_active(key):  # type: ignore[attr-defined]
        return "当前没有运行中的回合，直接发送内容即可（不需要 `/steer`）。"
    if not arg.strip():
        return "用法：`/steer <修正内容>`（在下一个模型/工具调用边界注入当前回合）。"
    try:
        ok = engine.steer(key, arg.strip())  # type: ignore[attr-defined]
    except Exception as exc:
        return f"✗ 注入失败：{exc}"
    return (
        "🎯 已加入中途修正，将在下一个模型/工具调用边界生效。" if ok else "当前没有可注入的回合。"
    )


def _undo_reply(engine: object, key: str, arg: str) -> str:
    if engine.is_active(key):  # type: ignore[attr-defined]
        return _busy_reply("撤销")
    raw = arg.strip()
    if raw and not raw.isdigit():
        return "用法：`/undo [N]`（N 为正整数，默认 1）。"
    n = int(raw) if raw else 1
    if n < 1 or n > 50:
        return "✗ N 范围为 1–50。"
    try:
        res = engine.undo_last(key, n)  # type: ignore[attr-defined]
    except Exception as exc:
        return f"✗ 撤销失败：{type(exc).__name__}: {exc}"
    if not res.get("undone"):
        return "没有可撤销的对话。"
    last = str(res.get("last_user") or "")
    if len(last) > 100:
        last = last[:100] + "…"
    return (
        f"↩️ 已撤销最近 {res['undone']} 轮（移除 {res['removed']} 条消息；剩余 {res['messages']} 条）。"
        f"\n被撤销的用户消息：{last}\n可用 `/retry` 重发这条。"
    )


Handler = Callable[["ChatOp", object, str, "dict[str, object] | None"], str]


def _arg_handler(fn: Callable[[object, str, str], str]) -> Handler:
    """Adapt ``fn(engine, key, arg)`` to the uniform handler signature."""

    def handler(op: ChatOp, engine: object, key: str, context: dict[str, object] | None) -> str:
        return fn(engine, key, op.arg)

    return handler


def _engine_handler(fn: Callable[[object, str], str]) -> Handler:
    """Adapt ``fn(engine, key)`` to the uniform handler signature."""

    def handler(op: ChatOp, engine: object, key: str, context: dict[str, object] | None) -> str:
        return fn(engine, key)

    return handler


def _ctx_handler(fn: Callable[[object, str, dict | None], str]) -> Handler:
    """Adapt ``fn(engine, key, context)`` to the uniform handler signature."""

    def handler(op: ChatOp, engine: object, key: str, context: dict[str, object] | None) -> str:
        return fn(engine, key, context)

    return handler


def _arg_ctx_handler(fn: Callable[[object, str, str, dict | None], str]) -> Handler:
    """Adapt ``fn(engine, key, arg, context)`` to the uniform handler signature."""

    def handler(op: ChatOp, engine: object, key: str, context: dict[str, object] | None) -> str:
        return fn(engine, key, op.arg, context)

    return handler


def _help_op(op: ChatOp, engine: object, key: str, context: dict | None) -> str:
    return _help_reply(op.arg)


def _version_reply(engine: object, key: str) -> str:
    from .. import __version__

    return f"agent³ v{__version__}"


def _usage_for(engine: object, key: str) -> str:
    return _usage_reply(engine.session_usage(key))  # type: ignore[attr-defined]


def _moa_reply(engine: object, key: str, arg: str) -> str:
    if not arg.strip():
        return "用法：`/moa <提示词>` 把提示词交给多个模型分别作答并汇总（需要至少两个模型：AGENT3_MOA_MODELS=a,b 或配置回退模型；会多次调用模型计费）。"
    return "（/moa 由网关异步执行：多模型提议 + 汇总，会多次调用模型）"


def _blueprint_reply(engine: object, key: str, arg: str) -> str:
    if not arg.strip():
        return "用法：`/blueprint <自动化任务描述>` 生成多步自动化蓝图 markdown 并保存到 `.agent3/blueprints/`（只生成不执行；调用一次模型）。"
    return "（/blueprint 由网关异步执行：生成自动化蓝图，会调用一次模型）"


def _review_reply(engine: object, key: str, arg: str) -> str:
    if not arg.strip():
        return "（/review 由网关异步执行：对最近的对话做一次独立审查，会调用一次模型）"
    return "（/review 由网关异步执行：按指定说明对最近的对话做一次独立审查，会调用一次模型）"


def _bg_reply(engine: object, key: str, arg: str) -> str:
    if not arg.strip():
        return "用法：`/bg <prompt>` 在独立后台会话运行一段任务，完成后把结果发回这里（不占用当前对话历史；最多同时 3 个后台会话）。"
    return "（/bg 由网关在后台执行）"


def _learn_reply(engine: object, key: str, arg: str) -> str:
    if not arg.strip():
        return (
            "用法：`/learn <描述>` 把一段可复用做法/经验写成技能（会调用一次模型；写前校验格式）。"
        )
    return "（/learn 由网关异步执行）"


def _plan_reply(engine: object, key: str, arg: str) -> str:
    if not arg.strip():
        return "用法：`/plan <任务描述>` 生成 markdown 实施计划并保存到 `.agent3/plans/`（只写计划，不执行；调用一次模型）。"
    return "（/plan 由网关异步执行）"


def _btw_reply(engine: object, key: str, arg: str) -> str:
    if not arg.strip():
        return "用法：`/btw <问题>` 旁路提问，不打断当前回合、不写入对话历史。"
    return "（/btw 由网关异步执行）"


def _init_reply(engine: object, key: str) -> str:
    return "（/init 由网关执行：扫描当前工作区生成/更新 AGENTS.md，会调用一次模型）"


def _autoprune_reply(engine: object, key: str) -> str:
    return "（/autoprune 由网关执行：查看/设置旧会话自动清理策略）"


def _refine_reply(engine: object, key: str) -> str:
    return "（/refine 由网关异步执行）"


def _retry_reply(engine: object, key: str) -> str:
    return "（/retry 由网关回合执行）"


def _model_reply(engine: object, key: str, arg: str) -> str:
    if not arg:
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
        after = engine.set_model(key, arg)  # type: ignore[attr-defined]
    except ValueError as exc:
        return f"✗ {exc}"
    except Exception as exc:
        return f"✗ 切换模型失败：{type(exc).__name__}: {exc}"
    if after == before and (arg or "").strip().lower() in ("reset", "default", "默认"):
        return f"🧠 已恢复默认模型：`{after}`"
    return f"🧠 本会话模型已切换：`{before}` → `{after}`（下一条消息生效；`/model reset` 恢复默认）"


def _new_reply(engine: object, key: str) -> str:
    if engine.is_active(key):  # type: ignore[attr-defined]
        return _busy_reply("开新会话")
    try:
        res = engine.reset_session(key)  # type: ignore[attr-defined]
    except Exception as exc:
        return f"✗ 开新会话失败：{type(exc).__name__}: {exc}"
    return (
        f"🆕 已开始新会话：清空 {res.get('archived', 0)} 条上下文消息并归档；"
        "轮次/用量计数已归零。工作区文件与长期记忆保留。"
    )


def _compact_reply(engine: object, key: str) -> str:
    if engine.is_active(key):  # type: ignore[attr-defined]
        return _busy_reply("手动压缩")
    try:
        res = engine.compact_session(key)  # type: ignore[attr-defined]
    except Exception as exc:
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


_HANDLERS: dict[str, Handler] = {
    "help": _help_op,
    "version": _engine_handler(_version_reply),
    "context": _engine_handler(_context_reply),
    "title": _arg_handler(_title_reply),
    "save": _arg_handler(_save_reply),
    "memory": _arg_ctx_handler(_memory_reply),
    "approvals": _ctx_handler(_approvals_reply),
    "undo": _arg_handler(_undo_reply),
    "queue": _arg_handler(_queue_reply),
    "steer": _arg_handler(_steer_reply),
    "voice": _arg_handler(_voice_reply),
    "rollback": _arg_handler(_rollback_reply),
    "moa": _arg_handler(_moa_reply),
    "reasoning": _arg_handler(_reasoning_reply),
    "fast": _arg_handler(_fast_reply),
    "suggestions": _arg_ctx_handler(_suggestions_reply),
    "curator": _arg_handler(_curator_reply),
    "blueprint": _arg_handler(_blueprint_reply),
    "personality": _arg_handler(_personality_reply),
    "discard": _engine_handler(_discard_reply),
    "init": _engine_handler(_init_reply),
    "autoprune": _engine_handler(_autoprune_reply),
    "resume": _arg_handler(_resume_reply),
    "review": _arg_handler(_review_reply),
    "branch": _arg_handler(_branch_reply),
    "bg": _arg_handler(_bg_reply),
    "reload": _arg_handler(_reload_reply),
    "footer": _arg_handler(_footer_reply),
    "kanban": _arg_handler(_kanban_reply),
    "busy": _arg_handler(_busy_mode_reply),
    "agents": _ctx_handler(_agents_reply),
    "refine": _engine_handler(_refine_reply),
    "learn": _arg_handler(_learn_reply),
    "plan": _arg_handler(_plan_reply),
    "btw": _arg_handler(_btw_reply),
    "retry": _engine_handler(_retry_reply),
    "usage": _engine_handler(_usage_for),
    "model": _arg_handler(_model_reply),
    "new": _engine_handler(_new_reply),
    "goal": _arg_handler(_goal_reply),
    "loop": _loop_reply,
    "compact": _engine_handler(_compact_reply),
}


def run_chat_op(op: ChatOp, engine: object, key: str, context: dict | None = None) -> str:
    """Execute one parsed chat command and return the reply text."""
    handler = _HANDLERS.get(op.name)
    if handler is None:
        return "（未知命令）"
    return handler(op, engine, key, context)


__all__ = ["ALL_WORDS", "HELP_TEXT", "ChatOp", "parse_chat_op", "parse_loop_arg", "run_chat_op"]
