"""IM gateway for agent³: octop-gateway ChannelManager + an agent³ message processor.

``octop-gateway`` normalises 10+ IM platforms into ``InboundMessage`` objects and
calls our ``MessageProcessor`` — an async generator that yields ``MessageEvent``
objects.  Each IM conversation (channel + subject) maps to one agent³ session:
its own workspace + conversation history, with harness, memory tools and the
security policy applied exactly as in ``agent3 chat``.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import time
from time import monotonic
from pathlib import Path
from typing import Any, AsyncIterator

from .llm import cost_cny, default_model, make_chat_model

log = logging.getLogger("agent3.gateway")
from .substrate import (  # noqa: E402
    CHAT_BASE_PROMPT,
    DeepAgentsSubstrate,
    _usage_from_messages,
    fingerprint_tree,
    render_trajectory,
)

#: default self-harness shipped with the repo (systemprompt.md + skills/)
DEFAULT_SELF_DIR = Path(__file__).resolve().parents[2] / "self"


class Agent3Processor:
    """MessageProcessor: one agent³ session per IM conversation."""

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
        auto_approve: bool = False,
        max_sessions: int = 200,
    ) -> None:
        self.model = model or default_model()
        self.memory_bank = memory_bank
        self.memory_autosave = memory_autosave
        self.security = security
        self.output_dir = Path(output_dir)
        self.output_dir.mkdir(parents=True, exist_ok=True)
        self.fixed_workspace = Path(workspace) if workspace else None
        self.harness = Path(harness) if harness else None
        if self_dir is None and DEFAULT_SELF_DIR.is_dir():
            self_dir = DEFAULT_SELF_DIR
        self.self_dir = Path(self_dir) if self_dir else None
        self.auto_approve = auto_approve
        self.max_sessions = max_sessions
        self._histories: dict[str, list[Any]] = {}
        self._agents: dict[str, Any] = {}
        self._subs: dict[str, DeepAgentsSubstrate] = {}
        self._turns: dict[str, int] = {}
        self._usage: dict[str, dict[str, int]] = {}
        self._prompts: dict[str, str | None] = {}
        self._mem_ctx: dict[str, str | None] = {}

    # -- helpers ---------------------------------------------------------------
    def session_key(self, message: Any) -> str:
        subject = getattr(message, "channel_subject", None)
        subject_id = getattr(subject, "subject_id", None) if subject else None
        return f"{getattr(message, 'channel_id', 'im')}:{subject_id or getattr(message, 'channel_session_id', '') or 'default'}"

    def session_dir(self, key: str) -> Path:
        digest = hashlib.sha1(key.encode()).hexdigest()[:12]
        return self.output_dir / "sessions" / f"{digest}"

    def _workspace_for(self, key: str) -> Path:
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

    def _load_history(self, key: str) -> list[Any]:
        """Rebuild a text-only history from transcript.jsonl after a gateway restart."""
        path = self.session_dir(key) / "transcript.jsonl"
        if not path.exists():
            return []
        history: list[Any] = []
        for line in path.read_text(encoding="utf-8").splitlines():
            try:
                row = json.loads(line)
            except json.JSONDecodeError:
                continue
            if row.get("user"):
                history.append({"role": "user", "content": row["user"]})
            if row.get("assistant"):
                history.append({"role": "assistant", "content": row["assistant"]})
        return history

    def _substrate_for(self, key: str) -> DeepAgentsSubstrate:
        sub = self._subs.get(key)
        if sub is None:
            from .cli import _make_approver  # local import: cli imports gateway lazily

            sub = DeepAgentsSubstrate(
                model=make_chat_model(self.model),
                memory_bank=self.memory_bank,
                memory_autosave=self.memory_autosave,
                security=self.security,
                approver=_make_approver(self.auto_approve),
            )
            self._subs[key] = sub
        return sub

    def _harness_snapshot(self, ws: Path) -> str:
        """Fingerprint the whole harness (systemprompt.md, skills/, notes) for hot reload."""
        return fingerprint_tree(ws)

    # -- one turn (blocking, runs in a thread) ---------------------------------
    def _run_turn(self, key: str, text: str) -> str:
        ws = self._workspace_for(key)
        sub = self._substrate_for(key)
        agent = self._agents.get(key)
        snapshot = self._harness_snapshot(ws)
        if agent is None:
            memory_context = None
            if self.memory_bank:
                from .memory import recall_text

                try:
                    memory_context = recall_text(text, bank_id=self.memory_bank, max_tokens=768)
                except Exception:  # noqa: BLE001
                    memory_context = None
            self._mem_ctx[key] = memory_context
            agent = sub.build(ws, memory_context=memory_context)
            self._agents[key] = agent
            self._prompts[key] = snapshot
        elif self._prompts.get(key) != snapshot:
            # the agent (or the user) edited its harness (prompt/skills) — reload it now
            log.info("harness changed session=%s — rebuilding agent", key)
            agent = sub.build(ws, memory_context=self._mem_ctx.get(key))
            self._agents[key] = agent
            self._prompts[key] = snapshot

        history = self._histories.get(key)
        if history is None:
            history = self._load_history(key)
            if history:
                self._turns.setdefault(key, len(history) // 2)
                log.info("restored history session=%s messages=%d", key, len(history))
        prior_len = len(history)
        history = history + [{"role": "user", "content": text}]
        result = agent.invoke({"messages": history}, {"recursion_limit": 64})
        messages = list(result.get("messages", []))
        self._histories[key] = messages
        self._turns[key] = self._turns.get(key, 0) + 1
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
        with (session_dir / "transcript.jsonl").open("a", encoding="utf-8") as fh:
            fh.write(
                json.dumps({"turn": self._turns[key], "user": text, "assistant": answer}, ensure_ascii=False)
                + "\n"
            )
        (session_dir / "session.json").write_text(
            json.dumps(
                {
                    "session": key,
                    "model": self.model,
                    "turns": self._turns[key],
                    "usage": usage,
                    "cost_cny": cost_cny(self.model, usage.get("prompt_tokens", 0), usage.get("completion_tokens", 0)),
                    "security": self.security,
                    "updated_at": time.time(),
                },
                ensure_ascii=False,
                indent=2,
            )
            + "\n",
            encoding="utf-8",
        )
        return answer or "(no answer)"

    # -- MessageProcessor protocol ---------------------------------------------
    async def __call__(self, message: Any) -> AsyncIterator[Any]:
        from octop_gateway.models import MessageEvent

        text = str(getattr(message, "text", "") or "").strip()
        key = self.session_key(message)
        if not text:
            yield MessageEvent.text("（收到空消息）")
            yield MessageEvent.completed()
            return
        log.info("inbound session=%s chars=%d", key, len(text))
        yield MessageEvent.typing()
        started = monotonic()
        try:
            answer = await asyncio.to_thread(self._run_turn, key, text)
        except Exception as exc:  # noqa: BLE001
            log.exception("turn failed session=%s", key)
            yield MessageEvent.text(f"（出了点问题：{type(exc).__name__}，已记录日志，请稍后再试）")
            yield MessageEvent.completed()
            return
        log.info("reply session=%s chars=%d elapsed=%.1fs", key, len(answer), monotonic() - started)
        yield MessageEvent.text(answer)
        yield MessageEvent.completed()


def save_transcripts(processor: Agent3Processor) -> None:
    """Write a final trajectory.md per session (debug aid)."""
    for key, messages in processor._histories.items():  # noqa: SLF001
        d = processor.session_dir(key)
        d.mkdir(parents=True, exist_ok=True)
        (d / "trajectory.md").write_text(render_trajectory(messages), encoding="utf-8")


def make_dry_run_message(text: str) -> Any:
    """A synthetic direct-message InboundMessage for ``agent3 gateway --dry-run``."""
    from octop_gateway.models import ChannelSubject, InboundMessage, TextContent

    return InboundMessage(
        channel_id="dryrun",
        channel_type="dryrun",
        channel_subject=ChannelSubject(subject_id="dryrun-user", chat_type="direct"),
        content=[TextContent(text=text)],
    )


async def run_gateway(config: dict[str, Any], processor: Agent3Processor) -> None:
    """Start the ChannelManager with every channel listed in ``config``."""
    import logging
    import os

    logging.basicConfig(
        level=getattr(logging, os.environ.get("AGENT3_GATEWAY_LOG", "INFO").upper(), logging.INFO),
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    from octop_gateway.manager import ChannelManager

    manager = ChannelManager(processor=processor)
    await manager.start()
    for entry in config.get("channels") or []:
        ctype = entry["type"]
        channel_id = await manager.add_channel(
            channel_type=ctype,
            config=entry.get("config") or {},
            channel_id=entry.get("id"),
            tenant_id=entry.get("tenant_id"),
        )
        print(f"[gateway] channel added: {ctype} id={channel_id}")
    print(f"[gateway] running: {len(config.get('channels') or [])} channel(s); Ctrl-C to stop")
    try:
        await asyncio.Event().wait()
    finally:
        save_transcripts(processor)
