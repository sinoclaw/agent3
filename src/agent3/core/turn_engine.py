"""Turn engine — runs one agent³ turn for a session.

Extracted from the IM gateway so the same logic (build/reload the agent from its
harness, invoke it, persist history + transcript + counters, emit observability
events) is independent of the transport (QQ / A2A / cron / CLI).

Per-session state lives here; the gateway owns the chat-protocol bits (approval
replies, media parts, cron loop).
"""

from __future__ import annotations

import hashlib
import logging
import threading
import time
from pathlib import Path
from typing import Any, Callable

from ..infra import ledger, obs, store
from ..infra.config import DEFAULT_SELF_DIR, DEFAULT_VENV_BIN, REPO_ROOT, validate_security_mode
from .llm import cost_cny, default_model, make_chat_model
from .substrate import (
    CHAT_BASE_PROMPT,
    DeepAgentsSubstrate,
    _usage_from_messages,
    fingerprint_tree,
)

log = logging.getLogger("agent3.gateway")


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
    ) -> None:
        self.model = model or default_model()
        self.memory_bank = memory_bank
        self.memory_autosave = memory_autosave
        self.security = validate_security_mode(security)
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

        self.histories: dict[str, list[Any]] = {}
        self._agents: dict[str, Any] = {}
        self._subs: dict[str, DeepAgentsSubstrate] = {}
        self._turns: dict[str, int] = {}
        self._usage: dict[str, dict[str, int]] = {}
        self._prompts: dict[str, str | None] = {}
        self._mem_ctx: dict[str, str | None] = {}
        self._locks: dict[str, threading.Lock] = {}
        self._locks_guard = threading.Lock()

    # -- paths & per-session state ---------------------------------------------
    def session_dir(self, key: str) -> Path:
        digest = hashlib.sha1(key.encode()).hexdigest()[:12]
        return self.output_dir / "sessions" / digest

    def workspace_for(self, key: str) -> Path:
        """Return the session workspace; seed it once (never overwrite the agent's own edits)."""
        if self.fixed_workspace is not None:
            ws = self.fixed_workspace
        else:
            ws = self.session_dir(key) / "workspace"
        ws.mkdir(parents=True, exist_ok=True)
        if not (ws / "systemprompt.md").exists():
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
        return ws

    def lock_for(self, key: str) -> threading.Lock:
        """Per-session mutex: concurrent messages in one session run one at a time."""
        with self._locks_guard:
            lock = self._locks.get(key)
            if lock is None:
                lock = self._locks[key] = threading.Lock()
            return lock

    def load_history(self, key: str) -> list[Any]:
        return store.load_history(self.session_dir(key))

    def substrate_for(self, key: str) -> Any:
        if self._substrate_factory is not None:
            return self._substrate_factory(key)
        sub = self._subs.get(key)
        if sub is None:
            sub = DeepAgentsSubstrate(
                model=make_chat_model(self.model),
                memory_bank=self.memory_bank,
                memory_autosave=self.memory_autosave,
                security=self.security,
                allow_paths=self.allow_paths,
            )
            self._subs[key] = sub
        return sub

    def _extra_tools(self, key: str) -> list[Any] | None:
        if self._extra_tools_factory is None:
            return None
        return self._extra_tools_factory(key)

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
            agent = sub.build(ws, memory_context=self._mem_ctx.get(key), extra_tools=self._extra_tools(key))
            self._agents[key] = agent
            self._prompts[key] = snapshot
        return agent

    # -- one turn ---------------------------------------------------------------
    def run_turn(self, key: str, text: str) -> str:
        """Run one turn for ``key`` (serialised per session)."""
        lock = self.lock_for(key)
        waited = not lock.acquire(blocking=False)
        if waited:
            log.info("session busy session=%s — waiting for the previous turn", key)
            lock.acquire()
        token = obs.set_session_dir(self.session_dir(key))
        try:
            return self._run_turn_locked(key, text)
        finally:
            obs.reset(token)
            lock.release()

    def _run_turn_locked(self, key: str, text: str) -> str:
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
        from .hooks import dispatch as _dispatch_hooks

        hook_pre = _dispatch_hooks("UserPromptSubmit", {"prompt": text}, ws)
        if hook_pre.blocked:
            obs.record("hook", event="UserPromptSubmit", blocked=True, reason=hook_pre.reason)
            return f"Blocked by hook (UserPromptSubmit): {hook_pre.reason}"
        hook_note = hook_pre.text()
        prompt_text = f"[hook context] {hook_note}\n\n{text}" if hook_note else text
        prior_len = len(history)
        history = history + [{"role": "user", "content": prompt_text}]
        result = agent.invoke({"messages": history}, {"recursion_limit": 150})
        messages = list(result.get("messages", []))
        self.histories[key] = messages
        self._turns[key] = self._turns.get(key, 0) + 1
        turn = self._turns[key]
        answer = str(getattr(messages[-1], "content", "") or "")
        # token usage of THIS turn only (history carries earlier AIMessage usage_metadata)
        turn_usage = _usage_from_messages(messages[prior_len:])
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
                "model": self.model,
                "turns": turn,
                "usage": usage,
                "cost_cny": cost_cny(self.model, usage.get("prompt_tokens", 0), usage.get("completion_tokens", 0)),
                "security": self.security,
                "updated_at": time.time(),
            },
        )
        elapsed = round(time.time() - started, 2)
        turn_cost = cost_cny(
            self.model, turn_usage.get("prompt_tokens", 0), turn_usage.get("completion_tokens", 0)
        )
        new_messages = messages[prior_len:]
        tool_calls = sum(len(getattr(m, "tool_calls", None) or []) for m in new_messages)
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
        )
        manifest = ledger.build_manifest(
            session=key,
            turn=turn,
            model=self.model,
            security=self.security,
            workspace=ws,
            prompt=text,
            usage=turn_usage,
            cost_cny=turn_cost,
            elapsed_s=elapsed,
            tool_calls=tool_calls,
            messages=len(new_messages),
            memory_bank=self.memory_bank,
            harness_sha=self._prompts.get(key),
        )
        ledger.write_manifest(session_dir, manifest)
        ledger.record(self.output_dir, manifest)
        return answer or "(no answer)"
