"""IM gateway for agent³: octop-gateway ChannelManager + an agent³ message processor.

``octop-gateway`` normalises 10+ IM platforms into ``InboundMessage`` objects and
calls our ``MessageProcessor`` — an async generator that yields ``MessageEvent``
objects.  Each IM conversation (channel + subject) maps to one agent³ session:
its own workspace + conversation history, with harness, memory tools and the
security policy applied exactly as in ``agent3 chat``.

This module owns the chat protocol (approval replies, media parts, message
dispatch, cron loop).  The turn itself (agent build/invoke/persist) lives in
:mod:`agent3.turn_engine`; persistence in :mod:`agent3.store`; pure protocol
helpers in :mod:`agent3.approval` / :mod:`agent3.media`.
"""

from __future__ import annotations

import asyncio
import logging
import os
import re
import time
from collections.abc import AsyncIterator, Iterable
from dataclasses import dataclass
from pathlib import Path
from time import monotonic
from typing import Any, ClassVar

from ..core import switch
from ..core.clarify import NO_CHANNEL_NOTICE, PendingClarify
from ..core.llm import default_model
from ..core.progress import (
    early_ack_seconds,
    format_heartbeat,
    format_idle_warning,
    format_redirect,
    heartbeat_seconds,
    turn_timeout_warning_seconds,
)
from ..core.security import TIER_HIGH, action_tier
from ..core.substrate import DeepAgentsSubstrate, render_trajectory
from ..core.turn_engine import TurnEngine
from ..infra import obs, restart, store
from ..infra.config import (
    REPO_ROOT,
    GatewayConfig,
    approval_timeout,
    clarify_timeout,
    coerce_config,
    validate_security_mode,
)
from ..tools.cron import CronJob, CronStore, make_cron_tools
from . import notices
from .approval import (  # noqa: F401  (re-exported for callers/tests)
    APPROVE_WORDS,
    DENY_WORDS,
    PendingApproval,
    approval_interaction,
    build_approval_prompt,
    is_approval_command,
    parse_approval,
    parse_approval_scope,
    scope_from_choice,
    verdict_from_choice,
)
from .chatops import parse_chat_op, run_chat_op
from .control import (
    ControlCommand,  # noqa: F401  (re-exported for callers/tests)
    parse_command,
    run_command,
)
from .media import (  # noqa: F401  (re-exported)
    mime_ext,
    outbound_part,
    save_inbound_attachments,
    split_media_mentions,
)
from .pairing import PAIRING_FILE, PairingStore, is_group_chat
from .pairing import deny_text as pairing_deny_text

log = logging.getLogger("agent3.gateway")

# how long a background self-review notice waits for this turn's reply to be yielded
REVIEW_NOTICE_GATE_SECONDS = 300.0


def _subject_of(subject: Any) -> Any:
    """Rebuild a ChannelSubject from the dict stored in ``_session_meta``."""
    from dataclasses import asdict

    from octop_gateway.models import ChannelSubject

    if isinstance(subject, dict):
        return ChannelSubject(**subject)
    return ChannelSubject(**asdict(subject))


@dataclass(slots=True)
class ProcessorConfig:
    """Options for :class:`Agent3Processor` (pass a config object or individual keywords)."""

    model: str | None = None
    memory_bank: str | None = None
    memory_autosave: bool = False
    security: str = "standard"
    output_dir: Path = Path("runs/gateway")
    workspace: Path | None = None
    harness: Path | None = None
    self_dir: Path | None = None
    skills_dir: Path | None = None
    profile_name: str | None = None
    profile_home: Path | None = None
    secret_scope: dict[str, str] | None = None
    env_overrides: dict[str, str] | None = None
    session_search_global_dirs: bool = True
    auto_approve: bool = False
    auto_approve_tools: Iterable[str] | None = None
    max_sessions: int = 200
    cron_store: CronStore | None = None
    allow_paths: list[Path] | None = None
    retention_days: float = 0.0
    pairing: bool = False
    pairing_store: PairingStore | None = None
    self_review: bool | None = None


class _StreamMediaFilter:
    """Drop ``MEDIA:`` attachment lines from streamed tokens (they go as media events)."""

    def __init__(self) -> None:
        self.buf = ""
        self.line_start = True
        self.drop_line = False

    def feed(self, text: str) -> str:
        self.buf += text
        out: list[str] = []
        while True:
            if self.drop_line:
                nl = self.buf.find("\n")
                if nl < 0:
                    self.buf = ""
                    break
                self.buf = self.buf[nl + 1 :]
                self.drop_line = False
                self.line_start = True
                continue
            if self.line_start:
                n = min(len(self.buf), 6)
                if n and "MEDIA:".startswith(self.buf[:n]) and len(self.buf) < 6:
                    break
                if self.buf.startswith("MEDIA:"):
                    nl = self.buf.find("\n")
                    if nl < 0:
                        self.buf = ""
                        self.drop_line = True
                        break
                    self.buf = self.buf[nl + 1 :]
                    continue
                self.line_start = False
            nl = self.buf.find("\n")
            if nl < 0:
                if self.buf:
                    out.append(self.buf)
                    self.buf = ""
                break
            out.append(self.buf[: nl + 1])
            self.buf = self.buf[nl + 1 :]
            self.line_start = True
        return "".join(out)

    def flush(self) -> str:
        if self.drop_line:
            self.buf = ""
            self.drop_line = False
            return ""
        text = self.buf
        self.buf = ""
        if text.startswith("MEDIA:"):
            return ""
        return text


class Agent3Processor:
    """MessageProcessor: one agent³ session per IM conversation."""

    def __init__(self, *, config: ProcessorConfig | None = None, **overrides: Any) -> None:
        cfg = coerce_config(ProcessorConfig, config, overrides, "Agent3Processor")
        self.model = cfg.model or default_model()
        self.memory_bank = cfg.memory_bank
        self.auto_approve = cfg.auto_approve
        # tool names whose security ``ask`` is approved without a chat round-trip
        self.auto_approve_tools = frozenset(
            t.strip() for t in (cfg.auto_approve_tools or ()) if str(t).strip()
        )
        # high-risk details (e.g. "git commit", "git push") pre-approved for THIS repo by
        # explicit opt-in: AGENT3_APPROVED_HIGH_RISK="git commit,git push".  Chat only —
        # an A2A peer never gets it, and the pattern must match the detail exactly or as a
        # regex.  Empty (the default) keeps every high-risk action per-action confirmed.
        self.approved_high_risk = tuple(
            p.strip()
            for p in (os.environ.get("AGENT3_APPROVED_HIGH_RISK") or "").split(",")
            if p.strip()
        )
        self.max_sessions = cfg.max_sessions
        self.cron_store = cfg.cron_store
        self.session_search_global_dirs = bool(cfg.session_search_global_dirs)
        self.profile_name = cfg.profile_name
        self.profile_home = Path(cfg.profile_home) if cfg.profile_home else None
        self.secret_scope_map = dict(cfg.secret_scope) if cfg.secret_scope is not None else None
        self.env_overrides = dict(cfg.env_overrides) if cfg.env_overrides is not None else None
        self.security = validate_security_mode(cfg.security)
        self.retention_days = float(cfg.retention_days or 0)
        if self.retention_days <= 0:
            try:
                prune_cfg = Path(cfg.output_dir) / "autoprune.json"
                if prune_cfg.is_file():
                    import json as _json

                    days = float(
                        (_json.loads(prune_cfg.read_text(encoding="utf-8")) or {}).get("days") or 0
                    )
                    if 1 <= days <= 3650:
                        self.retention_days = days
            except Exception:
                pass

        self.engine = TurnEngine(
            model=self.model,
            memory_bank=cfg.memory_bank,
            memory_autosave=cfg.memory_autosave,
            security=self.security,
            output_dir=cfg.output_dir,
            workspace=cfg.workspace,
            harness=cfg.harness,
            self_dir=cfg.self_dir,
            skills_dir=cfg.skills_dir,
            allow_paths=cfg.allow_paths,
            # lambdas (not bound methods): tests and callers replace these attributes later
            substrate_factory=lambda key: self._substrate_for(key),  # noqa: PLW0108
            extra_tools_factory=lambda key: self._extra_tools(key),  # noqa: PLW0108
            fallback_substrate_factory=lambda key: self._fallback_substrate_for(key),  # noqa: PLW0108
            self_review=cfg.self_review,
        )
        # interactive approval (security "ask") over the IM channel
        self.manager: Any = None
        self._loop: asyncio.AbstractEventLoop | None = None
        self._approvals: dict[str, PendingApproval] = {}
        self.approval_timeout = approval_timeout()
        # approval scopes: "本会话同意" (memory) and "始终同意" (persisted per output dir)
        self._session_auto_approve: dict[str, set[str]] = {}
        self._persistent_auto_approve: set[str] = set()
        self._approval_whitelist_path = self.output_dir / "approval_whitelist.json"
        self._load_approval_whitelist()
        # the clarify tool's pending question (one per session, answered pre-lock)
        self._clarifies: dict[str, PendingClarify] = {}
        # background self-review notices: pushed as their own chat message, held until the
        # turn's reply has been yielded (Hermes-style post-delivery release)
        self.engine.add_notice_sink(self._on_review_notice)
        self._reply_gates: dict[str, asyncio.Event] = {}
        # finite background sessions launched with /bg (this process only)
        self._bg_tasks: dict[str, asyncio.Task[Any]] = {}
        self._bg_seq = 0
        self.max_bg_sessions = 3
        self.clarify_timeout = clarify_timeout()
        self._session_meta: dict[str, dict[str, Any]] = {}
        # A2A sessions mounted in this process have no chat channel: when enabled
        # (``agent3 gateway --a2a-port N --a2a-yes``) their asks are auto-approved;
        # otherwise they fail closed ("no channel").
        self.a2a_auto_approve = False
        # admission control: unknown direct chats get a pairing code instead of a turn
        if cfg.pairing_store is not None:
            self.pairing_store: PairingStore | None = cfg.pairing_store
        elif cfg.pairing:
            self.pairing_store = PairingStore(self.engine.output_dir / PAIRING_FILE)
        else:
            self.pairing_store = None

    # -- admission control (pairing) -------------------------------------------
    def _pairing_parts(self, message: Any) -> tuple[Any, str, str, str, str]:
        subject = getattr(message, "channel_subject", None)
        subject_id = str(getattr(subject, "subject_id", "") or "").strip()
        if not subject_id:
            subject_id = str(getattr(message, "channel_session_id", "") or "").strip()
        channel_id = str(getattr(message, "channel_id", "im") or "im")
        display_name = str(getattr(subject, "display_name", "") or "")
        chat_type = str(getattr(subject, "chat_type", "") or "")
        return subject, channel_id, subject_id, display_name, chat_type

    def _pairing_deny(self, message: Any) -> str | None:
        """Return the pairing-hint reply for an unauthorised chat, else ``None``."""
        store = self.pairing_store
        if store is None:
            return None
        _, channel_id, subject_id, display_name, chat_type = self._pairing_parts(message)
        if channel_id == "dryrun":  # local --dry-run simulation, no platform identity
            return None
        if not subject_id:
            return pairing_deny_text(None, ttl=store.ttl)
        if store.is_paired(channel_id, subject_id):
            return None
        if is_group_chat(chat_type):
            return pairing_deny_text(None, ttl=store.ttl)
        code = store.pending_code(
            channel_id, subject_id, display_name=display_name, chat_type=chat_type or "direct"
        )
        return pairing_deny_text(code or None, ttl=store.ttl)

    async def handle_pairing_inbound(self, channel: Any, message: Any) -> bool:
        """Block unpaired chats before any command/approval/steering/turn handling."""
        reply = self._pairing_deny(message)
        if reply is None:
            return False
        subject, channel_id, subject_id, _, _ = self._pairing_parts(message)
        log.info(
            "pairing: blocked unpaired inbound channel=%s subject=%s",
            channel_id,
            subject_id or "?",
        )
        if subject is None:
            return True  # fail closed: no address to answer, never run the turn
        try:
            await channel.push_text(_subject_of(subject), reply)
        except Exception:
            log.exception("pairing hint push failed")
        return True

    # -- paths & state (delegated to the engine) --------------------------------
    @property
    def output_dir(self) -> Path:
        return self.engine.output_dir

    @property
    def _histories(self) -> dict[str, list[Any]]:
        return self.engine.histories

    def session_key(self, message: Any) -> str:
        subject = getattr(message, "channel_subject", None)
        subject_id = getattr(subject, "subject_id", None) if subject else None
        return f"{getattr(message, 'channel_id', 'im')}:{subject_id or getattr(message, 'channel_session_id', '') or 'default'}"

    def session_dir(self, key: str) -> Path:
        return self.engine.session_dir(key)

    def _workspace_for(self, key: str) -> Path:
        return self.engine.workspace_for(key)

    def _load_history(self, key: str) -> list[Any]:
        return self.engine.load_history(key)

    def _allow_paths_for(self, key: str) -> list[Path]:
        """Allowed extra paths for this session's substrate (subclasses may extend)."""
        return self.engine.allow_paths

    def _build_substrate(
        self,
        key: str,
        model_name: str,
        *,
        base_url: str = "",
        api_key: str = "",
        checkpoint: bool = True,
    ) -> DeepAgentsSubstrate:
        from ..core.llm import make_chat_model  # lazy: keeps creds/patching per call

        creds: dict[str, Any] = {}
        if base_url:
            creds["base_url"] = base_url
        if api_key:
            creds["api_key"] = api_key
        return DeepAgentsSubstrate(
            model=make_chat_model(
                model_name, streaming=bool(getattr(self.engine, "_streaming", False)), **creds
            ),
            memory_bank=self.memory_bank,
            memory_autosave=self.engine.memory_autosave,
            security=self.security,
            approver=self._make_approver(key),
            allow_paths=self._allow_paths_for(key),
            progress=self.engine.progress_for(key),
            steering=self.engine.steering_for(key),
            clarifier=self._make_clarifier(key),
            checkpoint_path=self.engine.checkpoint_path_for(key) if checkpoint else None,
        )

    def _substrate_for(self, key: str) -> DeepAgentsSubstrate:
        sub = self.engine._subs.get(key)
        if sub is None:
            sub = self._build_substrate(key, self.engine.model_for(key))
            self.engine._subs[key] = sub
        return sub

    def _fallback_substrate_for(self, key: str) -> DeepAgentsSubstrate:
        """Substrate on the fallback model (env AGENT3_FALLBACK_MODEL) for one retry.

        The fallback may live on another provider, so its own endpoint/credentials (when
        configured) are honoured; empty values mean "same credentials as the primary".
        """
        return self._build_substrate(
            key,
            self.engine.fallback_model or self.engine.model_for(key),
            base_url=self.engine.fallback_base_url,
            api_key=self.engine.fallback_api_key,
            checkpoint=False,  # the fallback agent replays the whole history, not a thread
        )

    def _cron_tools(self, key: str) -> list[Any] | None:
        """Cron tools bound to this conversation (None when no cron store is attached)."""
        if self.cron_store is None:
            return None
        meta = self._session_meta.get(key) or {}
        return make_cron_tools(
            self.cron_store,
            key,
            channel_id=meta.get("channel_id", ""),
            subject=meta.get("subject"),
            label=key,
        )

    def _extra_tools(self, key: str) -> list[Any]:
        """Session-scoped extra tools: cron (if attached) + session_search/read + request_restart."""
        from ..infra.restart import make_restart_tools
        from ..tools.sessions import make_session_tools

        tools = list(self._cron_tools(key) or [])
        dirs = [self.output_dir / "sessions"]
        if self.session_search_global_dirs:
            for extra in (
                REPO_ROOT / "gateway_runs" / "sessions",
                REPO_ROOT / "a2a_runs" / "sessions",
            ):
                if extra.is_dir() and extra not in dirs:
                    dirs.append(extra)
        tools += make_session_tools(
            dirs, default_session=key, bank_id=getattr(self.engine, "memory_bank", None)
        )
        # restart the gateway *after* the reply is delivered — never from the shell
        tools += make_restart_tools()
        return tools

    def _inbound_attachments(self, message: Any, key: str) -> dict[str, list[Path]]:
        return save_inbound_attachments(message, self.session_dir(key), key=key)

    def _inbound_images(self, message: Any, key: str) -> list[Path]:  # backward-compatible view
        return self._inbound_attachments(message, key)["images"]

    # -- chat approval -----------------------------------------------------------
    def _load_approval_whitelist(self) -> None:
        import json as _json

        try:
            data = _json.loads(self._approval_whitelist_path.read_text(encoding="utf-8"))
            tools = data.get("tools") if isinstance(data, dict) else data
            if isinstance(tools, list):
                self._persistent_auto_approve = {str(t).strip() for t in tools if str(t).strip()}
        except FileNotFoundError:
            pass
        except Exception:
            log.warning("approval whitelist read failed: %s", self._approval_whitelist_path)

    def _save_approval_whitelist(self) -> None:
        import json as _json

        try:
            self._approval_whitelist_path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self._approval_whitelist_path.with_suffix(".tmp")
            tmp.write_text(
                _json.dumps(
                    {"tools": sorted(self._persistent_auto_approve)}, ensure_ascii=False, indent=2
                )
                + "\n",
                encoding="utf-8",
            )
            tmp.chmod(0o600)
            tmp.replace(self._approval_whitelist_path)
        except Exception:
            log.warning("approval whitelist write failed: %s", self._approval_whitelist_path)

    def _remember_tool(self, key: str, tool: str, scope: str) -> None:
        self._session_auto_approve.setdefault(key, set()).add(tool)
        if scope == "always":
            self._persistent_auto_approve.add(tool)
            self._save_approval_whitelist()
        log.info("approval whitelisted session=%s tool=%s scope=%s", key, tool, scope)

    def _high_risk_preapproved(self, detail: str) -> bool:
        """True when a high-risk detail is on the explicit AGENT3_APPROVED_HIGH_RISK list."""
        for pat in self.approved_high_risk:
            if detail == pat:
                return True
            try:
                if re.search(pat, detail):
                    return True
            except re.error:
                continue
        return False

    def _tool_is_auto_approved(self, key: str, tool: str) -> bool:
        return (
            tool in self.auto_approve_tools
            or tool in self._persistent_auto_approve
            or tool in self._session_auto_approve.get(key, set())
        )

    def _make_approver(self, key: str):
        """Approver callback: --yes approves everything; otherwise ask in chat and wait for a reply."""
        if self.auto_approve:
            return lambda tool, args, reason: True

        def _ask(tool: str, args: dict[str, Any], reason: str) -> bool:
            tier, detail = action_tier(tool, args)
            if tier == TIER_HIGH and "high-risk" not in str(reason or ""):
                reason = f"high-risk action ({detail})" + (f": {reason}" if reason else "")

            # A2A is stricter than chat: --a2a-yes only covers safe/local asks; a remote
            # peer can never trigger commit/push/restart/cron/delegate/config writes.
            if key.startswith("a2a:"):
                if tier == TIER_HIGH:
                    log.info(
                        "approval denied high-risk a2a session=%s tool=%s (%s)",
                        key,
                        tool,
                        detail,
                    )
                    obs.record(
                        "approval",
                        tool=tool,
                        tier=tier,
                        approved=False,
                        decision="ask",
                        reason=f"a2a high-risk denied: {detail}",
                    )
                    return False
                if self.a2a_auto_approve:
                    log.info("approval auto a2a session=%s tool=%s (%s)", key, tool, reason)
                    obs.record(
                        "approval",
                        tool=tool,
                        tier=tier,
                        approved=True,
                        auto=True,
                        reason=reason,
                    )
                    return True

            if tier == TIER_HIGH and self._high_risk_preapproved(detail):
                log.info("approval auto high-risk session=%s tool=%s (%s)", key, tool, detail)
                obs.record(
                    "approval",
                    tool=tool,
                    tier=tier,
                    approved=True,
                    auto=True,
                    reason=f"pre-approved high-risk detail: {detail}",
                )
                return True
            if tier != TIER_HIGH and self._tool_is_auto_approved(key, tool):
                # whitelisted tool (CLI default, "本会话同意" or persisted "始终同意"):
                # the policy still classified it as ``ask`` (never ``deny``) — skip chat.
                # High-risk calls never use this shortcut: each one is confirmed alone.
                log.info("approval auto session=%s tool=%s tier=%s (%s)", key, tool, tier, reason)
                obs.record(
                    "approval", tool=tool, tier=tier, approved=True, auto=True, reason=reason
                )
                return True
            if self.manager is None or self._loop is None:
                obs.record(
                    "approval",
                    tool=tool,
                    tier=tier,
                    approved=False,
                    reason="no channel",
                    decision="ask",
                )
                return False
            meta = self._session_meta.get(key) or {}
            if not meta.get("channel_id") or not meta.get("subject"):
                obs.record(
                    "approval",
                    tool=tool,
                    tier=tier,
                    approved=False,
                    reason="no channel",
                    decision="ask",
                )
                return False
            req = PendingApproval(tool, args, reason, tier=tier)
            self._approvals[key] = req
            started = monotonic()
            try:
                asyncio.run_coroutine_threadsafe(
                    self._send_approval_prompt(meta["channel_id"], meta["subject"], req, key),
                    self._loop,
                )
                log.info("approval requested session=%s tool=%s tier=%s", key, tool, tier)
                answered = req.event.wait(self.approval_timeout)
            finally:
                self._approvals.pop(key, None)
            if not answered:
                log.info("approval timeout session=%s tool=%s tier=%s", key, tool, tier)
                obs.record(
                    "approval", tool=tool, tier=tier, approved=False, timeout=True, reason=reason
                )
                return False
            log.info(
                "approval answered session=%s tool=%s tier=%s approved=%s scope=%s",
                key,
                tool,
                tier,
                req.approved,
                req.scope,
            )
            if req.approved and req.scope in ("session", "always") and tier != TIER_HIGH:
                self._remember_tool(key, tool, req.scope)
            obs.record(
                "approval",
                tool=tool,
                tier=tier,
                approved=bool(req.approved),
                scope=req.scope,
                waited_s=round(monotonic() - started, 1),
                reason=reason,
            )
            return bool(req.approved)

        return _ask

    # -- clarify (ask the user mid-turn) -------------------------------------------
    def _make_clarifier(self, key: str):
        """``ask(question, options) -> answer``: push the question to the chat and block.

        Called from the turn thread (the ``clarify`` tool); the answer arrives on the
        gateway loop as the next inbound message and is resolved pre-lock by
        :meth:`handle_clarify_inbound` — a running turn holds the session lock, so the
        reply must never wait for it.
        """

        def _ask(question: str, options: list[str] | None = None) -> str:
            meta = self._session_meta.get(key) or {}
            if self.manager is None or self._loop is None or not meta.get("subject"):
                obs.record("clarify", answered=False, reason="no channel")
                return NO_CHANNEL_NOTICE
            pending = PendingClarify(question=str(question), options=list(options or []))
            self._clarifies[key] = pending
            started = monotonic()
            try:
                asyncio.run_coroutine_threadsafe(
                    self._send_clarify_prompt(key, meta, pending), self._loop
                )
                log.info("clarify requested session=%s chars=%d", key, len(pending.question))
                answered = pending.event.wait(self.clarify_timeout)
            finally:
                self._clarifies.pop(key, None)
            if not answered:
                log.info("clarify timeout session=%s", key)
                obs.record(
                    "clarify",
                    answered=False,
                    timeout=True,
                    waited_s=round(monotonic() - started, 1),
                )
                return ""
            log.info("clarify answered session=%s chars=%d", key, len(pending.answer))
            obs.record("clarify", answered=True, waited_s=round(monotonic() - started, 1))
            return pending.answer

        return _ask

    async def _send_clarify_prompt(
        self, key: str, meta: dict[str, Any], pending: PendingClarify
    ) -> None:
        from octop_gateway.models import ChannelSubject

        channel_id = meta.get("channel_id")
        channel = self.manager.get_channel(channel_id) if self.manager is not None else None
        if channel is None:
            log.warning("clarify: no channel %r to ask", channel_id)
            return
        try:
            await channel.push_text(ChannelSubject(**meta["subject"]), pending.prompt_text())
            log.info("clarify prompt pushed session=%s", key)
        except Exception:
            log.exception("clarify prompt push failed channel=%s", channel_id)

    async def handle_clarify_inbound(self, channel: Any, message: Any) -> bool:
        """Take the next chat message as the answer to a pending ``clarify`` (pre-lock)."""
        key = self.session_key(message)
        pending = self._clarifies.get(key)
        subject = getattr(message, "channel_subject", None)
        if pending is None or pending.event.is_set() or subject is None:
            return False
        text = str(getattr(message, "text", "") or "").strip()
        if not text:
            return False
        try:
            answer = pending.resolve(text)
            log.info("clarify answered pre-lock session=%s chars=%d", key, len(answer))
            await channel.push_text(_subject_of(subject), "✅ 收到，继续处理…")
            return True
        except Exception:
            log.exception("clarify inbound reply failed session=%s", key)
            return True

    async def _send_approval_prompt(
        self, channel_id: str, subject: dict[str, Any], req: PendingApproval, key: str = ""
    ) -> None:
        """Ask the user: native 同意/拒绝 buttons when the channel renders cards, else text."""
        from octop_gateway.models import ChannelSubject

        channel = self.manager.get_channel(channel_id) if self.manager is not None else None
        if channel is None:
            log.warning("approval: no channel %r to ask", channel_id)
            return
        prompt = build_approval_prompt(req, self.approval_timeout)
        target = ChannelSubject(**subject)
        try:
            # request_approval() renders the channel's native card and falls back to
            # plain text on its own; channels without the card protocol only have push_text.
            request_approval = getattr(channel, "request_approval", None)
            if request_approval is not None:
                await request_approval(target, prompt)
                log.info(
                    "approval prompt pushed session=%s request=%s mode=card", key, req.request_id
                )
            else:
                await channel.push_text(target, prompt.fallback_text)
                log.info(
                    "approval prompt pushed session=%s request=%s mode=text", key, req.request_id
                )
        except Exception:
            log.exception("approval prompt push failed channel=%s", channel_id)

    # -- one turn -----------------------------------------------------------------
    def _scope_ctx(self):
        from ..core.profile_scope import profile_scope

        return profile_scope(
            getattr(self, "profile_name", None),
            getattr(self, "profile_home", None),
            getattr(self, "secret_scope_map", None),
            getattr(self, "env_overrides", None),
        )

    def _run_turn(self, key: str, text: str, on_delta: Any = None) -> str:
        # the registered notice sink makes the engine run self-review out-of-band
        with self._scope_ctx():
            return self.engine.run_turn(key, text, on_delta=on_delta)

    def resume_turn(self, key: str, rec: dict[str, Any]) -> str:
        """Resume an interrupted turn (boot recovery): marker bookkeeping + engine resume."""
        with self._scope_ctx():
            session_dir = self.engine.session_dir(key)
            marker = store.read_inflight(session_dir) or dict(rec)
            marker["resumed"] = int(marker.get("resumed") or 0) + 1
            store.write_inflight(session_dir, marker)
            try:
                return self.engine.resume_turn(key, rec)
            finally:
                store.clear_inflight(session_dir)
                self.engine._discard_turn_checkpoint(key)

    # -- background self-review notices --------------------------------------------
    def _on_review_notice(self, key: str, text: str) -> None:
        """Engine notice sink (called from the review thread): schedule the chat push."""
        loop = self._loop
        if loop is None or self.manager is None or not text:
            return
        try:
            asyncio.run_coroutine_threadsafe(self._deliver_review_notice(key, text), loop)
        except RuntimeError:
            log.debug("review notice: gateway loop closed session=%s", key)

    def _release_reply_gate(self, key: str) -> None:
        gate = self._reply_gates.pop(key, None)
        if gate is not None:
            gate.set()

    async def _deliver_review_notice(self, key: str, text: str) -> None:
        """Push the review summary as its own message, after this turn's reply landed."""
        gate = self._reply_gates.get(key)
        if gate is not None and not gate.is_set():
            try:
                await asyncio.wait_for(gate.wait(), timeout=REVIEW_NOTICE_GATE_SECONDS)
            except TimeoutError:
                log.warning("review notice gate timed out session=%s — sending anyway", key)
        if self.manager is None:
            return
        rows = notices.recent_chats(
            self.output_dir, max_age_s=notices.RECENT_MAX_AGE_S, limit=notices.MAX_CHATS
        )
        row = next((r for r in rows if str(r.get("session") or "") == key), None)
        channel = (
            self.manager.get_channel(str(row.get("channel_id") or "")) if row is not None else None
        )
        if row is None or channel is None:
            log.info("review notice dropped: no chat destination session=%s", key)
            return
        try:
            from octop_gateway.models import ChannelSubject

            await asyncio.wait_for(
                channel.push_text(ChannelSubject(**dict(row.get("subject") or {})), text),
                timeout=10.0,
            )
            log.info("review notice pushed session=%s chars=%d", key, len(text))
        except Exception:
            log.warning("review notice push failed session=%s", key, exc_info=True)

    # -- approval (pre-lock inbound hook) -------------------------------------------
    async def handle_approval_inbound(self, channel: Any, message: Any) -> bool:
        """Resolve a pending approval BEFORE the gateway's session lock is taken.

        octop-gateway holds the per-session lock for the whole ``__call__`` (i.e. the
        whole turn), so a chat reply such as ``/approve`` would wait in the queue
        until the turn ends — by which time the approval has already timed out and
        been denied.  Installed as ``ChannelManager(..., inbound_handler=...)``; it
        pushes its own confirmation and returns ``True`` so the manager claims the
        message (the normal processor path never runs for it).
        """
        key = self.session_key(message)
        pending = self._approvals.get(key)
        subject = getattr(message, "channel_subject", None)
        request_id, choice_id = approval_interaction(message)
        if pending is None or pending.event.is_set():
            if request_id and subject is not None:
                # A stale button (operation already finished / timed out): do not fall
                # through to the model — just say so and claim the click.
                await channel.push_text(
                    _subject_of(subject), "⌛ 这条确认已经失效（操作已结束或超时），不用再点。"
                )
                return True
            return False
        if subject is None:
            return False
        text = str(getattr(message, "text", "") or "").strip()
        target = _subject_of(subject)
        try:
            if request_id and request_id != pending.request_id:
                # A button from an older card: never let it resolve today's ask.
                log.info(
                    "approval stale click session=%s request=%s pending=%s",
                    key,
                    request_id,
                    pending.request_id,
                )
                await channel.push_text(
                    target,
                    "⚠️ 这个按钮已经失效，当前等你确认的是另一条操作：\n"
                    + pending.summary()
                    + "\n请点最新那张卡片，或回复 /approve（同意）/ /deny（拒绝）。",
                )
                return True
            if choice_id:
                verdict = verdict_from_choice(choice_id)
                scope = scope_from_choice(choice_id) or ("once" if verdict else "deny")
            else:
                parsed = parse_approval_scope(text)
                verdict = parsed[0] if parsed is not None else None
                scope = parsed[1] if parsed is not None else "once"
            if verdict is None:
                await channel.push_text(
                    target,
                    "⏳ 还有一条待确认的操作：\n"
                    + pending.summary()
                    + "\n请点卡片上的按钮，或回复 /approve（同意）/ /allow_tools（本会话）/ /allow_all（始终）/ /deny（拒绝）。",
                )
                return True
            if pending.tier == TIER_HIGH and verdict and scope in ("session", "always"):
                # high-risk actions are per-action only; never remember them for the session
                scope = "once"
            pending.approved = verdict
            pending.scope = scope
            if verdict and scope in ("session", "always") and pending.tier != TIER_HIGH:
                self._remember_tool(key, pending.tool, scope)
            pending.event.set()
            log.info(
                "approval answered pre-lock session=%s tool=%s tier=%s approved=%s scope=%s via=%s",
                key,
                pending.tool,
                pending.tier,
                verdict,
                scope,
                f"button:{choice_id}" if choice_id else "text",
            )
            if not verdict:
                ack = "❌ 已拒绝，操作已取消。"
            elif pending.tier == TIER_HIGH:
                ack = "✅ 已同意本次高风险操作（不记住），正在继续执行…"
            elif scope == "always":
                ack = f"✅ 已始终同意 `{pending.tool}`，后续同类操作不再询问。"
            elif scope == "session":
                ack = f"✅ 已同意本会话内继续执行 `{pending.tool}`…"
            else:
                ack = "✅ 已同意，正在继续执行…"
            await channel.push_text(target, ack)
            return True
        except Exception:
            log.exception("approval inbound reply failed session=%s", key)
            return True

    # -- mid-run steering (pre-lock) ----------------------------------------------
    async def handle_steering_inbound(self, channel: Any, message: Any) -> bool:
        """Claim an inbound message as a mid-run correction when this session is busy.

        Runs in the gateway's pre-lock admission hook (a second worker task), so it sees the
        message while the first turn is still executing.  The user gets an immediate
        "已重定向当前运行" ack; the text is queued and injected at the next model call.
        """
        text = str(getattr(message, "text", "") or "").strip()
        if not text or is_approval_command(text):
            return False
        key = self.session_key(message)
        subject = getattr(message, "channel_subject", None)
        try:
            maybe_op = parse_chat_op(text)
        except Exception:
            maybe_op = None
        if maybe_op is not None and maybe_op.name == "retry":
            # handled by chatop/processor paths, never as steering text
            return False
        if self.engine.is_active(key) and self.engine.busy_mode(key) == "queue":
            try:
                position = self.engine.queue_add(key, text)
            except Exception as exc:
                if subject is not None:
                    await channel.push_text(
                        _subject_of(subject), f"✗ 排队失败：{type(exc).__name__}: {exc}"
                    )
                return True
            if subject is not None:
                await channel.push_text(
                    _subject_of(subject),
                    f"📋 已排队（第 {position} 位）：{text[:160]}；当前回合结束后自动执行。",
                )
            log.info("busy-mode queue session=%s chars=%d", key, len(text))
            return True
        if not self.engine.steer(key, text):
            return False
        log.info("steering inbound session=%s chars=%d", key, len(text))
        if subject is not None:
            try:
                await channel.push_text(
                    subject, format_redirect(self.engine.progress_snapshot(key))
                )
            except Exception:
                log.warning("steering ack failed session=%s", key, exc_info=True)
        return True

    def _chatop_context(self, message: Any) -> dict[str, Any]:
        """Cron store + reply subject for chat commands that schedule tasks (/loop)."""
        subject = getattr(message, "channel_subject", None)
        subject_dict: dict[str, Any] | None = None
        if subject is not None:
            try:
                from dataclasses import asdict

                subject_dict = asdict(subject)
            except Exception:
                subject_dict = None
        store = self.cron_store
        if store is None:
            try:
                store = CronStore()
            except Exception:
                store = None
        return {
            "cron_store": store,
            "channel_id": str(getattr(message, "channel_id", "") or ""),
            "subject": subject_dict,
            "security": self.security,
            "auto_approve_tools": sorted(self.auto_approve_tools),
            "memory_bank": self.memory_bank,
            "output_dir": str(self.output_dir),
            "pending_approvals": sorted(
                k for k, v in self._approvals.items() if not v.event.is_set()
            ),
            "pending_clarifies": sorted(
                k for k, v in self._clarifies.items() if not v.event.is_set()
            ),
        }

    async def _synthesize_voice(self, key: str, text: str) -> Path | None:
        """Render ``text`` to an MP3 for /voice mode; None on failure (caller falls back to text)."""
        cleaned = str(text or "").strip()
        if not cleaned:
            return None
        from ..tools import tts

        try:
            out_dir = self.engine.session_dir(key) / "tts"
            path = await asyncio.to_thread(tts.synthesize, cleaned, None, "+0%", "+0%", out_dir)
            return Path(path)
        except Exception:
            log.exception("tts synthesize failed session=%s", key)
            return None

    async def _run_bg_session(
        self,
        channel: Any,
        subject: Any,
        origin_key: str,
        bg_key: str,
        bg_id: str,
        prompt: str,
    ) -> None:
        """Run one finite /bg prompt in its own session and push the answer back here."""
        try:
            answer = await asyncio.to_thread(self.engine.run_turn, bg_key, prompt)
        except Exception as exc:
            log.exception("background session failed id=%s origin=%s", bg_id, origin_key)
            msg = f"⚠️ 后台会话 `{bg_id}` 失败：{type(exc).__name__}: {exc}"
        else:
            msg = f"🧵 后台会话 `{bg_id}` 完成：\n\n{answer or '(no answer)'}"
        try:
            await channel.push_text(subject, msg)
        except Exception:
            log.exception("background session reply failed id=%s origin=%s", bg_id, origin_key)

    def _autoprune_reply(self, arg: str) -> str:
        tokens = arg.split()
        sub = tokens[0].lower() if tokens else "status"
        if sub in ("status", "状态", ""):
            if self.retention_days <= 0:
                return "🧹 自动清理：关闭（/autoprune on 30 开启，保留最近 30 天有活动的会话）。"
            return (
                f"🧹 自动清理：开启，保留 {self.retention_days:g} 天；"
                "超期会话会在网关下次启动时清理。"
            )
        if sub in ("off", "disable", "关", "关闭"):
            self.retention_days = 0.0
            self._save_autoprune(0.0)
            return "🧹 自动清理已关闭（不再按保留期清理旧会话）。"
        if sub in ("on", "enable", "开", "开启"):
            days = 30.0
            if len(tokens) > 1:
                try:
                    days = float(tokens[1])
                except ValueError:
                    return "用法：`/autoprune on <天数>`（1-3650），或 `/autoprune off` / `/autoprune status`"
            elif self.retention_days > 0:
                days = self.retention_days
            if not (1 <= days <= 3650):
                return "✗ 天数需在 1-3650 之间。"
            self.retention_days = days
            self._save_autoprune(days)
            return (
                f"🧹 自动清理已开启：保留 {days:g} 天；"
                "超期且不活跃的会话会在网关下次启动时清理（本次不立即删除）。"
            )
        return "用法：`/autoprune [on [天数]|off|status]`（默认 30 天）"

    def _save_autoprune(self, days: float) -> None:
        try:
            import json as _json

            path = self.output_dir / "autoprune.json"
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(_json.dumps({"days": days}), encoding="utf-8")
            path.chmod(0o600)
        except Exception:
            log.exception("autoprune config save failed")

    # -- everyday chat commands (pre-lock) ------------------------------------------
    @staticmethod
    def _refine_outcome_reply(outcome: Any) -> str:
        if outcome.error:
            reply = f"✗ 复盘失败：{outcome.error}"
        elif outcome.notice:
            reply = outcome.notice
        else:
            reply = "🧠 复盘完成：没有发现需要写入技能的新经验。"
        if outcome.prompt_tokens or outcome.completion_tokens:
            reply += f"（tokens 入 {outcome.prompt_tokens} / 出 {outcome.completion_tokens}）"
        return reply

    async def _chatop_btw(self, op: Any, key: str, message: Any, channel: Any) -> str | None:
        if not op.arg.strip():
            return "用法：`/btw <问题>` 旁路提问，不打断当前回合、不写入对话历史。"
        try:
            return str(await asyncio.to_thread(self.engine.side_question, key, op.arg))
        except Exception as exc:
            return f"✗ 旁路提问失败：{type(exc).__name__}: {exc}"

    async def _chatop_moa(self, op: Any, key: str, message: Any, channel: Any) -> str | None:
        if not op.arg.strip():
            return None
        if self.engine.is_active(key):
            return "⏳ 当前有回合正在运行，等它结束再 `/moa`（多模型调用耗时较长）。"
        try:
            res = await asyncio.to_thread(self.engine.run_moa, key, op.arg)
        except ValueError as exc:
            return f"✗ {exc}"
        except Exception as exc:
            return f"✗ MoA 失败：{type(exc).__name__}: {exc}"
        body = str(res.get("text") or "")
        if len(body) > 6000:
            body = body[:6000] + "\n…（已截断）"
        return (
            f"🧩 Mixture of Agents（{len(res.get('models') or [])} 个提议模型）\n\n{body}\n\n"
            f"（tokens 入 {res.get('prompt_tokens', 0)} / 出 {res.get('completion_tokens', 0)}"
            f" · ¥{float(res.get('cost_cny') or 0):.4f}）"
        )

    async def _chatop_blueprint(self, op: Any, key: str, message: Any, channel: Any) -> str | None:
        if not op.arg.strip():
            return None
        try:
            res = await asyncio.to_thread(self.engine.generate_blueprint, key, op.arg)
        except ValueError as exc:
            return f"✗ {exc}"
        except Exception as exc:
            return f"✗ 生成蓝图失败：{type(exc).__name__}: {exc}"
        body = str(res.get("blueprint") or "")
        preview = body[:1200] + ("…" if len(body) > 1200 else "")
        return (
            f"🧩 蓝图已保存：`{res.get('path')}`\n\n{preview}\n\n"
            f"（tokens 入 {res.get('prompt_tokens', 0)} / 出 {res.get('completion_tokens', 0)}"
            f" · ¥{float(res.get('cost_cny') or 0):.4f}）"
        )

    async def _chatop_curator(self, op: Any, key: str, message: Any, channel: Any) -> str | None:
        if not op.arg.strip().lower().startswith("run"):
            return None
        try:
            outcome = await asyncio.to_thread(self.engine.refine_now, key)
        except ValueError as exc:
            return f"✗ {exc}"
        except Exception as exc:
            return f"✗ 复盘失败：{type(exc).__name__}: {exc}"
        return self._refine_outcome_reply(outcome)

    async def _chatop_init(self, op: Any, key: str, message: Any, channel: Any) -> str | None:
        try:
            res = await asyncio.to_thread(self.engine.init_agents_md, key, op.arg)
        except ValueError as exc:
            return f"✗ {exc}"
        except Exception as exc:
            return f"✗ 初始化失败：{type(exc).__name__}: {exc}"
        text = str(res.get("text") or "")
        preview = text[:1200] + ("…" if len(text) > 1200 else "")
        return (
            f"📝 已生成/更新 `{res.get('path')}`\n\n{preview}\n\n"
            f"（tokens 入 {res.get('prompt_tokens', 0)} / 出 {res.get('completion_tokens', 0)}"
            f" · ¥{float(res.get('cost_cny') or 0):.4f}）"
        )

    async def _chatop_autoprune(self, op: Any, key: str, message: Any, channel: Any) -> str | None:
        return str(self._autoprune_reply(op.arg))

    async def _chatop_review(self, op: Any, key: str, message: Any, channel: Any) -> str | None:
        try:
            res = await asyncio.to_thread(self.engine.review_recent, key, op.arg)
        except ValueError as exc:
            return f"✗ {exc}"
        except Exception as exc:
            return f"✗ 审查失败：{type(exc).__name__}: {exc}"
        text = str(res.get("text") or "")
        if len(text) > 6000:
            text = text[:6000] + "\n…（已截断）"
        return (
            f"🔍 独立审查（{res.get('model', self.model)}，无主对话上下文）\n\n{text}\n\n"
            f"（tokens 入 {res.get('prompt_tokens', 0)} / 出 {res.get('completion_tokens', 0)}"
            f" · ¥{float(res.get('cost_cny') or 0):.4f}）"
        )

    async def _chatop_bg(self, op: Any, key: str, message: Any, channel: Any) -> str | None:
        prompt = op.arg.strip()
        if not prompt:
            return None
        running = sum(1 for t in self._bg_tasks.values() if not t.done())
        if running >= self.max_bg_sessions:
            return f"🚦 后台会话已达上限（{self.max_bg_sessions} 个并发），等其中一个完成后再试。"
        subject = getattr(message, "channel_subject", None)
        self._bg_seq += 1
        bg_id = f"bg-{self._bg_seq}"
        bg_key = f"{key}:{bg_id}"
        task = asyncio.create_task(
            self._run_bg_session(channel, _subject_of(subject), key, bg_key, bg_id, prompt)
        )
        self._bg_tasks[bg_id] = task
        task.add_done_callback(lambda _t, bid=bg_id: self._bg_tasks.pop(bid, None))
        return (
            f"🧵 已启动后台会话 `{bg_id}`：{prompt[:120]}"
            f"{'…' if len(prompt) > 120 else ''}\n"
            "在独立会话里运行，完成后把结果发到这里（不影响当前对话历史）。"
        )

    async def _chatop_learn(self, op: Any, key: str, message: Any, channel: Any) -> str | None:
        if not op.arg.strip():
            return None
        try:
            outcome = await asyncio.to_thread(self.engine.learn_skill, key, op.arg)
        except ValueError as exc:
            return f"✗ {exc}"
        except Exception as exc:
            return f"✗ 学习失败：{type(exc).__name__}: {exc}"
        if outcome.error:
            reply = f"✗ 学习失败：{outcome.error}"
        elif outcome.notice:
            reply = outcome.notice
        else:
            reply = "🧠 没有生成技能（模型未返回可应用的 create/patch）。"
        if outcome.prompt_tokens or outcome.completion_tokens:
            reply += f"（tokens 入 {outcome.prompt_tokens} / 出 {outcome.completion_tokens}）"
        return reply

    async def _chatop_plan(self, op: Any, key: str, message: Any, channel: Any) -> str | None:
        if not op.arg.strip():
            return None
        try:
            res = await asyncio.to_thread(self.engine.plan_task, key, op.arg)
        except ValueError as exc:
            return f"✗ {exc}"
        except Exception as exc:
            return f"✗ 生成计划失败：{type(exc).__name__}: {exc}"
        body = str(res.get("plan") or "")
        preview = body[:1200] + ("…" if len(body) > 1200 else "")
        return (
            f"📝 计划已保存：`{res.get('path')}`\n\n{preview or '(empty plan)'}\n\n"
            f"（tokens 入 {res.get('prompt_tokens', 0)} / 出 {res.get('completion_tokens', 0)}）"
        )

    async def _chatop_refine(self, op: Any, key: str, message: Any, channel: Any) -> str | None:
        try:
            outcome = await asyncio.to_thread(self.engine.refine_now, key)
        except ValueError as exc:
            return f"✗ {exc}"
        except Exception as exc:
            return f"✗ 复盘失败：{type(exc).__name__}: {exc}"
        return self._refine_outcome_reply(outcome)

    _CHATOP_HANDLERS: ClassVar[dict[str, Any]] = {
        "btw": _chatop_btw,
        "moa": _chatop_moa,
        "blueprint": _chatop_blueprint,
        "curator": _chatop_curator,
        "init": _chatop_init,
        "autoprune": _chatop_autoprune,
        "review": _chatop_review,
        "bg": _chatop_bg,
        "learn": _chatop_learn,
        "plan": _chatop_plan,
        "refine": _chatop_refine,
    }

    async def _chatop_retry(self, channel: Any, subject: Any, key: str) -> bool:
        """/retry must run a real turn: let the normal message path handle it when idle."""
        if not self.engine.is_active(key):
            return False
        try:
            await channel.push_text(
                _subject_of(subject),
                "⏳ 当前有回合正在运行，等它结束再 `/retry`（或 `/stop` 中止）。",
            )
        except Exception:
            log.warning("retry busy reply failed", exc_info=True)
        return True

    # -- everyday chat commands (pre-lock) ------------------------------------------
    async def handle_chatop_inbound(self, channel: Any, message: Any) -> bool:
        """``/new`` ``/model`` ``/usage`` ``/compact`` — answered before the session lock."""
        op = parse_chat_op(str(getattr(message, "text", "") or ""))
        if op is None:
            return False
        subject = getattr(message, "channel_subject", None)
        if subject is None:
            return False
        key = self.session_key(message)
        if op.name == "retry":
            return await self._chatop_retry(channel, subject, key)
        try:
            handler = self._CHATOP_HANDLERS.get(op.name)
            reply = None if handler is None else await handler(self, op, key, message, channel)
            if reply is None:
                reply = run_chat_op(op, self.engine, key, self._chatop_context(message))
            log.info("chat command %s session=%s", op.name, key)
            await channel.push_text(_subject_of(subject), reply)
        except Exception:
            log.exception("chat command failed")
        return True

    # -- kill switch commands (pre-lock) --------------------------------------------
    async def handle_control_inbound(self, channel: Any, message: Any) -> bool:
        """``/pause`` ``/stop`` ``/unpause`` ``/status`` — answered before the session lock.

        A running turn holds the per-session lock for minutes, so an emergency stop must
        not wait behind it: this is installed as the gateway's pre-lock admission hook.
        """
        cmd = parse_command(str(getattr(message, "text", "") or ""))
        if cmd is None:
            return False
        subject = getattr(message, "channel_subject", None)
        if subject is None:
            return False
        try:
            reply = run_command(cmd, self.engine)
            log.info(
                "control command %s session=%s paused=%s",
                cmd.name,
                self.session_key(message),
                bool(switch.paused()),
            )
            await channel.push_text(_subject_of(subject), reply)
            if cmd.name == "restart" and restart.pending_restart() is not None:
                # reply already delivered; honour a queued /restart now (same deferred
                # mechanism as request_restart, restart_command adds its own grace delay)
                restart.flush_pending_restart()
        except Exception:
            log.exception("control command failed")
        return True

    async def handle_pre_lock_inbound(self, channel: Any, message: Any) -> bool:
        """Admission hook: pairing gate, kill-switch, chat commands, clarify, approvals, steering."""
        with self._scope_ctx():
            return await self._pre_lock_inbound(channel, message)

    async def _pre_lock_inbound(self, channel: Any, message: Any) -> bool:
        try:
            if await self.handle_pairing_inbound(channel, message):
                return True
        except Exception:
            log.exception("inbound pairing gate failed")
            return True  # fail closed
        try:
            if await self.handle_control_inbound(channel, message):
                return True
        except Exception:
            log.exception("inbound control handler failed")
        try:
            if await self.handle_chatop_inbound(channel, message):
                return True
        except Exception:
            log.exception("inbound chat command handler failed")
        try:
            if await self.handle_clarify_inbound(channel, message):
                return True
        except Exception:
            log.exception("inbound clarify handler failed")
        try:
            if await self.handle_approval_inbound(channel, message):
                return True
        except Exception:
            log.exception("inbound approval handler failed")
        try:
            return bool(await self.handle_steering_inbound(channel, message))
        except Exception:
            log.exception("inbound steering handler failed")
            return False

    # -- heartbeat while a turn runs ------------------------------------------------
    async def _push_early_ack(
        self, channel: Any, subject: Any, key: str, started: float, sent: bool
    ) -> bool:
        """Post one short acknowledgement when a turn has not emitted tokens yet."""
        if sent or channel is None or subject is None:
            return sent
        delay = early_ack_seconds()
        if delay <= 0 or monotonic() - started < delay:
            return sent
        try:
            await channel.push_text(subject, "收到，正在处理…")
            log.info("early ack session=%s elapsed=%.1fs", key, monotonic() - started)
        except Exception:
            log.warning("early ack push failed session=%s", key, exc_info=True)
        return True

    async def _push_turn_ticks(self, channel: Any, subject: Any, key: str, interval: float) -> None:
        """One heartbeat tick: ``⏳ 正在处理`` plus the once-per-turn idle warning."""
        if interval > 0:
            snap = self.engine.progress_snapshot(key)
            try:
                await channel.push_text(subject, format_heartbeat(snap))
                log.info(
                    "heartbeat session=%s iteration=%s/%s activity=%s",
                    key,
                    snap.get("iteration"),
                    snap.get("max_turns"),
                    snap.get("activity"),
                )
            except Exception:
                log.warning("heartbeat push failed session=%s", key, exc_info=True)
        warned = self.engine.take_progress_warning(key)
        if warned is None:
            return
        try:
            await channel.push_text(subject, format_idle_warning(warned))
            log.info("idle warning session=%s idle=%ss", key, round(float(warned.get("idle") or 0)))
        except Exception:
            log.warning("idle warning push failed session=%s", key, exc_info=True)

    def _turn_channel(self, message: Any, key: str) -> tuple[Any, Any]:
        channel = None
        subject = getattr(message, "channel_subject", None)
        if self.manager is not None:
            channel_id = str(getattr(message, "channel_id", "") or "")
            channel = self.manager.get_channel(channel_id)
            if subject is None:
                meta = (self._session_meta.get(key) or {}).get("subject")
                if isinstance(meta, dict):
                    try:
                        from octop_gateway.models import ChannelSubject

                        subject = ChannelSubject(**meta)
                    except Exception:
                        subject = None
        return channel, subject

    def _streams_to_channel(self, channel: Any, subject: Any) -> bool:
        """QQ C2C has native replace-mode streaming; other channels keep one message."""
        if channel is None or subject is None:
            return False
        if not getattr(self.engine, "_streaming", False):
            return False
        fn = getattr(channel, "_should_stream_c2c", None)
        if not callable(fn):
            return False
        try:
            return bool(fn(subject))
        except Exception:
            return False

    async def _run_turn_streaming(
        self, message: Any, key: str, text: str
    ) -> AsyncIterator[tuple[str, Any]]:
        """Run one turn in a thread, yielding incremental answer deltas then the final answer.

        Event shapes: ``("delta", token)`` and finally ``("done", answer)``.
        Heartbeats are still posted while no answer token has arrived.
        """
        import asyncio

        loop = asyncio.get_running_loop()
        queue: asyncio.Queue[str] = asyncio.Queue()

        def on_delta(token: str) -> None:
            if token:
                loop.call_soon_threadsafe(queue.put_nowait, token)

        channel, subject = self._turn_channel(message, key)
        interval = heartbeat_seconds()
        warn_after = turn_timeout_warning_seconds()
        tick = interval if interval > 0 else warn_after
        started = monotonic()
        ack_delay = early_ack_seconds()
        ack_due = started + ack_delay if ack_delay > 0 else None
        ack_sent = False
        task = asyncio.create_task(asyncio.to_thread(self._run_turn, key, text, on_delta))
        next_tick = (
            loop.time() + tick
            if (channel is not None and subject is not None and tick > 0)
            else None
        )
        saw_delta = False
        try:
            while True:
                wait = 0.1
                if next_tick is not None:
                    wait = min(wait, max(0.0, next_tick - loop.time()))
                if ack_due is not None and not ack_sent:
                    wait = min(wait, max(0.0, ack_due - loop.time()))
                await asyncio.wait({task}, timeout=wait)
                while True:
                    try:
                        token = queue.get_nowait()
                    except asyncio.QueueEmpty:
                        break
                    saw_delta = True
                    yield ("delta", token)
                if task.done():
                    break
                if (
                    ack_due is not None
                    and not ack_sent
                    and not saw_delta
                    and monotonic() >= ack_due
                ):
                    ack_sent = await self._push_early_ack(channel, subject, key, started, ack_sent)
                    ack_due = None
                if next_tick is not None and loop.time() >= next_tick:
                    if not saw_delta:
                        await self._push_turn_ticks(channel, subject, key, interval)
                    next_tick = loop.time() + tick
            while True:
                try:
                    token = queue.get_nowait()
                except asyncio.QueueEmpty:
                    break
                saw_delta = True
                yield ("delta", token)
            yield ("done", task.result())
        except Exception:
            if task.done() and not task.cancelled():
                try:
                    task.result()
                except Exception:
                    pass
            raise
        finally:
            if not task.done():
                task.cancel()

    async def _run_turn_with_heartbeat(self, message: Any, key: str, text: str) -> str:
        """Run the turn in a thread and post ``⏳ 正在处理`` heartbeats on long turns.

        The turn itself is synchronous (deepagents invoke); we await it via
        ``asyncio.to_thread`` and interleave periodic status pushes to the IM chat.
        """
        interval = heartbeat_seconds()
        warn_after = turn_timeout_warning_seconds()
        tick = interval if interval > 0 else warn_after
        channel = None
        subject = getattr(message, "channel_subject", None)
        if self.manager is not None:
            channel_id = str(getattr(message, "channel_id", "") or "")
            channel = self.manager.get_channel(channel_id)
            if subject is None:
                meta = (self._session_meta.get(key) or {}).get("subject")
                if isinstance(meta, dict):
                    try:
                        from octop_gateway.models import ChannelSubject

                        subject = ChannelSubject(**meta)
                    except Exception:
                        subject = None
        task = asyncio.create_task(asyncio.to_thread(self._run_turn, key, text))
        if channel is None or subject is None or tick <= 0:
            return await task
        started = monotonic()
        ack_delay = early_ack_seconds()
        ack_due = started + ack_delay if ack_delay > 0 else None
        ack_sent = False
        while True:
            wait = tick
            if ack_due is not None and not ack_sent:
                wait = min(wait, max(0.0, ack_due - monotonic()))
            try:
                await asyncio.wait_for(asyncio.shield(task), timeout=wait)
                return task.result()
            except TimeoutError:
                if ack_due is not None and not ack_sent and monotonic() >= ack_due:
                    ack_sent = await self._push_early_ack(channel, subject, key, started, ack_sent)
                    ack_due = None
                    continue
                await self._push_turn_ticks(channel, subject, key, interval)

    # -- MessageProcessor protocol -------------------------------------------------
    async def __call__(self, message: Any) -> AsyncIterator[Any]:
        """Yield the events for one inbound message.

        The ``finally`` runs when the channel closes the stream (``aclose`` after
        ``COMPLETED``) — i.e. *after* the reply was delivered.  That is the only safe
        moment to honour a queued ``request_restart``; spawning the restart any earlier
        would kill the turn and swallow this very reply (see :mod:`agent3.infra.restart`).
        """
        with self._scope_ctx():
            try:
                async for event in self._handle_message(message):
                    yield event
            finally:
                self._release_reply_gate(self.session_key(message))
                restart.flush_pending_restart()

    def _screen_inbound(self, message: Any, key: str, text: str) -> tuple[str | None, str]:
        """Pairing / kill-switch / chat commands answered without running a turn.

        Returns ``(reply, text)``; a non-None reply short-circuits the pipeline, and a
        ``/retry`` rewrites ``text`` to the stored prompt (reply stays None).
        """
        pair_reply = self._pairing_deny(message)
        if pair_reply is not None:
            _, channel_id, subject_id, _, _ = self._pairing_parts(message)
            log.info(
                "pairing: blocked unpaired message channel=%s subject=%s",
                channel_id,
                subject_id or "?",
            )
            return pair_reply, text
        cmd = parse_command(text)
        if cmd is not None:
            return run_command(cmd, self.engine), text
        op = parse_chat_op(text)
        if op is not None and op.name == "retry":
            retry_text = self.engine.consume_retry_text(key)
            if not retry_text:
                return "没有可重试的用户消息。", text
            log.info("retry session=%s chars=%d", key, len(retry_text))
            return None, retry_text
        if op is not None:
            return run_chat_op(op, self.engine, key, self._chatop_context(message)), text
        return None, text

    def _gated_reply(self, text: str, key: str) -> str | None:
        """Pause switch, pending clarify and pending approval gates."""
        paused = switch.paused()
        if paused is not None:
            log.info("paused session=%s — message not executed", key)
            return switch.paused_notice(paused)
        waiting = self._clarifies.get(key)
        if waiting is not None and not waiting.event.is_set():
            answer = waiting.resolve(text)
            log.info("clarify answered session=%s chars=%d", key, len(answer))
            return "✅ 收到你的答复，继续。"
        pending = self._approvals.get(key)
        if pending is not None and not pending.event.is_set():
            verdict = parse_approval(text)
            if verdict is None:
                return (
                    "⏳ 还有一条待确认的操作：\n"
                    + pending.summary()
                    + "\n请回复 /approve（同意）或 /deny（拒绝）。"
                )
            pending.approved = verdict
            pending.event.set()
            return "✅ 已同意，正在继续执行…" if verdict else "❌ 已拒绝，操作已取消。"
        if is_approval_command(text):
            return "当前没有待确认的操作。"
        return None

    def _media_notes(self, message: Any, key: str) -> list[str]:
        attachments = self._inbound_attachments(message, key)
        notes = [
            f"[用户发送了图片，已保存到 {p} — 调用 vision_analyze(image='{p}', question='...') 查看]"
            for p in attachments.get("images", [])
        ]
        notes.extend(
            f"[用户发送了语音/音频，已保存到 {p} — 调用 transcribe_audio(path='{p}') 转写内容后回答]"
            for p in attachments.get("audio", [])
        )
        notes.extend(
            f"[用户发送了文件，已保存到 {p} — 用 execute 或 execute_code 读取/处理该文件（文本可 cat/head，PDF 可用 pdfplumber 等解析；read_file 仅作用于会话虚拟工作区，读不到该绝对路径）]"
            for p in attachments.get("files", [])
        )
        return notes

    def _record_subject(self, message: Any, key: str) -> None:
        subject = getattr(message, "channel_subject", None)
        if subject is None:
            return
        from dataclasses import asdict

        self._session_meta[key] = {
            "channel_id": str(getattr(message, "channel_id", "") or ""),
            "subject": asdict(subject),
        }
        try:
            notices.record_chat(
                self.output_dir,
                str(getattr(message, "channel_id", "") or ""),
                asdict(subject),
                key,
            )
        except Exception:
            log.debug("record_chat failed", exc_info=True)

    async def _emit_answer(
        self, key: str, answer: str, *, queued: bool = False, skip_text: bool = False
    ) -> AsyncIterator[Any]:
        """Yield the reply's text, then its voice note and media attachments."""
        from octop_gateway.models import MessageEvent

        body, media = split_media_mentions(answer)
        voice_mode = self.engine.voice_mode(key)
        voice_path = (
            await self._synthesize_voice(key, body) if (body and voice_mode != "off") else None
        )
        if skip_text:
            pass  # text was already streamed as DELTA events
        elif voice_mode == "voice_only" and voice_path is not None:
            pass  # voice note replaces the text reply
        elif body or (not media and voice_path is None):
            yield MessageEvent.text(body or "(no answer)")
        if voice_path is not None:
            try:
                log.info(
                    "outbound voice session=%s path=%s bytes=%d",
                    key,
                    voice_path,
                    voice_path.stat().st_size,
                )
                yield MessageEvent(content=[outbound_part(voice_path)])
            except Exception:
                log.exception("outbound voice failed session=%s path=%s", key, voice_path)
        for path in media[:3]:
            try:
                part = outbound_part(path)
                if not queued:
                    log.info(
                        "outbound media session=%s path=%s bytes=%d", key, path, path.stat().st_size
                    )
                yield MessageEvent(content=[part])
            except Exception:
                log.exception(
                    "%s session=%s path=%s",
                    "queued outbound media failed" if queued else "outbound media failed",
                    key,
                    path,
                )

    async def _drain_queued(self, message: Any, key: str) -> AsyncIterator[Any]:
        """Run prompts queued with /queue in order after a turn finishes."""
        from octop_gateway.models import MessageEvent

        while True:
            queued = self.engine.queue_pop(key)
            if queued is None:
                break
            log.info("queued prompt session=%s chars=%d", key, len(queued))
            yield MessageEvent.typing()
            try:
                answer = await self._run_turn_with_heartbeat(message, key, queued)
            except Exception as exc:
                log.exception("queued turn failed session=%s", key)
                yield MessageEvent.text(f"（排队回合出错：{type(exc).__name__}）")
                break
            async for event in self._emit_answer(key, answer, queued=True):
                yield event

    async def _handle_message(self, message: Any) -> AsyncIterator[Any]:
        from octop_gateway.models import MessageEvent

        text = str(getattr(message, "text", "") or "").strip()
        key = self.session_key(message)
        early, text = self._screen_inbound(message, key, text)
        if early is not None:
            yield MessageEvent.text(early)
            yield MessageEvent.completed()
            return
        gated = self._gated_reply(text, key)
        if gated is not None:
            yield MessageEvent.text(gated)
            yield MessageEvent.completed()
            return
        notes = self._media_notes(message, key)
        if notes:
            joined = "\n".join(notes)
            text = (text + "\n" + joined).strip() if text else joined
        if not text:
            yield MessageEvent.text("（收到空消息）")
            yield MessageEvent.completed()
            return
        self._record_subject(message, key)
        log.info("inbound session=%s chars=%d", key, len(text))
        yield MessageEvent.typing()
        started = monotonic()
        # hold any background self-review notice until this turn's reply has been yielded
        self._reply_gates[key] = asyncio.Event()
        channel, subject = self._turn_channel(message, key)
        use_stream = (
            self._streams_to_channel(channel, subject) and self.engine.voice_mode(key) == "off"
        )
        if use_stream:
            stream_filter = _StreamMediaFilter()
            streamed: list[str] = []
            answer = ""
            try:
                async for kind, payload in self._run_turn_streaming(message, key, text):
                    if kind == "delta":
                        piece = stream_filter.feed(str(payload))
                        if piece:
                            streamed.append(piece)
                            yield MessageEvent.delta(piece)
                    else:
                        answer = str(payload)
                tail = stream_filter.flush()
                if tail:
                    streamed.append(tail)
                    yield MessageEvent.delta(tail)
            except Exception as exc:
                log.exception("streaming turn failed session=%s", key)
                yield MessageEvent.text(
                    f"（出了点问题：{type(exc).__name__}，已记录日志，请稍后再试）"
                )
                yield MessageEvent.completed()
                return
            streamed_text = "".join(streamed)
            log.info(
                "reply session=%s chars=%d elapsed=%.1fs streamed=%d",
                key,
                len(answer),
                monotonic() - started,
                len(streamed_text),
            )
            body, _media = split_media_mentions(answer)
            if not streamed_text:
                async for event in self._emit_answer(key, answer):
                    yield event
            else:
                if body.startswith(streamed_text) and len(body) > len(streamed_text):
                    yield MessageEvent.delta(body[len(streamed_text) :])
                elif body != streamed_text:
                    log.warning(
                        "streamed text mismatch session=%s streamed=%d answer=%d",
                        key,
                        len(streamed_text),
                        len(body),
                    )
                async for event in self._emit_answer(key, answer, skip_text=True):
                    yield event
            self._release_reply_gate(key)
            async for event in self._drain_queued(message, key):
                yield event
            yield MessageEvent.completed()
            return
        try:
            answer = await self._run_turn_with_heartbeat(message, key, text)
        except Exception as exc:
            log.exception("turn failed session=%s", key)
            yield MessageEvent.text(f"（出了点问题：{type(exc).__name__}，已记录日志，请稍后再试）")
            yield MessageEvent.completed()
            return
        log.info("reply session=%s chars=%d elapsed=%.1fs", key, len(answer), monotonic() - started)
        async for event in self._emit_answer(key, answer):
            yield event
        self._release_reply_gate(key)
        async for event in self._drain_queued(message, key):
            yield event
        yield MessageEvent.completed()


def save_transcripts(processor: Agent3Processor) -> None:
    """Write a final trajectory.md per session (debug aid)."""
    for key, messages in processor._histories.items():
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


async def _deliver_push(manager: Any, job: CronJob, text: str) -> bool:
    """Push a scheduled-task answer back to the conversation that created it."""
    from octop_gateway.models import ChannelSubject

    channel = manager.get_channel(job.channel_id) if manager else None
    if channel is None or not job.subject:
        log.warning(
            "cron %s: no channel/subject to deliver (channel_id=%r)", job.id, job.channel_id
        )
        return False
    await channel.push_text(ChannelSubject(**job.subject), text)
    return True


# strong references to in-flight cron tasks (asyncio only keeps weak ones)
_cron_tasks: set[asyncio.Task[Any]] = set()


async def _run_cron_job(processor: Agent3Processor, manager: Any, job: CronJob) -> None:
    log.info("cron fire %s (%s) session=%s", job.id, job.schedule, job.session_key)
    try:
        answer = await asyncio.to_thread(processor._run_turn, job.session_key, job.prompt)
    except Exception:
        log.exception("cron %s failed", job.id)
        answer = "（定时任务执行出错，详见网关日志）"
    try:
        ok = await _deliver_push(manager, job, f"⏰ 定时任务 {job.id}\n{answer}")
        log.info("cron %s delivered=%s", job.id, ok)
    except Exception:
        log.exception("cron %s delivery failed", job.id)
    restart.flush_pending_restart()


async def _cron_loop(processor: Agent3Processor, manager: Any, tick: float = 15.0) -> None:
    """Poll the cron store and fire due jobs (runs inside the gateway event loop)."""
    store = processor.cron_store
    if store is None:
        return
    log.info("cron loop started (%d job(s))", len(store.list()))
    st = switch.paused()
    if st is not None:
        log.warning("kill switch is paused: %s", switch.describe(st).replace("\n", " "))
    while True:
        try:
            store.refresh()
            due = store.due()
            if due:
                paused = switch.paused()
                for job in due:
                    # mark_run() even when paused: next_run must advance, otherwise every
                    # missed job would fire in a burst the moment the switch is resumed
                    store.mark_run(job)
                    if paused is not None:
                        log.info(
                            "cron %s skipped — paused (%s)", job.id, paused.reason or "no reason"
                        )
                        continue
                    task = asyncio.create_task(_run_cron_job(processor, manager, job))
                    _cron_tasks.add(task)
                    task.add_done_callback(_cron_tasks.discard)
        except Exception:
            log.exception("cron loop error")
        await asyncio.sleep(tick)


def skill_curator_enabled() -> bool:
    from ..infra import config

    return config.curator_enabled()


def skill_curator_interval_hours() -> float:
    from ..infra import config

    return config.curator_interval_hours()


def _skill_curator_tick(processor: Any, *, now: float | None = None) -> dict[str, Any] | None:
    """Run one auto-curator check for a processor; skip when a turn is active."""
    from ..core import skills as SK
    from ..infra import config

    engine = getattr(processor, "engine", None)
    if engine is None:
        return None
    any_active = getattr(engine, "any_active", None)
    if callable(any_active) and any_active():
        return None
    idle_hours = config.curator_min_idle_hours()
    if idle_hours > 0:
        sessions_dir = Path(str(getattr(engine, "output_dir", "") or "")) / "sessions"
        newest = 0.0
        if sessions_dir.is_dir():
            for p in sessions_dir.glob("*/*"):
                if p.is_file():
                    try:
                        newest = max(newest, p.stat().st_mtime)
                    except OSError:
                        continue
        if newest and (time.time() if now is None else now) - newest < idle_hours * 3600:
            return None
    root_fn = getattr(engine, "_user_skills_root", None)
    root = root_fn() if callable(root_fn) else config.user_skills_dir()
    if not SK.curator_due(root, skill_curator_interval_hours(), now=now):
        return None
    report = SK.curate_library(
        root,
        stale_days=config.curator_stale_after_days(),
        archive_days=config.curator_archive_after_days(),
        apply=True,
        now=now,
    )
    changed = sum(
        1 for a in report.get("actions", []) if a.get("action") not in {"keep", "pinned_keep"}
    )
    log.info("skill curator auto: tracked=%d changed=%d", len(report.get("actions", [])), changed)
    if config.curator_consolidate():
        try:
            suggestions = SK.consolidate_suggestions(root)
            clusters = suggestions.get("clusters") or []
            if clusters:
                from ..core import llm as LLM

                model = LLM.make_chat_model()
                c_report = SK.apply_llm_consolidation(model, root, model_name=LLM.default_model())
                summary = {
                    "at": round(time.time() if now is None else now, 3),
                    "clusters": len(clusters),
                    "usage": c_report.get("usage", {}),
                    "cost_cny": c_report.get("cost_cny", 0.0),
                    "error": c_report.get("error"),
                }
                report["consolidate"] = summary
                state = SK.read_curator_state(root)
                state["last_consolidate"] = summary
                SK.write_curator_state(root, state)
                log.info(
                    "skill curator consolidate: clusters=%d cost=%.4f error=%s",
                    summary["clusters"],
                    float(summary.get("cost_cny") or 0.0),
                    summary.get("error"),
                )
        except Exception as exc:
            report["consolidate"] = {"error": str(exc)[:200]}
            log.warning("skill curator consolidate failed: %s", exc)
    return report


async def _skill_curator_loop(processors: list[Agent3Processor], tick: float = 60.0) -> None:
    if not skill_curator_enabled():
        return
    log.info("skill curator loop started (interval=%.1fh)", skill_curator_interval_hours())
    while True:
        for proc in processors:
            try:
                _skill_curator_tick(proc)
            except Exception:
                log.exception("skill curator tick failed")
        await asyncio.sleep(tick)


def _prune_old_sessions(processor: Agent3Processor) -> None:
    if processor.retention_days <= 0:
        return
    from ..infra import store as _store

    removed = _store.prune_sessions(processor.output_dir / "sessions", processor.retention_days)
    if removed:
        log.info(
            "pruned %d old session(s) (retention %.1f days)", len(removed), processor.retention_days
        )


RESUMED_TEXT = "▶️ 上一回合被中断，正在从断点继续（已完成的步骤不会重跑）…"
RESUME_FAILED_TEXT = "⚠️ 断点续跑没有成功，请把上一条消息再发一次。"


async def _push_resume(channel: Any, subject: Any, text: str) -> None:
    """Push one resume-related message to the chat (failure is only logged)."""
    try:
        await asyncio.wait_for(channel.push_text(subject, text), timeout=10.0)
    except Exception:
        log.warning("resume message push failed", exc_info=True)


async def _resume_interrupted_turns(
    processor: Any, manager: Any, recovered: list[dict[str, Any]]
) -> int:
    """Continue the turns whose graph checkpoint survived the crash (boot recovery).

    Each resumable record gets ``▶️ …正在从断点继续``, the turn runs in a worker
    thread (``Agent3Processor.resume_turn``) and its answer is pushed to the chat that
    was talking to it.  A turn that keeps dying is not resumed forever
    (``MAX_RESUME_ATTEMPTS``).
    """
    from octop_gateway.models import ChannelSubject

    pending = [r for r in (recovered or []) if r.get("resumable")]
    if not pending:
        return 0
    chats = notices.recent_chats(
        processor.output_dir, max_age_s=notices.RECENT_MAX_AGE_S, limit=notices.MAX_CHATS
    )
    resumed = 0
    for rec in pending:
        key = str(rec.get("session") or "")
        row = next((c for c in chats if str(c.get("session") or "") == key), None)
        channel = subject = None
        if row is not None and manager is not None and hasattr(manager, "get_channel"):
            channel = manager.get_channel(str(row.get("channel_id") or ""))
            if channel is not None:
                try:
                    subject = ChannelSubject(**dict(row.get("subject") or {}))
                except Exception:
                    channel = None
        if channel is not None and subject is not None:
            await _push_resume(channel, subject, RESUMED_TEXT)
        try:
            answer = await asyncio.to_thread(processor.resume_turn, key, rec)
        except Exception:
            log.exception("turn resume failed session=%s", key)
            answer = RESUME_FAILED_TEXT
        if channel is not None and subject is not None:
            await _push_resume(channel, subject, answer)
        resumed += 1
    return resumed


def _abort_inflight_for_shutdown(processor: Any) -> None:
    """Cancel active shell commands and ask turns to stop at the next boundary."""
    try:
        from ..core.shell_backends import begin_shutdown

        begin_shutdown()
    except Exception:
        log.exception("shell shutdown cancellation setup failed")
    try:
        aborted = int(processor.engine.abort(None, "gateway shutting down") or 0)
        if aborted:
            log.info("aborted %d in-flight turn(s) for shutdown", aborted)
    except Exception:
        log.exception("in-flight turn abort failed")
    try:
        from ..tools.code_exec import shutdown_kernels

        shutdown_kernels()
    except Exception:
        log.exception("code kernel shutdown failed")


async def run_gateway(  # noqa: PLR0912, PLR0915
    config: dict[str, Any] | GatewayConfig,
    processor: Agent3Processor,
    *,
    a2a: dict[str, Any] | None = None,
    webhook: dict[str, Any] | None = None,
) -> None:
    """Start the ChannelManager with every channel listed in ``config``.

    ``a2a`` (optional) mounts the A2A HTTP server **in this process** on top of the
    same processor/engine (``{"host", "port", "public_url", "token", "token_file"}``),
    so QQ and A2A share one TurnEngine, ledger and session tree.
    """
    import os
    import signal

    logging.basicConfig(
        level=getattr(logging, os.environ.get("AGENT3_GATEWAY_LOG", "INFO").upper(), logging.INFO),
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    from octop_gateway.manager import ChannelManager

    if not isinstance(config, GatewayConfig):
        config = GatewayConfig.from_mapping(config)
    from ..core import secret_scope as _secret_scope

    processors = list(getattr(processor, "processors", None) or [processor])
    is_router = len(processors) > 1 or hasattr(processor, "profiles")
    prev_multiplex = _secret_scope.is_multiplex_active()
    if is_router:
        _secret_scope.set_multiplex_active(True)
        from ..infra import config as _config

        for proc in processors:
            if getattr(proc, "secret_scope_map", None) is None:
                proc.secret_scope_map = dict(os.environ)
            if getattr(proc, "profile_home", None) is None:
                proc.profile_home = _config.agent3_home()
            if getattr(proc, "profile_name", None) is None:
                proc.profile_name = _config.current_profile()
    recovered_by: list[tuple[Any, list[dict[str, Any]]]] = []
    for proc in processors:
        if proc.cron_store is None:
            proc.cron_store = CronStore()
        _prune_old_sessions(proc)
        # crash recovery: a turn whose inflight marker survived the last process died mid-run
        try:
            recovered = proc.engine.recover_interrupted()
        except Exception:
            log.exception("interrupted-turn recovery failed")
            recovered = []
        if recovered:
            log.warning("recovered %d interrupted turn(s) from the previous run", len(recovered))
        recovered_by.append((proc, recovered))

    async def _inbound_handler(channel: Any, message: Any, _dispatch: Any) -> bool:
        try:
            return bool(await processor.handle_pre_lock_inbound(channel, message))
        except Exception:
            log.exception("inbound pre-lock handler failed")
            return False

    manager = ChannelManager(processor=processor, inbound_handler=_inbound_handler)
    log.info("approval replies + mid-run steering: handled pre-lock via inbound_handler")
    for proc in processors:
        proc.manager = manager
        proc._loop = asyncio.get_running_loop()
    a2a_server = None
    if a2a:
        from .a2a import start_background

        a2a_server = start_background(processor, **a2a)
    webhook_server = None
    if webhook:
        from .webhook import start_webhook_background

        webhook_server = start_webhook_background(processor, **webhook)
    await manager.start()
    for spec in config.channels:
        channel_id = await manager.add_channel(
            channel_type=spec.type,
            config=spec.config,
            channel_id=spec.id,
            tenant_id=spec.tenant_id,
        )
        print(f"[gateway] channel added: {spec.type} id={channel_id}")
    print(f"[gateway] running: {len(config.channels)} channel(s); Ctrl-C to stop")
    cron_tasks: list[asyncio.Task[Any]] = []
    for proc in processors:
        store = getattr(proc, "cron_store", None)
        if store is not None:
            log.info("cron store: %s (%d job(s))", store.path, len(store.list()))
            cron_tasks.append(asyncio.create_task(_cron_loop(proc, manager)))
    if skill_curator_enabled():
        cron_tasks.append(asyncio.create_task(_skill_curator_loop(processors)))

    # lifecycle notices: after a restart the chats that were told "restarting" hear "back online";
    # chats whose turn died mid-flight (inflight marker) hear that it was interrupted
    async def _online_after_boot() -> None:
        await asyncio.sleep(2.0)
        for proc, recovered in recovered_by:
            try:
                sent = await notices.send_online_notice(proc.output_dir, manager)
                if sent:
                    log.info("online notice sent to %d chat(s)", sent)
            except Exception:
                log.exception("online notice failed")
            try:
                resumed = await _resume_interrupted_turns(proc, manager, recovered)
                if resumed:
                    log.info("resumed %d interrupted turn(s) from the graph checkpoint", resumed)
            except Exception:
                log.exception("interrupted-turn resume failed")
            try:
                n = await notices.send_interrupted_notices(
                    proc.output_dir, manager, [r for r in recovered if not r.get("resumable")]
                )
                if n:
                    log.info("interrupted-turn notice sent to %d chat(s)", n)
            except Exception:
                log.exception("interrupted-turn notice failed")

    online_task = asyncio.create_task(_online_after_boot())

    # SIGTERM/SIGINT: graceful stop — notify recent chats before going down
    stop_event = asyncio.Event()
    loop = asyncio.get_running_loop()
    for _sig in (signal.SIGTERM, signal.SIGINT):
        try:
            loop.add_signal_handler(_sig, stop_event.set)
        except (NotImplementedError, RuntimeError, ValueError):
            pass
    try:
        await stop_event.wait()
    finally:
        for proc in processors:
            _abort_inflight_for_shutdown(proc)
        online_task.cancel()
        for proc in processors:
            try:
                sent = await asyncio.wait_for(
                    notices.send_shutdown_notice(proc.output_dir, manager), timeout=20.0
                )
                if sent:
                    log.info("shutdown notice sent to %d chat(s)", sent)
            except Exception:
                log.exception("shutdown notice failed")
        for task in cron_tasks:
            task.cancel()
        stop = getattr(manager, "stop", None)
        if stop is not None:
            try:
                await asyncio.wait_for(stop(), timeout=10.0)
            except Exception:
                log.exception("channel manager stop failed")
        if a2a_server is not None:
            try:
                a2a_server.shutdown()
                a2a_server.server_close()
            except Exception:
                log.exception("a2a server shutdown failed")
        if webhook_server is not None:
            webhook_server.stop()
        for proc in processors:
            save_transcripts(proc)
        if is_router:
            _secret_scope.set_multiplex_active(prev_multiplex)
        try:
            from ..core.shell_backends import reset_shutdown

            reset_shutdown()
        except Exception:
            log.exception("shell shutdown reset failed")
