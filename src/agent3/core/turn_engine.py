"""Turn engine — runs one agent³ turn for a session.

Extracted from the IM gateway so the same logic (build/reload the agent from its
harness, invoke it, persist history + transcript + counters, emit observability
events) is independent of the transport (QQ / A2A / cron / CLI).

Per-session state lives here; the gateway owns the chat-protocol bits (approval
replies, media parts, cron loop).
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import threading
import time
from pathlib import Path
from typing import Any, Callable

from ..infra import ledger, obs, store, trace
from ..infra.config import (
    DEFAULT_SELF_DIR,
    DEFAULT_VENV_BIN,
    REPO_ROOT,
    fallback_model_spec,
    user_skills_dir,
    validate_security_mode,
)
from . import compaction
from . import self_review as self_review_mod
from .budget import WRAPUP_NUDGE, recursion_limit
from .llm import cost_cny, default_model, make_chat_model, provider_for_model
from .substrate import (
    CHAT_BASE_PROMPT,
    DeepAgentsSubstrate,
    _usage_from_messages,
    fingerprint_tree,
)

log = logging.getLogger("agent3.gateway")

#: transcript text written when a turn is found unfinished at boot (crash recovery)
INTERRUPTED_TURN_NOTICE = (
    "⚠️ 上一回合在执行中被中断（网关重启或进程崩溃），没有产生回复。如需继续，请再发一次。"
)

#: prefix prepended to the answer when the fallback model had to answer the turn
FALLBACK_NOTICE_TEMPLATE = "🔄 主模型（{primary}）调用失败，本轮由备用模型 {fallback} 回答。\n"

#: answer recorded when the kill switch (``/stop``) aborted a running turn
ABORTED_TURN_NOTICE = (
    "⏹ 已按你的要求中止这一回合（停止开关）。已完成的部分保留在会话里；"
    "发 /pause off 或 /unpause 解除暂停后可以让我接着做。"
)


def _normalise_history(history: list[Any]) -> list[Any]:
    """History may hold plain dicts (the new user msg) + LangChain messages → all messages."""
    from langchain_core.messages import AIMessage, HumanMessage

    norm: list[Any] = []
    for m in history:
        if isinstance(m, dict):
            content = str(m.get("content") or "")
            norm.append(
                AIMessage(content=content)
                if m.get("role") == "assistant"
                else HumanMessage(content=content)
            )
        else:
            norm.append(m)
    return norm


class TurnEngine:
    """One turn = one deepagents invoke + persistence, serialised per session."""

    def __init__(
        self,
        *,
        model: str | None = None,
        memory_bank: str | None = None,
        memory_autosave: bool = False,
        security: str = "standard",
        output_dir: Path = Path("runs/gateway"),
        workspace: Path | None = None,
        harness: Path | None = None,
        self_dir: Path | None = None,
        allow_paths: list[Path] | None = None,
        substrate_factory: Callable[[str], Any] | None = None,
        extra_tools_factory: Callable[[str], list[Any] | None] | None = None,
        fallback_model: str | None = None,
        fallback_substrate_factory: Callable[[str], Any] | None = None,
        self_review: bool | None = None,
    ) -> None:
        self.model = model or default_model()
        self.memory_bank = memory_bank
        self.memory_autosave = memory_autosave
        self.security = validate_security_mode(security)
        self.self_review = self_review_mod.enabled() if self_review is None else bool(self_review)
        self.output_dir = Path(output_dir)
        self.output_dir.mkdir(parents=True, exist_ok=True)
        self.fixed_workspace = Path(workspace) if workspace else None
        self.harness = Path(harness) if harness else None
        if self_dir is None and DEFAULT_SELF_DIR.is_dir():
            self_dir = DEFAULT_SELF_DIR
        self.self_dir = Path(self_dir) if self_dir else None
        if allow_paths is None:
            allow_paths = [REPO_ROOT, *([DEFAULT_VENV_BIN] if DEFAULT_VENV_BIN.is_dir() else [])]
        self.allow_paths = list(allow_paths)
        self._substrate_factory = substrate_factory
        self._extra_tools_factory = extra_tools_factory
        # reliability: a fallback model (env AGENT3_FALLBACK_MODEL or the shared Hermes
        # config's ``fallback_model`` block — its own provider/credentials included) is
        # tried once when an invoke fails outright; failures never crash the caller.
        spec = {} if fallback_model else (fallback_model_spec() or {})
        self.fallback_model = (fallback_model or spec.get("model") or "").strip() or None
        self.fallback_base_url = str(spec.get("base_url") or "").strip()
        self.fallback_api_key = str(spec.get("api_key") or "").strip()
        self._fallback_substrate_factory = fallback_substrate_factory
        # langgraph tick safety net (AGENT3_RECURSION_LIMIT); the real cap is the per-turn
        # TurnBudget (AGENT3_MAX_TURNS model calls) enforced by the budget middleware.
        self.recursion_limit = recursion_limit()
        self._budgets: dict[str, Any] = {}
        self._guards: dict[str, Any] = {}
        self._bare_models: dict[str, Any] = {}

        self.histories: dict[str, list[Any]] = {}
        self._agents: dict[str, Any] = {}
        self._subs: dict[str, DeepAgentsSubstrate] = {}
        self._turns: dict[str, int] = {}
        self._usage: dict[str, dict[str, int]] = {}
        self._prompts: dict[str, str | None] = {}
        self._mem_ctx: dict[str, str | None] = {}
        self._session_models: dict[str, str] = {}  # per-session /model override
        self._locks: dict[str, threading.Lock] = {}
        self._locks_guard = threading.Lock()
        # live turn feedback (IM heartbeats + mid-run steering).  These objects are shared
        # with the agent's middleware for the lifetime of the session.
        self._progress_objs: dict[str, Any] = {}
        self._steering_objs: dict[str, Any] = {}
        self._active_turns: set[str] = set()
        self._live_guard = threading.Lock()
        self._queues: dict[str, list[str]] = {}
        self._retry_drafts: dict[str, str] = {}

    # -- paths & per-session state ---------------------------------------------
    def session_dir(self, key: str) -> Path:
        digest = hashlib.sha1(key.encode()).hexdigest()[:12]
        return self.output_dir / "sessions" / digest

    @staticmethod
    def _overlay_skills(ws: Path, source: Path, *, overwrite: bool) -> None:
        """Overlay the user skill library (``~/.agent3/skills``) into ``ws/skills``."""
        import shutil

        if not source.is_dir():
            return
        for src in source.rglob("*"):
            if src.is_symlink() or not src.is_file():
                continue
            rel = src.relative_to(source)
            dst = ws / "skills" / rel
            if dst.exists() and not overwrite:
                continue
            dst.parent.mkdir(parents=True, exist_ok=True)
            if dst.exists():
                continue  # never clobber a file seeded from self_dir/agent edits
            shutil.copy2(src, dst)

    def workspace_for(self, key: str) -> Path:
        """Return the session workspace; seed it once (never overwrite the agent's own edits)."""
        if self.fixed_workspace is not None:
            ws = self.fixed_workspace
        else:
            ws = self.session_dir(key) / "workspace"
        ws.mkdir(parents=True, exist_ok=True)
        fresh = not (ws / "systemprompt.md").exists()
        if fresh:
            if self.harness is not None:
                import shutil

                shutil.copytree(self.harness, ws, dirs_exist_ok=True)
            elif self.self_dir is not None:
                import shutil

                shutil.copytree(self.self_dir, ws, dirs_exist_ok=True)
            else:
                (ws / "systemprompt.md").write_text(CHAT_BASE_PROMPT, encoding="utf-8")
        elif self.self_dir is not None:
            # existing workspace: add files the self-dir has but the session lacks (never overwrite edits)
            import shutil

            for src in self.self_dir.rglob("*"):
                if src.is_file():
                    dst = ws / src.relative_to(self.self_dir)
                    if not dst.exists():
                        dst.parent.mkdir(parents=True, exist_ok=True)
                        shutil.copy2(src, dst)
        # user-installed skills: add missing files on every access (new skills become visible on
        # the next turn; agent edits and built-in copies are never overwritten)
        self._overlay_skills(ws, user_skills_dir(), overwrite=False)
        return ws

    def lock_for(self, key: str) -> threading.Lock:
        """Per-session mutex: concurrent messages in one session run one at a time."""
        with self._locks_guard:
            lock = self._locks.get(key)
            if lock is None:
                lock = self._locks[key] = threading.Lock()
            return lock

    # -- live turn feedback ------------------------------------------------------
    def progress_for(self, key: str) -> Any:
        """The session's :class:`agent3.core.progress.TurnProgress` (created once)."""
        with self._live_guard:
            obj = self._progress_objs.get(key)
            if obj is None:
                from .progress import TurnProgress

                obj = self._progress_objs[key] = TurnProgress()
            return obj

    def steering_for(self, key: str) -> Any:
        """The session's :class:`agent3.core.steering.SteeringQueue` (created once)."""
        with self._live_guard:
            obj = self._steering_objs.get(key)
            if obj is None:
                from .steering import SteeringQueue

                obj = self._steering_objs[key] = SteeringQueue()
            return obj

    def any_active(self) -> bool:
        """Whether any session currently has a turn in flight."""
        with self._live_guard:
            return bool(self._active_turns)

    def active_sessions(self) -> list[str]:
        """Session keys that currently have a turn in flight."""
        with self._live_guard:
            return sorted(self._active_turns)

    def is_active(self, key: str) -> bool:
        """True while a turn for ``key`` is in flight (lock held / invoke running)."""
        with self._live_guard:
            return key in self._active_turns

    def steer(self, key: str, text: str) -> bool:
        """Queue ``text`` as a mid-run correction if a turn is active. False when idle."""
        with self._live_guard:
            active = key in self._active_turns
        if not active:
            return False
        cleaned = str(text or "").strip()
        if not cleaned:
            return False
        self.steering_for(key).push(cleaned)
        log.info("steering queued session=%s chars=%d", key, len(cleaned))
        return True

    def abort(self, key: str | None = None, reason: str = "") -> int:
        """Stop the active turn for ``key`` (or every active turn) at its next boundary.

        Cooperative: the progress middleware raises :class:`TurnAborted` at the next
        model or tool call, so a turn blocked inside one long tool waits for that call
        to return.  Returns the number of turns that were asked to stop.
        """
        with self._live_guard:
            keys = (
                list(self._active_turns)
                if key is None
                else ([key] if key in self._active_turns else [])
            )
        for k in keys:
            self.progress_for(k).request_abort(reason)
        if keys:
            log.warning("abort requested sessions=%s reason=%s", ",".join(keys), reason or "-")
        return len(keys)

    def progress_snapshot(self, key: str) -> dict[str, Any]:
        """Current activity snapshot for the session's running turn ({} if none)."""
        with self._live_guard:
            obj = self._progress_objs.get(key)
        return obj.snapshot() if obj is not None else {}

    def load_history(self, key: str) -> list[Any]:
        return store.load_history(self.session_dir(key))

    def substrate_for(self, key: str) -> Any:
        if self._substrate_factory is not None:
            return self._substrate_factory(key)
        sub = self._subs.get(key)
        if sub is None:
            sub = DeepAgentsSubstrate(
                model=make_chat_model(self.model_for(key)),
                model_name=self.model_for(key),
                memory_bank=self.memory_bank,
                memory_autosave=self.memory_autosave,
                security=self.security,
                allow_paths=self.allow_paths,
                progress=self.progress_for(key),
                steering=self.steering_for(key),
            )
            self._subs[key] = sub
        return sub

    def _extra_tools(self, key: str) -> list[Any] | None:
        if self._extra_tools_factory is None:
            return None
        return self._extra_tools_factory(key)

    def _fallback_agent_for(self, key: str, ws: Path, text: str) -> Any:  # noqa: ARG002
        """Build an agent on the fallback model (used once after an invoke failure)."""
        if self._fallback_substrate_factory is not None:
            sub = self._fallback_substrate_factory(key)
        else:
            sub = DeepAgentsSubstrate(
                model=make_chat_model(
                    self.fallback_model,
                    base_url=self.fallback_base_url,
                    api_key=self.fallback_api_key,
                ),
                model_name=self.fallback_model,
                memory_bank=self.memory_bank,
                memory_autosave=self.memory_autosave,
                security=self.security,
                allow_paths=self.allow_paths,
                progress=self.progress_for(key),
                steering=self.steering_for(key),
            )
        agent = sub.build(
            ws, memory_context=self._mem_ctx.get(key), extra_tools=self._extra_tools(key)
        )
        self._budgets[key] = getattr(sub, "last_budget", None)
        self._guards[key] = getattr(sub, "last_guard", None)
        return agent

    def _reset_budget(self, key: str) -> Any | None:
        """Zero the session's per-turn counters (budget + loop guard) before one turn."""
        budget = self._budgets.get(key)
        if budget is not None:
            budget.reset()
        guard = self._guards.get(key)
        if guard is not None:
            guard.reset()
        return budget

    def _bare_model(self, model_name: str | None = None) -> Any:
        """The chat model without any tool binding (used for a wrap-up call)."""
        name = model_name or self.model
        model = self._bare_models.get(name)
        if model is None:
            model = self._bare_models[name] = make_chat_model(name)
        return model

    def _bare_model_for(self, key: str) -> Any:
        """Bare model for the session's current model (keeps zero-arg monkeypatch compat)."""
        name = self.model_for(key)
        return self._bare_model() if name == self.model else self._bare_model(name)

    # -- persistent per-session goal (/goal) -----------------------------------------
    def _goal_path(self, key: str) -> Path:
        return self.session_dir(key) / "goal.json"

    def goal_for(self, key: str) -> dict[str, Any] | None:
        """The session's persistent goal (``goal.json``), or ``None``."""
        path = self._goal_path(key)
        if not path.is_file():
            return None
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        if not isinstance(data, dict) or not str(data.get("text") or "").strip():
            return None
        return {
            "text": str(data["text"]).strip(),
            "created_at": float(data.get("created_at") or 0.0),
            "updated_at": float(data.get("updated_at") or 0.0),
            "turns": int(data.get("turns") or 0),
        }

    def set_goal(self, key: str, text: str) -> dict[str, Any]:
        """Set (or replace) the persistent goal; raises ValueError on empty/oversized text."""
        cleaned = str(text or "").strip()
        if not cleaned:
            raise ValueError("goal text is empty")
        if len(cleaned) > 2000:
            raise ValueError(f"goal text too long ({len(cleaned)} chars; max 2000)")
        now = time.time()
        prev = self.goal_for(key)
        goal = {
            "text": cleaned,
            "created_at": (prev or {}).get("created_at") or now,
            "updated_at": now,
            "turns": 0,
        }
        path = self._goal_path(key)
        path.parent.mkdir(parents=True, exist_ok=True)
        store.atomic_write_json(path, goal)
        try:
            os.chmod(path, 0o600)
        except OSError:
            pass
        obs.record("goal_set", chars=len(cleaned))
        return goal

    def clear_goal(self, key: str) -> dict[str, Any] | None:
        path = self._goal_path(key)
        prev = self.goal_for(key)
        try:
            path.unlink(missing_ok=True)
        except OSError:
            pass
        if prev is not None:
            obs.record("goal_cleared", chars=len(prev["text"]))
        return prev

    def note_goal_turn(self, key: str) -> dict[str, Any] | None:
        """Bump the active goal's turn counter at the start of a turn."""
        goal = self.goal_for(key)
        if goal is None:
            return None
        goal["turns"] = int(goal.get("turns") or 0) + 1
        goal["updated_at"] = time.time()
        try:
            store.atomic_write_json(self._goal_path(key), goal)
        except Exception:  # noqa: BLE001
            log.debug("goal counter persist failed", exc_info=True)
        return goal

    def goal_context(self, key: str) -> str | None:
        """The per-turn goal note injected into the user message (None when no goal)."""
        goal = self.note_goal_turn(key)
        if goal is None:
            return None
        when = time.strftime("%Y-%m-%d %H:%M", time.localtime(goal.get("created_at") or 0))
        return (
            f"[当前目标] {goal['text']}\n"
            f"（这是本会话的持久目标，设置于 {when}，已持续 {goal['turns']} 轮；"
            "若用户本轮另有指示以其为准；用户可用 /goal clear 清除）"
        )

    # -- per-session model override & chat commands --------------------------------
    def model_for(self, key: str) -> str:
        """The model this session uses: a /model override, else the default model."""
        return self._session_models.get(key) or self.model

    def set_model(self, key: str, name: str | None) -> str:
        """Set (or reset with ``None``/``default``) the session model; rebuilds the agent next turn."""
        cleaned = str(name or "").strip()
        if not cleaned or cleaned.lower() in ("reset", "default", "默认"):
            self._session_models.pop(key, None)
        else:
            if len(cleaned) > 120 or any(c.isspace() for c in cleaned):
                raise ValueError(f"invalid model name: {cleaned!r}")
            self._session_models[key] = cleaned
            self._agents.pop(key, None)
            self._subs.pop(key, None)
            self._prompts.pop(key, None)
            self._budgets.pop(key, None)
            self._guards.pop(key, None)
            self._mem_ctx.pop(key, None)
        return self.model_for(key)

    def session_usage(self, key: str) -> dict[str, Any]:
        """Token/cost/turn summary for ``/usage`` (in-memory, falling back to session.json)."""
        usage = dict(self._usage.get(key) or {})
        turns = self._turns.get(key)
        if not usage and turns is None:
            meta = store.load_session_meta(self.session_dir(key)) or {}
            usage = dict(meta.get("usage") or {})
            turns = meta.get("turns")
        pt = int(usage.get("prompt_tokens") or 0)
        ct = int(usage.get("completion_tokens") or 0)
        model = self.model_for(key)
        history = self.histories.get(key)
        return {
            "session": key,
            "model": model,
            "default_model": self.model,
            "override": key in self._session_models,
            "turns": int(turns or 0),
            "messages": len(history) if history is not None else len(self.load_history(key)),
            "prompt_tokens": pt,
            "completion_tokens": ct,
            "total_tokens": pt + ct,
            "cost_cny": cost_cny(model, pt, ct),
            "memory_bank": self.memory_bank,
        }

    def reset_session(self, key: str) -> dict[str, Any]:
        """``/new``: archive the conversation, clear history + turn/usage counters (workspace kept)."""
        session_dir = self.session_dir(key)
        session_dir.mkdir(parents=True, exist_ok=True)
        history = self.histories.get(key)
        if history is None:
            history = self.load_history(key)
        archived = len(history)
        if history:
            store.archive_messages(session_dir, history)
        store.rewrite_messages(session_dir, [])
        self.histories[key] = []
        self._turns[key] = 0
        self._usage[key] = {"prompt_tokens": 0, "completion_tokens": 0}
        self.steering_for(key).clear()
        obs.record("session_reset", archived=archived)
        return {"archived": archived, "model": self.model_for(key)}

    def compact_session(self, key: str) -> dict[str, Any]:
        """``/compact``: fold the older history into a summary now (ignores the size threshold)."""
        history = self.histories.get(key)
        if history is None:
            history = self.load_history(key)
        if not history:
            return {"compacted": False, "reason": "empty"}
        try:
            compacted, info = compaction.compact_history(history, self._bare_model_for(key))
        except Exception as exc:  # noqa: BLE001
            log.exception("manual compaction failed session=%s", key)
            return {"compacted": False, "reason": "error", "error": f"{type(exc).__name__}: {exc}"}
        if info is None:
            return {"compacted": False, "reason": "too_short", "messages": len(history)}
        session_dir = self.session_dir(key)
        try:
            session_dir.mkdir(parents=True, exist_ok=True)
            store.archive_messages(session_dir, history)
            store.rewrite_messages(session_dir, compacted)
        except Exception:  # noqa: BLE001
            log.exception("compaction persistence failed session=%s", key)
        self.histories[key] = compacted
        obs.record("compact", ok=True, manual=True, **info)
        return {"compacted": True, "profile": compaction.settings().profile, **info}

    # -- chat helpers: title / context / undo / export / queue / side question -------
    @staticmethod
    def _msg_role(m: Any) -> str:
        if isinstance(m, dict):
            return str(m.get("role") or "user")
        cls = type(m).__name__.lower()
        if "human" in cls:
            return "user"
        if "ai" in cls:
            return "assistant"
        if "system" in cls:
            return "system"
        if "tool" in cls:
            return "tool"
        return "assistant"

    @staticmethod
    def _msg_text(m: Any) -> str:
        raw = m.get("content") if isinstance(m, dict) else getattr(m, "content", "")
        if isinstance(raw, list):
            parts: list[str] = []
            for item in raw:
                if isinstance(item, dict):
                    parts.append(str(item.get("text") or item.get("content") or ""))
                else:
                    parts.append(str(item))
            return "".join(parts)
        return str(raw or "")

    def _history_for(self, key: str) -> list[Any]:
        history = self.histories.get(key)
        if history is None:
            history = self.load_history(key)
        return history

    BUSY_MODES = ("steer", "queue")

    def _busy_mode_path(self, key: str) -> Path:
        return self.session_dir(key) / "busy.txt"

    def busy_mode(self, key: str) -> str:
        """How plain messages behave while a turn is running: steer (default) or queue."""
        path = self._busy_mode_path(key)
        try:
            raw = path.read_text(encoding="utf-8").strip().lower() if path.is_file() else ""
        except OSError:
            raw = ""
        return raw if raw in self.BUSY_MODES else "steer"

    def set_busy_mode(self, key: str, mode: str) -> str:
        cleaned = str(mode or "").strip().lower()
        aliases = {"queue": "queue", "排队": "queue", "queueing": "queue",
                   "steer": "steer", "纠正": "steer", "默认": "steer", "default": "steer"}
        if cleaned not in aliases:
            raise ValueError("模式只支持 steer 或 queue")
        value = aliases[cleaned]
        path = self._busy_mode_path(key)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(value + "\n", encoding="utf-8")
        try:
            path.chmod(0o600)
        except OSError:
            pass
        return value

    def _title_path(self, key: str) -> Path:
        return self.session_dir(key) / "title.txt"

    def get_title(self, key: str) -> str:
        path = self._title_path(key)
        try:
            return path.read_text(encoding="utf-8").strip() if path.is_file() else ""
        except OSError:
            return ""

    def set_title(self, key: str, title: str) -> str:
        cleaned = " ".join(str(title or "").split())
        if len(cleaned) > 80:
            raise ValueError("标题过长（最多 80 字）")
        path = self._title_path(key)
        if not cleaned or cleaned.lower() in ("clear", "reset", "清除"):
            try:
                path.unlink()
            except FileNotFoundError:
                pass
            return ""
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(cleaned + "\n", encoding="utf-8")
        try:
            path.chmod(0o600)
        except OSError:
            pass
        return cleaned

    def context_info(self, key: str) -> dict[str, Any]:
        history = self._history_for(key)
        chars = sum(len(self._msg_text(m)) for m in history)
        usage = self.session_usage(key)
        st = compaction.settings()
        return {
            "session": key,
            "model": self.model_for(key),
            "messages": len(history),
            "user_turns": sum(1 for m in history if self._msg_role(m) == "user"),
            "chars": chars,
            "threshold_chars": st.after_chars,
            "profile": st.profile,
            "last_prompt_tokens": int(usage.get("prompt_tokens") or 0),
            "last_completion_tokens": int(usage.get("completion_tokens") or 0),
            "total_tokens": int(usage.get("total_tokens") or 0),
            "cost_cny": float(usage.get("cost_cny") or 0),
            "goal": bool(self.goal_for(key)),
            "title": self.get_title(key),
        }

    def last_user_text(self, key: str) -> str | None:
        for m in reversed(self._history_for(key)):
            if self._msg_role(m) == "user":
                text = self._msg_text(m).strip()
                if text:
                    return text
        return None

    def consume_retry_text(self, key: str) -> str | None:
        """Text for ``/retry``: an undone draft first, else the last user message."""
        draft = self._retry_drafts.pop(key, None)
        if draft:
            return draft
        return self.last_user_text(key)

    def undo_last(self, key: str, n: int = 1) -> dict[str, Any]:
        history = list(self._history_for(key))
        idxs = [i for i, m in enumerate(history) if self._msg_role(m) == "user"]
        if not idxs:
            return {"undone": 0, "removed": 0, "messages": len(history), "last_user": ""}
        n = max(1, min(int(n), len(idxs)))
        cut = idxs[-n]
        removed = history[cut:]
        kept = history[:cut]
        session_dir = self.session_dir(key)
        session_dir.mkdir(parents=True, exist_ok=True)
        if removed:
            store.archive_messages(session_dir, removed)
            store.rewrite_messages(session_dir, kept)
        self.histories[key] = kept
        current_turns = self._turns.get(key)
        if current_turns is None:
            current_turns = int((store.load_session_meta(session_dir) or {}).get("turns") or 0)
        self._turns[key] = max(0, int(current_turns) - n)
        last_user = ""
        for m in reversed(removed):
            if self._msg_role(m) == "user":
                last_user = self._msg_text(m)
                break
        if last_user:
            self._retry_drafts[key] = last_user
        return {"undone": n, "removed": len(removed), "messages": len(kept), "last_user": last_user}

    def export_session(self, key: str, fmt: str = "md", name: str = "") -> Path:
        import re

        fmt = str(fmt or "md").strip().lower()
        ext = {"md": "md", "markdown": "md", "json": "json"}.get(fmt, "")
        if not ext:
            raise ValueError("格式只支持 md 或 json")
        history = self._history_for(key)
        session_dir = self.session_dir(key)
        outdir = session_dir / "exports"
        outdir.mkdir(parents=True, exist_ok=True)
        if name:
            if not re.match(r"^[A-Za-z0-9._-]{1,80}$", name):
                raise ValueError("文件名只允许字母数字 . _ -（≤80）")
            fname = name if name.endswith("." + ext) else f"{name}.{ext}"
        else:
            fname = f"session-{time.strftime('%Y%m%d-%H%M%S')}.{ext}"
        path = (outdir / fname).resolve()
        if outdir.resolve() not in path.parents:
            raise ValueError("非法导出路径")
        rows = [
            {"role": self._msg_role(m), "content": self._msg_text(m)} for m in history
        ]
        if ext == "json":
            import json as _json

            payload = {
                "session": key,
                "title": self.get_title(key),
                "exported_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
                "messages": rows,
            }
            store.atomic_write_text(path, _json.dumps(payload, ensure_ascii=False, indent=2) + "\n")
        else:
            lines = [f"# Session {key}", ""]
            title = self.get_title(key)
            if title:
                lines += [f"_{title}_", ""]
            for row in rows:
                lines += [f"## {row['role']}", "", row["content"], ""]
            store.atomic_write_text(path, "\n".join(lines).rstrip() + "\n")
        try:
            path.chmod(0o600)
        except OSError:
            pass
        return path

    def queue_add(self, key: str, text: str) -> int:
        cleaned = str(text or "").strip()
        if not cleaned:
            raise ValueError("排队内容为空")
        if len(cleaned) > 4000:
            raise ValueError("排队内容过长（最多 4000 字）")
        queue = self._queues.setdefault(key, [])
        if len(queue) >= 10:
            raise ValueError("排队已满（最多 10 条）")
        queue.append(cleaned)
        return len(queue)

    def queue_list(self, key: str) -> list[str]:
        return list(self._queues.get(key) or [])

    def queue_pop(self, key: str) -> str | None:
        queue = self._queues.get(key)
        if not queue:
            return None
        item = queue.pop(0)
        if not queue:
            self._queues.pop(key, None)
        return item

    def queue_clear(self, key: str) -> int:
        queue = self._queues.pop(key, None) or []
        return len(queue)

    def side_question(self, key: str, question: str) -> str:
        question = str(question or "").strip()
        if not question:
            raise ValueError("缺少问题")
        from langchain_core.messages import HumanMessage, SystemMessage

        recent: list[str] = []
        for m in self._history_for(key)[-8:]:
            text = self._msg_text(m).strip()
            if text:
                if len(text) > 1500:
                    text = text[:1500] + "…"
                recent.append(f"[{self._msg_role(m)}] {text}")
        prompt = (
            "Conversation so far:\n"
            + ("\n\n".join(recent) if recent else "(no history)")
            + "\n\nSide question (answer concisely; this exchange is NOT added to the conversation):\n"
            + question
        )
        model_name = self.model_for(key)
        response = self._bare_model_for(key).invoke(
            [
                SystemMessage(
                    content=(
                        "You answer a side question about the current conversation. "
                        "Do not call tools. Be concise and accurate."
                    )
                ),
                HumanMessage(content=prompt),
            ]
        )
        text = str(getattr(response, "content", "") or "").strip()
        usage = getattr(response, "usage_metadata", None) or {}
        pt = int(usage.get("input_tokens") or 0)
        ct = int(usage.get("output_tokens") or 0)
        total = self._usage.setdefault(key, {"prompt_tokens": 0, "completion_tokens": 0})
        total["prompt_tokens"] += pt
        total["completion_tokens"] += ct
        total["total_tokens"] = total["prompt_tokens"] + total["completion_tokens"]
        obs.record(
            "btw",
            prompt_tokens=pt,
            completion_tokens=ct,
            cost_cny=cost_cny(model_name, pt, ct),
        )
        return text or "(no answer)"

    def review_recent(self, key: str, instructions: str = "") -> dict[str, Any]:
        """``/review``: one independent, tool-less model pass over the recent work.

        Fresh context (no history carried from the main agent) so it can catch mistakes
        the working agent rationalised; never modifies the conversation or workspace.
        """
        from langchain_core.messages import HumanMessage, SystemMessage

        history = self._history_for(key)
        if not history:
            raise ValueError("当前没有对话可审查")
        lines: list[str] = []
        budget = 12_000
        for m in history[-24:]:
            role = self._msg_role(m)
            if role in ("tool", "system"):
                continue
            text = self._msg_text(m).strip()
            if not text:
                continue
            if len(text) > 1_500:
                text = text[:1500] + "…"
            chunk = f"[{role}] {text}"
            if sum(len(x) for x in lines) + len(chunk) > budget:
                break
            lines.append(chunk)
        transcript = "\n\n".join(lines) or "(no text turns)"
        extra = str(instructions or "").strip()
        prompt = (
            "Transcript of the work discussed (most recent last):\n\n"
            + transcript
            + (
                "\n\nReviewer instructions from the user:\n" + extra
                if extra
                else "\n\nNo extra instructions: give a general review."
            )
        )
        response = self._bare_model_for(key).invoke(
            [
                SystemMessage(
                    content=(
                        "You are an independent reviewer. You have NO prior context beyond the "
                        "transcript below. Review the work: correctness, bugs, risks, missing "
                        "tests/checks, and whether the claimed results actually follow from what "
                        "was shown. Be concrete and do not invent facts not in the transcript. "
                        "Answer in the same language as the transcript."
                    )
                ),
                HumanMessage(content=prompt),
            ]
        )
        text = str(getattr(response, "content", "") or "").strip()
        usage = getattr(response, "usage_metadata", None) or {}
        pt = int(usage.get("input_tokens") or 0)
        ct = int(usage.get("output_tokens") or 0)
        model_name = self.model_for(key)
        cost = self._record_aux_tokens(
            key, model_name, pt, ct, "review", instructions_chars=len(extra)
        )
        return {
            "text": text or "(空回复)",
            "model": model_name,
            "prompt_tokens": pt,
            "completion_tokens": ct,
            "cost_cny": cost,
        }

    def refine_now(self, key: str) -> Any:
        """Run the post-turn self-improvement review on demand (``/refine``)."""
        history = self._history_for(key)
        if not history:
            raise ValueError("当前没有对话可复盘")
        ws = self.workspace_for(key)
        outcome = self_review_mod.run_review(
            model=self._bare_model_for(key),
            workspace=ws,
            messages=history,
            extra_roots=[user_skills_dir()],
        )
        review_model = self.model_for(key)
        review_cost = cost_cny(review_model, outcome.prompt_tokens, outcome.completion_tokens)
        total = self._usage.setdefault(key, {"prompt_tokens": 0, "completion_tokens": 0})
        total["prompt_tokens"] += outcome.prompt_tokens
        total["completion_tokens"] += outcome.completion_tokens
        total["total_tokens"] = total["prompt_tokens"] + total["completion_tokens"]
        session_dir = self.session_dir(key)
        try:
            session_dir.mkdir(parents=True, exist_ok=True)
            with (session_dir / "self_review.jsonl").open("a", encoding="utf-8") as fh:
                fh.write(
                    json.dumps(
                        {
                            "ts": round(time.time(), 3),
                            "turn": self._turns.get(key, 0),
                            "trigger": "refine",
                            "changes": [
                                {"op": c.op, "name": c.name, "reason": c.reason}
                                for c in outcome.changes
                            ],
                            "notice": outcome.notice,
                            "error": outcome.error,
                            "prompt_tokens": outcome.prompt_tokens,
                            "completion_tokens": outcome.completion_tokens,
                            "cost_cny": review_cost,
                        },
                        ensure_ascii=False,
                    )
                    + "\n"
                )
        except Exception:  # noqa: BLE001
            log.exception("refine log write failed session=%s", key)
        obs.record(
            "self_review",
            trigger="refine",
            changes=len(outcome.changes),
            notice=outcome.notice,
            error=outcome.error,
            prompt_tokens=outcome.prompt_tokens,
            completion_tokens=outcome.completion_tokens,
            cost_cny=review_cost,
        )
        return outcome

    def _record_aux_tokens(
        self, key: str, model_name: str, pt: int, ct: int, event: str, **fields: Any
    ) -> float:
        total = self._usage.setdefault(key, {"prompt_tokens": 0, "completion_tokens": 0})
        total["prompt_tokens"] += int(pt or 0)
        total["completion_tokens"] += int(ct or 0)
        total["total_tokens"] = total["prompt_tokens"] + total["completion_tokens"]
        cost = cost_cny(model_name, int(pt or 0), int(ct or 0))
        obs.record(
            event,
            prompt_tokens=int(pt or 0),
            completion_tokens=int(ct or 0),
            cost_cny=cost,
            **fields,
        )
        return cost

    def learn_skill(self, key: str, description: str) -> Any:
        """Create/patch a skill from a description (``/learn``)."""
        text = str(description or "").strip()
        if not text:
            raise ValueError("缺少要学习的内容")
        ws = self.workspace_for(key)
        outcome = self_review_mod.learn_from_text(
            model=self._bare_model_for(key),
            workspace=ws,
            description=text,
            extra_roots=[user_skills_dir()],
        )
        model_name = self.model_for(key)
        cost = self._record_aux_tokens(
            key,
            model_name,
            outcome.prompt_tokens,
            outcome.completion_tokens,
            "learn",
            changes=len(outcome.changes),
            error=outcome.error,
        )
        session_dir = self.session_dir(key)
        try:
            session_dir.mkdir(parents=True, exist_ok=True)
            with (session_dir / "self_review.jsonl").open("a", encoding="utf-8") as fh:
                fh.write(
                    json.dumps(
                        {
                            "ts": round(time.time(), 3),
                            "turn": self._turns.get(key, 0),
                            "trigger": "learn",
                            "changes": [
                                {"op": c.op, "name": c.name, "reason": c.reason}
                                for c in outcome.changes
                            ],
                            "notice": outcome.notice,
                            "error": outcome.error,
                            "prompt_tokens": outcome.prompt_tokens,
                            "completion_tokens": outcome.completion_tokens,
                            "cost_cny": cost,
                        },
                        ensure_ascii=False,
                    )
                    + "\n"
                )
        except Exception:  # noqa: BLE001
            log.exception("learn log write failed session=%s", key)
        return outcome

    def plan_task(self, key: str, request: str) -> dict[str, Any]:
        """Write a markdown implementation plan without executing anything (``/plan``)."""
        request = str(request or "").strip()
        if not request:
            raise ValueError("用法：`/plan <任务描述>`")
        from langchain_core.messages import HumanMessage, SystemMessage

        recent: list[str] = []
        for m in self._history_for(key)[-6:]:
            text = self._msg_text(m).strip()
            if text:
                if len(text) > 1200:
                    text = text[:1200] + "…"
                recent.append(f"[{self._msg_role(m)}] {text}")
        prompt = (
            "Write a concise markdown implementation plan for this request, using the "
            "conversation context when relevant. Do NOT execute anything or call tools. "
            "Output only the plan markdown (goal, steps, files, verification/risks).\n\n"
            "## Conversation context\n"
            + ("\n\n".join(recent) if recent else "(none)")
            + "\n\n## Request\n"
            + request
        )
        model_name = self.model_for(key)
        started = time.time()
        response = self._bare_model_for(key).invoke(
            [
                SystemMessage(content="You write implementation plans only; no tool use."),
                HumanMessage(content=prompt),
            ]
        )
        plan = str(getattr(response, "content", "") or "").strip()
        usage = getattr(response, "usage_metadata", None) or {}
        pt = int(usage.get("input_tokens") or 0)
        ct = int(usage.get("output_tokens") or 0)
        cost = self._record_aux_tokens(key, model_name, pt, ct, "plan", elapsed_s=round(time.time() - started, 2))
        ws = self.workspace_for(key)
        outdir = ws / ".agent3" / "plans"
        outdir.mkdir(parents=True, exist_ok=True)
        path = outdir / f"plan-{time.strftime('%Y%m%d-%H%M%S')}.md"
        store.atomic_write_text(
            path,
            f"# Plan: {request[:120]}\n\n_Generated {time.strftime('%Y-%m-%d %H:%M:%S')}_\n\n{plan}\n",
        )
        try:
            path.chmod(0o600)
        except OSError:
            pass
        obs.record("plan_saved", session=key, chars=len(plan))
        return {"path": str(path), "plan": plan, "prompt_tokens": pt, "completion_tokens": ct, "cost_cny": cost}

    def generate_blueprint(self, key: str, request: str) -> dict[str, Any]:
        """``/blueprint``: multi-step automation blueprint (markdown, no execution)."""
        request = str(request or "").strip()
        if not request:
            raise ValueError("用法：`/blueprint <自动化任务描述>`")
        from langchain_core.messages import HumanMessage, SystemMessage

        recent: list[str] = []
        for m in self._history_for(key)[-6:]:
            text = self._msg_text(m).strip()
            if text:
                if len(text) > 1000:
                    text = text[:1000] + "…"
                recent.append(f"[{self._msg_role(m)}] {text}")
        prompt = (
            "Write a concise markdown **automation blueprint** for the request below. "
            "Do NOT execute anything or call tools. Include: Goal, Trigger (manual/cron/event), "
            "Inputs, Steps (numbered), Tools/Skills needed, Validation/checks, Failure handling, "
            "and Risks. Output only the blueprint markdown.\n\n"
            "## Conversation context\n"
            + ("\n\n".join(recent) if recent else "(none)")
            + "\n\n## Request\n"
            + request
        )
        model_name = self.model_for(key)
        started = time.time()
        response = self._bare_model_for(key).invoke(
            [
                SystemMessage(content="You write automation blueprints only; no tool use."),
                HumanMessage(content=prompt),
            ]
        )
        text = str(getattr(response, "content", "") or "").strip()
        usage = getattr(response, "usage_metadata", None) or {}
        pt = int(usage.get("input_tokens") or 0)
        ct = int(usage.get("output_tokens") or 0)
        cost = self._record_aux_tokens(
            key, model_name, pt, ct, "blueprint", elapsed_s=round(time.time() - started, 2)
        )
        outdir = self.workspace_for(key) / ".agent3" / "blueprints"
        outdir.mkdir(parents=True, exist_ok=True)
        path = outdir / f"blueprint-{time.strftime('%Y%m%d-%H%M%S')}.md"
        store.atomic_write_text(
            path,
            f"# Blueprint: {request[:120]}\n\n_Generated {time.strftime('%Y-%m-%d %H:%M:%S')}_\n\n{text}\n",
        )
        try:
            path.chmod(0o600)
        except OSError:
            pass
        obs.record("blueprint_saved", session=key, chars=len(text))
        return {"path": str(path), "blueprint": text, "prompt_tokens": pt, "completion_tokens": ct, "cost_cny": cost}

    def curator_status(self, key: str) -> dict[str, Any]:
        """``/curator status``: workspace + user-library skill inventory (read-only)."""
        from . import skills as skills_mod

        ws = self.workspace_for(key)
        roots = [("workspace", ws / "skills"), ("user", user_skills_dir())]
        items: list[dict[str, Any]] = []
        for source, root in roots:
            if not root.is_dir():
                continue
            for info in skills_mod.iter_skills(root):
                items.append({"name": info.name, "source": source, "description": info.description[:80]})
        # last self-review event (audit file), if any
        last_review = ""
        audit = self.session_dir(key) / "self_review.jsonl"
        if audit.is_file():
            try:
                lines = audit.read_text(encoding="utf-8").strip().splitlines()
                if lines:
                    doc = json.loads(lines[-1])
                    last_review = time.strftime("%m-%d %H:%M", time.localtime(float(doc.get("ts") or 0)))
            except Exception:  # noqa: BLE001
                pass
        return {
            "skills": items,
            "count": len(items),
            "workspace_count": sum(1 for x in items if x["source"] == "workspace"),
            "user_count": sum(1 for x in items if x["source"] == "user"),
            "last_review": last_review,
        }

    def _maybe_compact(self, key: str, history: list[Any]) -> list[Any]:
        """Fold an oversized history into a summary (best effort — never fails the turn).

        Without this the whole session history is re-sent every turn: the QQ session reached
        429 messages / 672 k characters, so a 4-character question cost ~352 k prompt tokens.
        """
        if not history or not compaction.should_compact(history):
            return history
        before = compaction.history_chars(history)
        try:
            compacted, info = compaction.compact_history(history, self._bare_model_for(key))
        except Exception:  # noqa: BLE001  (compaction is optional; the turn still has to run)
            log.exception("context compaction failed session=%s", key)
            obs.record("compact", ok=False, chars_before=before)
            return history
        if info is None:
            return history
        session_dir = self.session_dir(key)
        try:
            session_dir.mkdir(parents=True, exist_ok=True)
            store.archive_messages(session_dir, history)  # nothing is thrown away
            store.rewrite_messages(session_dir, compacted)
        except Exception:  # noqa: BLE001  (disk write must not fail the reply)
            log.exception("compaction persistence failed session=%s", key)
        obs.record("compact", ok=True, **info)
        trace.record_span("compact", "compact", status="ok", **info)
        log.info("compacted session=%s %s", key, info)
        return compacted

    def _recover_turn(
        self, key: str, history: list[Any], exc: BaseException
    ) -> dict[str, Any] | None:
        """Hermes-style graceful wrap-up when langgraph's tick limit is hit.

        ``GraphRecursionError`` throws the partial turn away, so make one tool-less call
        asking for a summary and hand back a result shaped like ``agent.invoke``'s.
        Returns ``None`` for any other failure (the caller falls back / records it).
        """
        if type(exc).__name__ != "GraphRecursionError":
            return None
        log.warning("turn hit the langgraph recursion limit session=%s — requesting a summary", key)
        obs.record("budget_exhausted", error_type="GraphRecursionError", limit=self.recursion_limit)
        from langchain_core.messages import HumanMessage

        messages: list[Any] = [*_normalise_history(history), HumanMessage(content=WRAPUP_NUDGE)]
        try:
            recover_model = self.model_for(key)
            with trace.span("llm", recover_model, purpose="recover_wrapup") as sp:
                response = self._bare_model_for(key).invoke(messages)
                usage = getattr(response, "usage_metadata", None) or {}
                pt = int(usage.get("input_tokens") or 0)
                ct = int(usage.get("output_tokens") or 0)
                sp.fields.update(
                    {
                        "prompt_tokens": pt,
                        "completion_tokens": ct,
                        "cost_cny": cost_cny(recover_model, pt, ct),
                    }
                )
        except Exception:  # noqa: BLE001  (a failed wrap-up falls back to the failure notice)
            log.exception("wrap-up call failed session=%s", key)
            return None
        if not str(getattr(response, "content", "") or "").strip():
            return None
        return {"messages": [*messages[:-1], response]}

    def _note_breaker_failure(self, err: str) -> None:
        """Feed one failed turn to the circuit breaker (auto-pauses the gateway)."""
        try:
            from . import switch

            st = switch.note_failure(err)
            if st.paused and st.by == "breaker":
                log.warning("circuit breaker tripped: %s", st.reason)
        except Exception:  # noqa: BLE001  (breaker bookkeeping must not mask the failure)
            log.exception("breaker bookkeeping failed")

    def _record_failure(
        self,
        key: str,
        ws: Path,
        text: str,
        history: list[Any],
        exc: BaseException,
        started: float,
        notice: str | None = None,
    ) -> str:
        """Persist a failed turn (user message + error notice) and return the notice."""
        from langchain_core.messages import AIMessage

        err = f"{type(exc).__name__}: {exc}"
        answer = notice or f"⚠️ 本回合失败：{err[:600]}"
        messages = _normalise_history(history) + [AIMessage(content=answer)]
        budget = self._budgets.get(key)
        turn_usage = (
            budget.usage()
            if budget is not None
            else {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0}
        )
        self.histories[key] = messages
        self._turns[key] = self._turns.get(key, 0) + 1
        turn = self._turns[key]
        total = dict(self._usage.get(key) or {"prompt_tokens": 0, "completion_tokens": 0})
        total.setdefault(
            "total_tokens", total.get("prompt_tokens", 0) + total.get("completion_tokens", 0)
        )
        total["prompt_tokens"] = total.get("prompt_tokens", 0) + turn_usage.get("prompt_tokens", 0)
        total["completion_tokens"] = total.get("completion_tokens", 0) + turn_usage.get(
            "completion_tokens", 0
        )
        total["total_tokens"] = total["prompt_tokens"] + total["completion_tokens"]
        self._usage[key] = total
        session_dir = self.session_dir(key)
        session_dir.mkdir(parents=True, exist_ok=True)
        store.append_transcript(session_dir, turn, text, answer)
        try:
            store.append_messages(session_dir, messages[-2:])
        except Exception:  # noqa: BLE001
            log.exception("messages persistence failed session=%s", key)
        fail_model = self.model_for(key)
        store.save_session_meta(
            session_dir,
            {
                "session": key,
                "model": fail_model,
                "turns": turn,
                "usage": total,
                "cost_cny": cost_cny(
                    fail_model, total.get("prompt_tokens", 0), total.get("completion_tokens", 0)
                ),
                "security": self.security,
                "updated_at": time.time(),
            },
        )
        elapsed = round(time.time() - started, 2)
        fail_cost = cost_cny(
            fail_model, turn_usage.get("prompt_tokens", 0), turn_usage.get("completion_tokens", 0)
        )
        log.error("turn failed session=%s after %.2fs: %s", key, elapsed, err[:300])
        self._note_breaker_failure(err)
        obs.record(
            "turn_error",
            turn=turn,
            error_type=type(exc).__name__,
            error=err[:500],
            elapsed_s=elapsed,
            prompt_tokens=turn_usage.get("prompt_tokens", 0),
            completion_tokens=turn_usage.get("completion_tokens", 0),
            cost_cny=fail_cost,
        )
        trace.record_span(
            "turn",
            fail_model,
            turn=turn,
            duration_ms=round(elapsed * 1000),
            prompt_tokens=turn_usage.get("prompt_tokens", 0),
            completion_tokens=turn_usage.get("completion_tokens", 0),
            cost_cny=fail_cost,
            status="error",
            error=err[:300],
        )
        manifest = ledger.build_manifest(
            session=key,
            turn=turn,
            model=fail_model,
            provider=provider_for_model(fail_model),
            security=self.security,
            workspace=ws,
            prompt=text,
            usage=turn_usage,
            cost_cny=fail_cost,
            elapsed_s=elapsed,
            tool_calls=0,
            messages=2,
            model_calls=0,
            memory_bank=self.memory_bank,
            harness_sha=self._prompts.get(key),
            error=err,
        )
        ledger.write_manifest(session_dir, manifest)
        ledger.record(self.output_dir, manifest)
        return answer

    def _maybe_self_review(
        self, key: str, ws: Path, turn: int, messages: list[Any]
    ) -> Any:
        """Run the opt-in post-turn review; never lets a review failure break the turn."""
        from .self_review import ReviewOutcome

        if not self.self_review:
            return ReviewOutcome()
        try:
            outcome = self_review_mod.run_review(
                model=self._bare_model_for(key),
                workspace=ws,
                messages=messages,
                extra_roots=[user_skills_dir()],
            )
        except Exception as exc:  # noqa: BLE001
            log.warning("self-review wrapper failed session=%s: %s", key, type(exc).__name__)
            return ReviewOutcome(error=type(exc).__name__)
        review_model = self.model_for(key)
        review_cost = cost_cny(
            review_model, outcome.prompt_tokens, outcome.completion_tokens
        )
        try:
            session_dir = self.session_dir(key)
            session_dir.mkdir(parents=True, exist_ok=True)
            with (session_dir / "self_review.jsonl").open("a", encoding="utf-8") as fh:
                fh.write(
                    json.dumps(
                        {
                            "ts": round(time.time(), 3),
                            "turn": turn,
                            "changes": [
                                {"op": c.op, "name": c.name, "reason": c.reason}
                                for c in outcome.changes
                            ],
                            "notice": outcome.notice,
                            "error": outcome.error,
                            "prompt_tokens": outcome.prompt_tokens,
                            "completion_tokens": outcome.completion_tokens,
                            "cost_cny": review_cost,
                        },
                        ensure_ascii=False,
                    )
                    + "\n"
                )
        except Exception:  # noqa: BLE001
            log.exception("self-review log write failed session=%s", key)
        obs.record(
            "self_review",
            turn=turn,
            changes=len(outcome.changes),
            notice=outcome.notice,
            error=outcome.error,
            prompt_tokens=outcome.prompt_tokens,
            completion_tokens=outcome.completion_tokens,
            cost_cny=review_cost,
        )
        trace.record_span(
            "self_review",
            review_model,
            turn=turn,
            duration_ms=0,
            prompt_tokens=outcome.prompt_tokens,
            completion_tokens=outcome.completion_tokens,
            cost_cny=review_cost,
            status="error" if outcome.error else "ok",
            changes=len(outcome.changes),
        )
        log.info(
            "self-review session=%s turn=%s changes=%s%s",
            key,
            turn,
            len(outcome.changes),
            f" error={outcome.error}" if outcome.error else "",
        )
        return outcome

    def _agent_for(self, key: str, ws: Path, sub: Any, text: str) -> Any:
        """Return the live agent, rebuilding it when the harness tree changed."""
        agent = self._agents.get(key)
        snapshot = fingerprint_tree(ws)
        if agent is None:
            memory_context = None
            if self.memory_bank:
                from ..tools.memory import recall_text

                try:
                    memory_context = recall_text(text, bank_id=self.memory_bank, max_tokens=768)
                except Exception:  # noqa: BLE001
                    memory_context = None
            self._mem_ctx[key] = memory_context
            agent = sub.build(ws, memory_context=memory_context, extra_tools=self._extra_tools(key))
            self._agents[key] = agent
            self._prompts[key] = snapshot
        elif self._prompts.get(key) != snapshot:
            log.info("harness changed session=%s — rebuilding agent", key)
            agent = sub.build(
                ws, memory_context=self._mem_ctx.get(key), extra_tools=self._extra_tools(key)
            )
            self._agents[key] = agent
            self._prompts[key] = snapshot
        self._budgets[key] = getattr(sub, "last_budget", None)
        self._guards[key] = getattr(sub, "last_guard", None)
        return agent

    # -- voice reply mode (/voice) ---------------------------------------------
    _VOICE_MODES = ("off", "voice_only", "all")

    def voice_mode(self, key: str) -> str:
        """Whether replies also get a TTS audio note: off | voice_only | all."""
        path = self.session_dir(key) / "voice.txt"
        try:
            raw = path.read_text(encoding="utf-8").strip().lower()
        except OSError:
            raw = ""
        return raw if raw in self._VOICE_MODES else "off"

    def set_voice_mode(self, key: str, mode: str) -> str:
        cleaned = str(mode or "").strip().lower()
        aliases = {
            "off": "off", "disable": "off", "关": "off", "关闭": "off",
            "on": "voice_only", "enable": "voice_only", "开": "voice_only", "开启": "voice_only",
            "voice_only": "voice_only", "voice": "voice_only",
            "tts": "all", "all": "all", "both": "all", "语音+文字": "all",
        }
        if cleaned not in aliases:
            raise ValueError("模式只支持 on / off / tts / status")
        value = aliases[cleaned]
        path = self.session_dir(key) / "voice.txt"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(value + "\n", encoding="utf-8")
        try:
            path.chmod(0o600)
        except OSError:
            pass
        return value

    # -- session branches (/branch) --------------------------------------------
    _BRANCH_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,31}$")

    def _branches_root(self, key: str) -> Path:
        return self.session_dir(key) / "branches"

    def _branch_path(self, key: str, name: str) -> Path:
        name = str(name or "").strip()
        if not self._BRANCH_NAME_RE.match(name):
            raise ValueError("分支名只能用字母/数字/-/_（1-32 字符）")
        return self._branches_root(key) / f"{name}.json"

    def _branch_history(self, key: str) -> list[Any]:
        history = self.histories.get(key)
        if history is None:
            history = self.load_history(key)
        return list(history or [])

    def save_branch(self, key: str, name: str = "") -> dict[str, Any]:
        """Snapshot the current conversation under a branch name (``/branch [name]``)."""
        from langchain_core.messages import messages_to_dict

        history = self._branch_history(key)
        if not history:
            raise ValueError("当前对话为空，没有可保存的分支")
        root = self._branches_root(key)
        name = str(name or "").strip()
        if not name:
            i = 1
            while (root / f"branch-{i}.json").exists():
                i += 1
            name = f"branch-{i}"
        path = self._branch_path(key, name)
        usage = dict(self._usage.get(key) or {})
        snapshot = {
            "v": 1,
            "name": name,
            "ts": time.time(),
            "turns": int(self._turns.get(key) or len(history) // 2),
            "usage": usage,
            "messages": messages_to_dict(history),
        }
        from . import guard

        path.parent.mkdir(parents=True, exist_ok=True)
        store.atomic_write_json(path, guard.scrub_value(snapshot, pii=False))
        try:
            path.chmod(0o600)
        except OSError:
            pass
        obs.record("branch_save", name=name, messages=len(history), turns=snapshot["turns"])
        return {
            "name": name,
            "messages": len(history),
            "turns": snapshot["turns"],
            "path": str(path),
        }

    def list_branches(self, key: str) -> list[dict[str, Any]]:
        root = self._branches_root(key)
        if not root.is_dir():
            return []
        out: list[dict[str, Any]] = []
        for path in sorted(root.glob("*.json")):
            try:
                doc = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            if not isinstance(doc, dict):
                continue
            msgs = doc.get("messages")
            out.append(
                {
                    "name": str(doc.get("name") or path.stem),
                    "messages": len(msgs) if isinstance(msgs, list) else 0,
                    "turns": int(doc.get("turns") or 0),
                    "ts": float(doc.get("ts") or 0),
                }
            )
        out.sort(key=lambda b: b["ts"])
        return out

    def use_branch(self, key: str, name: str) -> dict[str, Any]:
        """Replace the current conversation with a saved branch snapshot (``/branch use``)."""
        from langchain_core.messages import messages_from_dict

        path = self._branch_path(key, name)
        if not path.is_file():
            raise ValueError(f"没有分支 {name!r}（用 /branch list 查看）")
        try:
            doc = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise ValueError(f"分支 {name!r} 无法读取：{exc}") from exc
        raw = doc.get("messages") if isinstance(doc, dict) else None
        if not isinstance(raw, list):
            raise ValueError(f"分支 {name!r} 内容损坏")
        messages = messages_from_dict(raw)
        session_dir = self.session_dir(key)
        current = self._branch_history(key)
        if current:
            store.archive_messages(session_dir, current)
        store.rewrite_messages(session_dir, messages)
        self.histories[key] = messages
        turns = int(doc.get("turns") or len(messages) // 2)
        self._turns[key] = turns
        if isinstance(doc.get("usage"), dict):
            self._usage[key] = dict(doc["usage"])
        self.steering_for(key).clear()
        obs.record("branch_use", name=name, messages=len(messages), turns=turns)
        return {"name": name, "messages": len(messages), "turns": turns}

    def delete_branch(self, key: str, name: str) -> bool:
        path = self._branch_path(key, name)
        if not path.is_file():
            raise ValueError(f"没有分支 {name!r}")
        path.unlink()
        obs.record("branch_delete", name=name)
        return True

    # -- /init: generate AGENTS.md from a workspace scan ------------------------
    def init_agents_md(self, key: str, notes: str = "") -> dict[str, Any]:
        """``/init``: model-generated AGENTS.md describing this session workspace."""
        from langchain_core.messages import HumanMessage, SystemMessage

        from . import guard

        ws = self.workspace_for(key)
        files: list[str] = []
        for path in sorted(ws.rglob("*")):
            rel = path.relative_to(ws)
            if any(part.startswith(".") or part == "__pycache__" for part in rel.parts):
                continue
            if path.is_file():
                files.append(f"{rel} ({path.stat().st_size}B)")
            if len(files) >= 120:
                break
        existing = ""
        target = ws / "AGENTS.md"
        if target.is_file():
            try:
                existing = guard.redact_secrets(target.read_text(encoding="utf-8"))[:4000]
            except OSError:
                existing = ""
        extra = str(notes or "").strip()
        prompt = (
            "Workspace files:\n"
            + ("\n".join(f"- {f}" for f in files) or "(empty)")
            + ("\n\nExisting AGENTS.md (update it, keep what is still true):\n" + existing if existing else "")
            + ("\n\nUser notes:\n" + extra if extra else "")
            + "\n\nWrite a concise AGENTS.md (markdown, max ~2000 words) describing this project: "
            "purpose, layout, conventions, commands/gates, and pitfalls. Output only the file content, "
            "no code fences and no commentary."
        )
        response = self._bare_model_for(key).invoke(
            [
                SystemMessage(
                    content=(
                        "You generate AGENTS.md project instructions for an agent workspace. "
                        "Only state what is evidenced by the listed files/notes; do not invent commands."
                    )
                ),
                HumanMessage(content=prompt),
            ]
        )
        text = str(getattr(response, "content", "") or "").strip()
        if text.startswith("```"):
            text = text.strip("`").split("\n", 1)[-1].rsplit("```", 1)[0].strip()
        text = guard.redact_secrets(text)[:12000]
        if not text:
            raise ValueError("模型没有返回 AGENTS.md 内容")
        target.write_text(text + "\n", encoding="utf-8")
        try:
            target.chmod(0o600)
        except OSError:
            pass
        usage = getattr(response, "usage_metadata", None) or {}
        pt = int(usage.get("input_tokens") or 0)
        ct = int(usage.get("output_tokens") or 0)
        cost = self._record_aux_tokens(key, self.model_for(key), pt, ct, "init", bytes=len(text))
        return {
            "path": str(target),
            "text": text,
            "prompt_tokens": pt,
            "completion_tokens": ct,
            "cost_cny": cost,
        }

    # -- /personality: per-session personality overlay -------------------------
    def personality_text(self, key: str) -> str:
        path = self.workspace_for(key) / "PERSONALITY.md"
        try:
            return path.read_text(encoding="utf-8").strip() if path.is_file() else ""
        except OSError:
            return ""

    def list_personalities(self, key: str) -> list[dict[str, Any]]:
        dirs = [self.workspace_for(key) / "personalities"]
        if self.self_dir is not None:
            dirs.append(self.self_dir / "personalities")
        dirs.append(Path.home() / ".agent3" / "personalities")
        found: dict[str, Path] = {}
        for d in dirs:
            if not d.is_dir():
                continue
            for p in sorted(d.glob("*.md")):
                if p.is_file() and p.stem not in found:
                    found[p.stem] = p
        out: list[dict[str, Any]] = []
        for name, p in sorted(found.items()):
            try:
                preview = " ".join(p.read_text(encoding="utf-8").split())[:80]
            except OSError:
                preview = ""
            out.append({"name": name, "preview": preview, "path": str(p)})
        return out

    def set_personality(self, key: str, value: str) -> dict[str, Any]:
        raw = str(value or "").strip()
        if not raw:
            raise ValueError("用法：/personality <名字|文本> 或 /personality none")
        if raw.lower() in ("none", "clear", "reset", "无", "默认", "清除"):
            path = self.workspace_for(key) / "PERSONALITY.md"
            removed = path.is_file()
            if removed:
                path.unlink()
            obs.record("personality", action="clear", removed=removed)
            return {"name": "none", "text": "", "removed": removed}
        path = self.workspace_for(key) / "PERSONALITY.md"
        # preset name wins over literal text when a matching preset exists
        presets = {p["name"]: p["path"] for p in self.list_personalities(key)}
        if raw in presets and len(raw) <= 64:
            try:
                text = Path(presets[raw]).read_text(encoding="utf-8").strip()
            except OSError as exc:
                raise ValueError(f"读取人格预设失败：{exc}") from exc
            name = raw
        else:
            text = raw
            name = "custom"
        if not text:
            raise ValueError("人格内容为空")
        if len(text) > 3000:
            raise ValueError("人格内容过长（最多 3000 字）")
        from . import guard

        text = guard.redact_secrets(text)
        path.write_text(text + "\n", encoding="utf-8")
        try:
            path.chmod(0o600)
        except OSError:
            pass
        # force the next turn to rebuild the agent so the new identity block is used
        self._agents.pop(key, None)
        self._prompts.pop(key, None)
        obs.record("personality", action="set", name=name, chars=len(text))
        return {"name": name, "text": text, "removed": False}

    # -- /discard: drop the last interrupted-turn transcript row ---------------
    def discard_last_interrupted(self, key: str) -> dict[str, Any]:
        """Remove the most recent interrupted-turn notice row from transcript.jsonl."""
        session_dir = self.session_dir(key)
        path = session_dir / store.TRANSCRIPT_FILE
        rows = store.read_jsonl(path)
        if not rows:
            return {"discarded": False, "reason": "empty"}
        idx = None
        for i in range(len(rows) - 1, -1, -1):
            row = rows[i]
            if isinstance(row, dict) and str(row.get("assistant") or "") == INTERRUPTED_TURN_NOTICE:
                idx = i
                break
        if idx is None:
            return {"discarded": False, "reason": "no_interrupted"}
        row = rows.pop(idx)
        store.atomic_write_text(
            path,
            "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows if isinstance(r, dict)),
        )
        obs.record("discard_interrupted", turn=int(row.get("turn") or 0))
        return {"discarded": True, "turn": int(row.get("turn") or 0), "remaining": len(rows)}

    # -- conversation recall (/resume) -----------------------------------------
    @staticmethod
    def _archive_rows(key: str, session_dir: Path) -> list[dict[str, Any]]:
        rows = store.read_jsonl(session_dir / store.ARCHIVE_FILE)
        return [r for r in rows if isinstance(r, dict)]

    def list_archives(self, key: str) -> list[dict[str, Any]]:
        """Archived conversation snapshots from ``messages.archive.jsonl`` (``/resume``)."""
        from langchain_core.messages import messages_from_dict

        session_dir = self.session_dir(key)
        out: list[dict[str, Any]] = []
        for idx, row in enumerate(self._archive_rows(key, session_dir), 1):
            raw = row.get("messages")
            if not isinstance(raw, list) or not raw:
                continue
            try:
                parsed = messages_from_dict(raw)
            except Exception:  # noqa: BLE001
                continue
            preview = ""
            for m in parsed:
                if self._msg_role(m) == "user":
                    preview = " ".join(self._msg_text(m).split())[:80]
                    if preview:
                        break
            out.append(
                {
                    "index": idx,
                    "messages": len(parsed),
                    "turns": len(parsed) // 2,
                    "ts": float(row.get("ts") or 0),
                    "preview": preview,
                }
            )
        return out

    def resume_archive(self, key: str, index: int) -> dict[str, Any]:
        """Replace current history with one archived conversation snapshot (``/resume #N``)."""
        from langchain_core.messages import messages_from_dict

        session_dir = self.session_dir(key)
        rows = self._archive_rows(key, session_dir)
        if index < 1 or index > len(rows):
            raise ValueError(f"没有归档 #{index}（用 /resume 查看可召回的会话）")
        raw = rows[index - 1].get("messages")
        if not isinstance(raw, list) or not raw:
            raise ValueError(f"归档 #{index} 是空的")
        try:
            messages = messages_from_dict(raw)
        except Exception as exc:  # noqa: BLE001
            raise ValueError(f"归档 #{index} 无法读取：{exc}") from exc
        current = self._branch_history(key)
        if current:
            store.archive_messages(session_dir, current)
        store.rewrite_messages(session_dir, messages)
        self.histories[key] = messages
        self._turns[key] = len(messages) // 2
        self.steering_for(key).clear()
        obs.record("resume_archive", index=index, messages=len(messages))
        return {"kind": "archive", "name": f"#{index}", "messages": len(messages), "turns": len(messages) // 2}

    def search_conversations(self, key: str, query: str) -> list[dict[str, Any]]:
        """Case-insensitive substring search over branch snapshots and archived conversations."""
        from langchain_core.messages import messages_from_dict

        q = str(query or "").strip().lower()
        if not q:
            return []
        hits: list[dict[str, Any]] = []
        session_dir = self.session_dir(key)
        for b in self.list_branches(key):
            path = self._branches_root(key) / f"{b['name']}.json"
            hay = b["name"].lower()
            try:
                doc = json.loads(path.read_text(encoding="utf-8"))
                msgs = messages_from_dict(doc.get("messages") or [])
                hay += " " + " ".join(self._msg_text(m) for m in msgs).lower()
            except Exception:  # noqa: BLE001
                pass
            if q in hay:
                hits.append({"kind": "branch", "name": b["name"], "messages": b["messages"], "turns": b["turns"], "preview": ""})
        for a in self.list_archives(key):
            row = self._archive_rows(key, session_dir)[a["index"] - 1]
            try:
                msgs = messages_from_dict(row.get("messages") or [])
                hay = " ".join(self._msg_text(m) for m in msgs).lower()
            except Exception:  # noqa: BLE001
                hay = ""
            if q in hay or q in a.get("preview", "").lower():
                hits.append({"kind": "archive", "name": f"#{a['index']}", "messages": a["messages"], "turns": a["turns"], "preview": a["preview"]})
        return hits[:20]

    def resume_conversation(self, key: str, target: str) -> dict[str, Any]:
        """Switch current conversation to a branch name or archive ``#N`` (``/resume``)."""
        raw = str(target or "").strip()
        if not raw:
            raise ValueError("用法：/resume <分支名|#归档序号>")
        if raw.startswith("#") or raw.isdigit():
            idx_raw = raw.lstrip("#")
            if not idx_raw.isdigit():
                raise ValueError(f"无法识别的会话 {raw!r}")
            return self.resume_archive(key, int(idx_raw))
        try:
            res = self.use_branch(key, raw)
        except ValueError as exc:
            raise ValueError(f"没有找到会话 {raw!r}（用 /resume 查看可召回的会话）") from exc
        return {"kind": "branch", **res}

    def reload_skills(self, key: str) -> dict[str, Any]:
        """Re-read the skill list for one session (``/reload skills``).

        Re-overlays missing files from the user library (agent edits are kept), drops the
        cached agent/prompt snapshot so the next turn rebuilds the skills middleware, and
        reports the skill names now visible in the workspace.
        """
        from . import skills as skills_mod

        ws = self.workspace_for(key)
        before = self._prompts.get(key)
        self._agents.pop(key, None)
        self._prompts.pop(key, None)
        names: list[str] = []
        errors: list[str] = []
        skills_root = ws / "skills"
        if skills_root.is_dir():
            try:
                names = [s.name for s in skills_mod.iter_skills(skills_root)]
            except Exception as exc:  # noqa: BLE001
                errors.append(f"{type(exc).__name__}: {exc}")
        return {
            "session": key,
            "skills": names,
            "count": len(names),
            "rebuilt": before is not None,
            "errors": errors,
        }

    # -- one turn ---------------------------------------------------------------
    def footer_enabled(self, key: str) -> bool:
        """Whether this session wants the runtime-metadata footer on replies."""
        path = self.session_dir(key) / "footer.txt"
        try:
            return path.read_text(encoding="utf-8").strip().lower() == "on"
        except OSError:
            return False

    def set_footer(self, key: str, enabled: bool) -> None:
        path = self.session_dir(key) / "footer.txt"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("on\n" if enabled else "off\n", encoding="utf-8")
        try:
            path.chmod(0o600)
        except OSError:
            pass

    def run_turn(self, key: str, text: str) -> str:
        """Run one turn for ``key`` (serialised per session)."""
        lock = self.lock_for(key)
        waited = not lock.acquire(blocking=False)
        if waited:
            log.info("session busy session=%s — waiting for the previous turn", key)
            lock.acquire()
        with self._live_guard:
            self._active_turns.add(key)
        token = obs.set_session_dir(self.session_dir(key))
        trace_token = trace.set_dir(self.session_dir(key))
        try:
            return self._run_turn_locked(key, text)
        finally:
            steering = self.steering_for(key)
            pending = steering.pending_count()
            if pending:
                log.warning("dropping %d unconsumed steering message(s) session=%s", pending, key)
            steering.clear()
            with self._live_guard:
                self._active_turns.discard(key)
            obs.reset(token)
            trace.reset(trace_token)
            lock.release()

    def _continue_with_steering(
        self, key: str, agent: Any, result: dict[str, Any]
    ) -> dict[str, Any]:
        """Re-invoke when a steering correction arrived too late for the last model call.

        Middleware drains corrections at model-call boundaries; anything left in the queue
        after ``invoke`` returns arrived while the final response was being produced.  It
        must not be silently dropped (the user was already told "已重定向"), so append it as
        a user message and let the agent answer once more.
        """
        from langchain_core.messages import HumanMessage

        steering = self.steering_for(key)
        for _ in range(5):
            pending = steering.take_pending()
            if not pending:
                break
            from .steering import steering_message_text

            msgs = list(result.get("messages", [])) + [
                HumanMessage(content=steering_message_text(pending))
            ]
            obs.record("steering", applied=len(pending), mode="followup")
            log.info("steering follow-up session=%s corrections=%d", key, len(pending))
            try:
                result = agent.invoke({"messages": msgs}, {"recursion_limit": self.recursion_limit})
            except Exception:  # noqa: BLE001  (keep the previous result rather than lose the turn)
                log.exception("steering follow-up invoke failed session=%s", key)
                break
        return result

    def _run_turn_locked(self, key: str, text: str) -> str:
        """Run the turn body with a write-ahead marker so a crash is visible at boot."""
        session_dir = self.session_dir(key)
        session_dir.mkdir(parents=True, exist_ok=True)
        # turn number: the in-memory counter may still be empty right after a restart, so
        # fall back to the persisted session.json before assuming "1" (the marker lands in
        # the transcript of a crashed turn — a wrong number would look like a rewrite)
        done = self._turns.get(key)
        if done is None:
            done = int((store.load_session_meta(session_dir) or {}).get("turns") or 0)
        store.write_inflight(
            session_dir,
            {
                "session": key,
                "turn": done + 1,
                "user": text,
                "model": self.model_for(key),
                "ts": round(time.time(), 3),
            },
        )
        try:
            return self._exec_turn(key, text)
        finally:
            store.clear_inflight(session_dir)

    def recover_interrupted(self) -> list[dict[str, Any]]:
        """Turn leftover ``inflight.json`` markers (crashed turns) into transcript rows.

        Called once at boot.  A turn killed by ``kill -9`` / OOM / a hard restart never
        reached its transcript write, so the user message would vanish silently; here we
        append an explicit "interrupted" row and hand the records back so the gateway can
        tell those chats what happened.  Returns ``[{session, turn, user, ts}]``.
        """
        sessions = self.output_dir / "sessions"
        if not sessions.is_dir():
            return []
        from ..infra import store as _store

        recovered: list[dict[str, Any]] = []
        for d in sorted(sessions.iterdir()):
            if not d.is_dir():
                continue
            rec = _store.read_inflight(d)
            if not rec:
                continue
            key = str(
                rec.get("session") or (_store.load_session_meta(d) or {}).get("session") or d.name
            )
            turn = int(rec.get("turn") or 0)
            user = str(rec.get("user") or "")
            try:
                _store.append_transcript(d, turn, user, INTERRUPTED_TURN_NOTICE)
            except Exception:  # noqa: BLE001  (recovery must never block boot)
                log.exception("interrupted-turn transcript write failed dir=%s", d)
            _store.clear_inflight(d)
            recovered.append({"session": key, "turn": turn, "user": user, "ts": rec.get("ts")})
            log.warning("recovered interrupted turn session=%s turn=%s", key, turn)
        return recovered

    def _exec_turn(self, key: str, text: str) -> str:
        started = time.time()
        ws = self.workspace_for(key)
        sub = self.substrate_for(key)
        agent = self._agent_for(key, ws, sub, text)

        history = self.histories.get(key)
        if history is None:
            history = self.load_history(key)
            if history:
                self._turns.setdefault(key, len(history) // 2)
                log.info("restored history session=%s messages=%d", key, len(history))
        history = self._maybe_compact(key, history)
        from .hooks import dispatch as _dispatch_hooks

        hook_pre = _dispatch_hooks("UserPromptSubmit", {"prompt": text}, ws)
        if hook_pre.blocked:
            obs.record("hook", event="UserPromptSubmit", blocked=True, reason=hook_pre.reason)
            return f"Blocked by hook (UserPromptSubmit): {hook_pre.reason}"
        hook_note = hook_pre.text()
        notes: list[str] = []
        if hook_note:
            notes.append(f"[hook context] {hook_note}")
        goal_note = self.goal_context(key)
        if goal_note:
            notes.append(goal_note)
        prompt_text = "\n\n".join([*notes, text]) if notes else text
        prior_len = len(history)
        history = history + [{"role": "user", "content": prompt_text}]
        active_model = self.model_for(key)
        model_used = active_model
        self._reset_budget(key)
        from .progress import turn_timeout_seconds

        timeout = turn_timeout_seconds()
        self.progress_for(key).reset(
            int(getattr(self._budgets.get(key), "max_turns", 0) or 0), timeout
        )
        try:
            result = agent.invoke({"messages": history}, {"recursion_limit": self.recursion_limit})
        except Exception as exc:  # noqa: BLE001  (fallback or a recorded failure — never crash the caller)
            if type(exc).__name__ == "TurnAborted":
                log.warning("turn aborted by the kill switch session=%s", key)
                obs.record("turn_aborted")
                return self._record_failure(
                    key, ws, text, history, exc, started, notice=ABORTED_TURN_NOTICE
                )
            if type(exc).__name__ == "TurnTimeout":
                log.warning("turn watchdog fired session=%s timeout=%ss", key, timeout)
                obs.record("turn_timeout", timeout=timeout)
                minutes = max(1, int(timeout // 60))
                return self._record_failure(
                    key,
                    ws,
                    text,
                    history,
                    exc,
                    started,
                    notice=(
                        f"⏱ 本回合已运行超过 {minutes} 分钟上限（AGENT3_TURN_TIMEOUT_SECONDS），我中止了这一轮。"
                        "可以让我接着做，或把范围说小一点。"
                    ),
                )
            log.exception("turn invoke failed session=%s", key)
            result = self._recover_turn(key, history, exc)
            if result is None:
                fb = self.fallback_model
                if not fb or fb == active_model:
                    return self._record_failure(key, ws, text, history, exc, started)
                exc_msg = f"{type(exc).__name__}: {str(exc)[:300]}"
                obs.record("fallback", from_model=active_model, to_model=fb, error=exc_msg)
                log.warning("falling back to model %s session=%s", fb, key)
                try:
                    fb_agent = self._fallback_agent_for(key, ws, text)
                    self._last_fallback_agent = fb_agent
                    self._reset_budget(key)
                    result = fb_agent.invoke(
                        {"messages": history}, {"recursion_limit": self.recursion_limit}
                    )
                    model_used = fb
                except Exception as exc2:  # noqa: BLE001
                    log.exception("fallback model %s failed session=%s", fb, key)
                    result = self._recover_turn(key, history, exc2)
                    if result is None:
                        return self._record_failure(key, ws, text, history, exc2, started)
        active_agent = (
            getattr(self, "_last_fallback_agent", None) if model_used != active_model else agent
        )
        if active_agent is None:
            active_agent = agent
        result = self._continue_with_steering(key, active_agent, result)
        messages = list(result.get("messages", []))
        consumed = self.steering_for(key).take_consumed()
        if consumed:
            from langchain_core.messages import HumanMessage

            notes = [HumanMessage(content=f"[用户中途补充的修正] {c}") for c in consumed]
            messages = (messages[:-1] + notes + messages[-1:]) if messages else notes
        self.histories[key] = messages
        self._turns[key] = self._turns.get(key, 0) + 1
        turn = self._turns[key]
        answer = str(getattr(messages[-1], "content", "") or "")
        if model_used != active_model and answer:
            # tell the user (and the transcript) that a different model answered this turn
            answer = (
                FALLBACK_NOTICE_TEMPLATE.format(primary=active_model, fallback=model_used) + answer
            )
        review = self._maybe_self_review(key, ws, turn, messages)
        if review.notice:
            answer = f"{answer}\n\n{review.notice}" if answer else review.notice
        # token usage of THIS turn only (history carries earlier AIMessage usage_metadata)
        turn_usage = _usage_from_messages(messages[prior_len:])
        turn_usage["prompt_tokens"] = int(turn_usage.get("prompt_tokens") or 0) + review.prompt_tokens
        turn_usage["completion_tokens"] = (
            int(turn_usage.get("completion_tokens") or 0) + review.completion_tokens
        )
        turn_usage["total_tokens"] = turn_usage["prompt_tokens"] + turn_usage["completion_tokens"]
        total = self._usage.setdefault(key, {"prompt_tokens": 0, "completion_tokens": 0})
        total["prompt_tokens"] += turn_usage.get("prompt_tokens", 0)
        total["completion_tokens"] += turn_usage.get("completion_tokens", 0)
        total["total_tokens"] = total["prompt_tokens"] + total["completion_tokens"]
        usage = dict(total)

        session_dir = self.session_dir(key)
        session_dir.mkdir(parents=True, exist_ok=True)
        store.append_transcript(session_dir, turn, text, answer)
        try:
            store.append_messages(session_dir, messages[prior_len:])
        except Exception:  # noqa: BLE001  (history persistence must not fail the reply)
            log.exception("messages persistence failed session=%s", key)
        store.save_session_meta(
            session_dir,
            {
                "session": key,
                "model": model_used,
                "turns": turn,
                "usage": usage,
                "cost_cny": cost_cny(
                    model_used, usage.get("prompt_tokens", 0), usage.get("completion_tokens", 0)
                ),
                "security": self.security,
                "updated_at": time.time(),
            },
        )
        elapsed = round(time.time() - started, 2)
        turn_cost = cost_cny(
            model_used, turn_usage.get("prompt_tokens", 0), turn_usage.get("completion_tokens", 0)
        )
        new_messages = messages[prior_len:]
        tool_calls = sum(len(getattr(m, "tool_calls", None) or []) for m in new_messages)
        if self.footer_enabled(key):
            from ..channels.chatops import format_runtime_footer

            footer = format_runtime_footer(
                model=model_used,
                elapsed_s=elapsed,
                prompt_tokens=int(turn_usage.get("prompt_tokens") or 0),
                completion_tokens=int(turn_usage.get("completion_tokens") or 0),
                cost_cny=turn_cost,
                turns=turn,
                tool_calls=tool_calls,
            )
            if footer:
                answer = f"{answer}\n\n{footer}" if answer else footer
        obs.record(
            "turn",
            turn=turn,
            elapsed_s=elapsed,
            prompt_tokens=turn_usage.get("prompt_tokens", 0),
            completion_tokens=turn_usage.get("completion_tokens", 0),
            cost_cny=turn_cost,
            tool_calls=tool_calls,
            chars_in=len(text),
            chars_out=len(answer),
            model=model_used,
            model_calls=(
                self._budgets.get(key).used if self._budgets.get(key) is not None else None
            ),
        )
        trace.record_span(
            "turn",
            model_used,
            turn=turn,
            duration_ms=round(elapsed * 1000),
            prompt_tokens=turn_usage.get("prompt_tokens", 0),
            completion_tokens=turn_usage.get("completion_tokens", 0),
            cost_cny=turn_cost,
            tool_calls=tool_calls,
            status="ok",
        )
        manifest = ledger.build_manifest(
            session=key,
            turn=turn,
            model=model_used,
            provider=provider_for_model(model_used),
            security=self.security,
            workspace=ws,
            prompt=text,
            usage=turn_usage,
            cost_cny=turn_cost,
            elapsed_s=elapsed,
            tool_calls=tool_calls,
            messages=len(new_messages),
            model_calls=int(
                getattr(self._budgets.get(key), "used", 0) or 0
                if self._budgets.get(key) is not None
                else 0
            ),
            memory_bank=self.memory_bank,
            harness_sha=self._prompts.get(key),
        )
        ledger.write_manifest(session_dir, manifest)
        ledger.record(self.output_dir, manifest)
        try:
            from . import switch

            switch.note_success()
        except Exception:  # noqa: BLE001
            log.exception("breaker reset failed")
        return answer or "(no answer)"
