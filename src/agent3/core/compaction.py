"""Context compaction for long sessions (Hermes: ``context compaction``).

A long-lived chat session accumulates *every* message: our QQ session reached
429 messages / 672 k characters (~224 k tokens) of history, so a one-word
question shipped the whole thing to the model again (events.jsonl showed
``prompt_tokens=352194`` for a 4-character turn, and 2.6–3.4 CNY for
tool-heavy turns).  Real cost, real latency, and eventually a hard context
overflow.

``compact_history()`` folds the older part of a history into one summary
message and keeps the most recent messages verbatim:

* threshold — ``AGENT3_COMPACT_CHARS`` (default **150 000** characters of
  rendered history, roughly 50 k tokens; ``0`` disables compaction);
* tail — ``AGENT3_COMPACT_KEEP`` (default **8**) recent messages are kept
  verbatim, and the cut is moved back to a human message boundary so the kept
  window never starts mid tool-call;
* tail budget — ``AGENT3_COMPACT_TAIL_CHARS`` (default **60 000** characters) caps the
  verbatim tail.  Without it a single tool-heavy turn (100+ assistant/tool messages
  between two human ones) stayed in the tail whole, so compaction folded a handful of
  old messages and left 200 k characters behind — the next turn compacted again, paid
  another summarisation call, and again failed to get under the threshold;
* folding — the dropped part is summarised in chunks of ``AGENT3_COMPACT_CHUNK``
  characters (default 120 000) so the summarisation call itself cannot overflow
  the context window: chunk 1 → summary 1, then "summary 1 + chunk 2" → summary 2,
  and so on.  The summary itself is capped at ``AGENT3_COMPACT_SUMMARY_CHARS``
  (default **2000** characters) so it does not become the next oversized message.

The result is ``[SystemMessage(summary), *tail]`` — a single extra message whose
content is the running summary, so the model keeps the gist and the session
keeps working.
"""

from __future__ import annotations

import json
import os
from typing import Any

DEFAULT_AFTER_CHARS = 150_000
DEFAULT_KEEP = 8
DEFAULT_CHUNK_CHARS = 120_000
DEFAULT_TAIL_CHARS = 60_000
DEFAULT_SUMMARY_CHARS = 2_000
MAX_MESSAGE_CHARS = 2_000  # per-message cap when rendering a message for the summary

SUMMARY_PROMPT = (
    "下面是你与用户之前对话的一部分。请把它压缩成简洁的中文要点，供你之后继续对话时当作记忆使用。\n"
    "要求：保留用户的身份/偏好/已确定的事实与数字、已完成的改动与文件路径、尚未完成的事、重要的命令与结论；\n"
    "丢弃寒暄与重复内容；用条目列出，不要编造。只输出摘要本身。\n"
    "摘要不超过 1200 字。"
)

ROLE_LABELS = {
    "user": "用户",
    "human": "用户",
    "assistant": "助手",
    "ai": "助手",
    "system": "系统",
    "tool": "工具",
}

FOLD_PROMPT = (
    "上面已有的摘要与之后的对话片段需要合并成一份新的摘要。请在保留旧摘要中仍然有效信息的前提下，"
    "把新的对话片段并入，输出一份合并后的中文条目式摘要。只输出摘要本身。摘要不超过 1200 字。"
)


def _env_int(name: str, default: int) -> int:
    raw = str(os.environ.get(name, "") or "").strip()
    try:
        return int(raw) if raw else default
    except ValueError:
        return default


def after_chars() -> int:
    """``AGENT3_COMPACT_CHARS`` (default 150000; ``0`` disables compaction)."""
    return max(0, _env_int("AGENT3_COMPACT_CHARS", DEFAULT_AFTER_CHARS))


def keep_messages() -> int:
    """``AGENT3_COMPACT_KEEP`` (default 8, minimum 2)."""
    return max(2, _env_int("AGENT3_COMPACT_KEEP", DEFAULT_KEEP))


def tail_chars() -> int:
    """``AGENT3_COMPACT_TAIL_CHARS`` (default 60000; ``0`` = no size budget for the tail)."""
    return max(0, _env_int("AGENT3_COMPACT_TAIL_CHARS", DEFAULT_TAIL_CHARS))


def summary_chars() -> int:
    """``AGENT3_COMPACT_SUMMARY_CHARS`` (default 2000, minimum 200)."""
    return max(200, _env_int("AGENT3_COMPACT_SUMMARY_CHARS", DEFAULT_SUMMARY_CHARS))


def chunk_chars() -> int:
    """``AGENT3_COMPACT_CHUNK`` (default 80000, minimum 4000)."""
    return max(4_000, _env_int("AGENT3_COMPACT_CHUNK", DEFAULT_CHUNK_CHARS))


# -- measuring ---------------------------------------------------------------
def message_chars(message: Any) -> int:
    """Rough character weight of one message (content + tool calls + payload)."""
    if isinstance(message, dict):
        try:
            return len(json.dumps(message, ensure_ascii=False, default=str))
        except (TypeError, ValueError):
            return len(str(message))
    content = getattr(message, "content", "")
    text = (
        content
        if isinstance(content, str)
        else json.dumps(content, ensure_ascii=False, default=str)
    )
    extra = 0
    calls = getattr(message, "tool_calls", None)
    if calls:
        try:
            extra += len(json.dumps(calls, ensure_ascii=False, default=str))
        except (TypeError, ValueError):
            extra += len(str(calls))
    return len(text) + extra


def history_chars(history: list[Any]) -> int:
    return sum(message_chars(m) for m in history)


def should_compact(history: list[Any], limit: int | None = None) -> bool:
    limit = after_chars() if limit is None else limit
    if limit <= 0:
        return False
    if len(history) <= keep_messages() + 1:
        return False
    return history_chars(history) > limit


# -- rendering ---------------------------------------------------------------
def _content_text(message: Any) -> str:
    content = (
        message.get("content") if isinstance(message, dict) else getattr(message, "content", "")
    )
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        bits: list[str] = []
        for part in content:
            if isinstance(part, str):
                bits.append(part)
            elif isinstance(part, dict):
                bits.append(str(part.get("text") or part.get("type") or ""))
        return "\n".join(b for b in bits if b)
    return "" if content is None else str(content)


def render_message(message: Any, cap: int = MAX_MESSAGE_CHARS) -> str:
    """One readable line-ish block for the summariser (truncated to ``cap``)."""
    if isinstance(message, dict):
        role = ROLE_LABELS.get(
            str(message.get("role") or "user"), str(message.get("role") or "user")
        )
        text = _content_text(message)
    else:
        kind = type(message).__name__.lower()
        if "human" in kind:
            role = "用户"
        elif "system" in kind:
            role = "系统"
        elif "tool" in kind:
            role = f"工具 {getattr(message, 'name', '') or ''}".strip()
        else:
            role = "助手"
        text = _content_text(message)
        calls = getattr(message, "tool_calls", None)
        if calls:
            try:
                shown = json.dumps(calls, ensure_ascii=False, default=str)
            except (TypeError, ValueError):
                shown = str(calls)
            text = f"{text}\n[调用工具] {shown}" if text else f"[调用工具] {shown}"
    text = text.strip()
    if len(text) > cap:
        text = text[:cap] + f" …(截断，原长 {len(text)} 字)"
    return f"[{role}] {text}" if text else f"[{role}] (空)"


def render_history(messages: list[Any]) -> str:
    return "\n".join(render_message(m) for m in messages)


# -- splitting ---------------------------------------------------------------
def split_index(history: list[Any], keep: int | None = None, tail_limit: int | None = None) -> int:
    """Index where the verbatim tail starts; 0 means "nothing older to fold".

    The cut prefers a human message (so the kept window never opens on an orphan tool
    result) and then moves *forward* until the kept window fits ``AGENT3_COMPACT_TAIL_CHARS``
    — a tool-heavy turn with 100+ assistant/tool messages must not stay in the tail whole
    just because no human message sits inside it.
    """
    keep = keep_messages() if keep is None else keep
    limit = tail_chars() if tail_limit is None else max(0, tail_limit)
    n = len(history)
    if n <= keep:
        return 0
    start = n - keep
    human = 0
    for i in range(start, 0, -1):  # prefer opening the kept window on a human message
        if _is_human(history[i]):
            human = i
            break
    if human and (limit <= 0 or history_chars(history[human:]) <= limit):
        start = human
    elif limit > 0:
        tail = history_chars(history[start:])
        while start < n and tail > limit:
            tail -= message_chars(history[start])
            start += 1
    while start < n and _is_tool(history[start]):  # never open on an orphan tool result
        start += 1
    if start >= n:  # keep at least the final message, whatever it is
        start = n - 1
    return start if start > 0 else 0


def _is_human(message: Any) -> bool:
    if isinstance(message, dict):
        return str(message.get("role") or "") in {"user", "human"}
    return "human" in type(message).__name__.lower()


def _is_tool(message: Any) -> bool:
    if isinstance(message, dict):
        return str(message.get("role") or "") == "tool"
    return "tool" in type(message).__name__.lower()


def _chunks(text: str, size: int) -> list[str]:
    return [text[i : i + size] for i in range(0, len(text), size)] or [""]


# -- summarising -------------------------------------------------------------
def _invoke_text(model: Any, prompt: str) -> str:
    from langchain_core.messages import HumanMessage

    from ..infra import trace
    from .llm import cost_cny
    from .tracing import model_name_of

    name = model_name_of(model) or "llm"
    with trace.span("llm", name, purpose="compact") as sp:
        response = model.invoke([HumanMessage(content=prompt)])
        usage = getattr(response, "usage_metadata", None) or {}
        pt = int(usage.get("input_tokens") or 0)
        ct = int(usage.get("output_tokens") or 0)
        sp.fields.update(
            {
                "prompt_tokens": pt,
                "completion_tokens": ct,
                "cost_cny": cost_cny(name, pt, ct),
            }
        )
    content = getattr(response, "content", "")
    if isinstance(content, list):
        content = "\n".join(
            str(p.get("text", "")) if isinstance(p, dict) else str(p) for p in content
        )
    return str(content or "").strip()


def cap_summary(text: str, cap: int | None = None) -> str:
    """Hard cap on the summary length (the model is asked for ≤1200 chars, but must not be trusted)."""
    cap = summary_chars() if cap is None else max(1, cap)
    text = text.strip()
    if len(text) <= cap:
        return text
    note = " …(摘要已截断)"
    if cap <= len(note) + 8:  # too small for the marker — plain truncation
        return text[:cap]
    room = cap - len(note)
    head = text[:room]
    cut = max(head.rfind("\n"), head.rfind("。"))
    if cut > room // 2:
        head = head[: cut + 1]
    return head.rstrip() + note


def summarise_text(text: str, model: Any, size: int | None = None, info: dict | None = None) -> str:
    """Fold ``text`` into one summary, chunk by chunk, carrying the summary forward."""
    size = chunk_chars() if size is None else max(1, size)
    chunks = _chunks(text, size)
    if info is not None:
        info["chunks"] = len(chunks)
    summary = ""
    for chunk in chunks:
        body = (
            f"{FOLD_PROMPT}\n\n【已有摘要】\n{summary}\n\n【新的对话片段】\n{chunk}"
            if summary
            else f"{SUMMARY_PROMPT}\n\n【对话片段】\n{chunk}"
        )
        part = _invoke_text(model, body)
        if not part:
            raise ValueError("compaction model returned an empty summary")
        summary = cap_summary(part)
    return summary


def compact_history(history: list[Any], model: Any) -> tuple[list[Any], dict[str, Any] | None]:
    """Return ``([summary_message, *tail], info)``; ``(history, None)`` when nothing to fold.

    Raises whatever the summarisation call raises — the caller decides whether to
    keep the old history and carry on.
    """
    cut = split_index(history)
    if cut <= 0:
        return history, None
    older, tail = list(history[:cut]), list(history[cut:])
    if not older:
        return history, None
    plan: dict[str, Any] = {}
    summary = summarise_text(render_history(older), model, info=plan)
    from langchain_core.messages import SystemMessage

    note = (
        "以下是你与用户之前对话的压缩摘要（更早的原始消息为节省上下文已折叠；工作区文件与磁盘上的会话记录仍然完整）：\n"
        f"{summary}"
    )
    merged = [SystemMessage(content=note), *tail]
    info = {
        "before_messages": len(history),
        "after_messages": len(merged),
        "dropped_messages": len(older),
        "chars_before": history_chars(history),
        "chars_after": history_chars(merged),
        "summary_chars": len(summary),
        "chunks": int(plan.get("chunks") or 0),
        "tail_chars": history_chars(tail),
    }
    return merged, info
