"""IM gateway for agent³: octop-gateway ChannelManager + an agent³ message processor.

``octop-gateway`` normalises 10+ IM platforms into ``InboundMessage`` objects and
calls our ``MessageProcessor`` — an async generator that yields ``MessageEvent``
objects.  Each IM conversation (channel + subject) maps to one agent³ session:
its own workspace + conversation history, with harness, memory tools and the
security policy applied exactly as in ``agent3 chat``.
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import logging
import mimetypes
import threading
import time
from pathlib import Path
from time import monotonic
from typing import Any, AsyncIterator

from .cron import CronJob, CronStore, make_cron_tools
from .llm import cost_cny, default_model, make_chat_model

log = logging.getLogger("agent3.gateway")
from .substrate import (  # noqa: E402
    CHAT_BASE_PROMPT,
    DeepAgentsSubstrate,
    _usage_from_messages,
    fingerprint_tree,
    render_trajectory,
)

#: repository root (agent3's own source code — readable/editable by the IM agent)
REPO_ROOT = Path(__file__).resolve().parents[2]
#: default self-harness shipped with the repo (systemprompt.md + skills/)
DEFAULT_SELF_DIR = REPO_ROOT / "self"
#: the python venv that runs agent3 (lets the agent run `pytest` on its own tests)
DEFAULT_VENV_BIN = Path("/data/envs/agent3/bin")


APPROVE_WORDS = frozenset(
    {"approve", "/approve", "y", "yes", "ok", "okay", "同意", "允许", "批准", "可以", "好的", "好", "行"}
)
DENY_WORDS = frozenset(
    {"deny", "/deny", "n", "no", "拒绝", "不同意", "不要", "不行", "取消", "cancel", "stop"}
)


#: Explicit command forms of the approval reply.  With nothing pending they get a
#: canned notice instead of being routed to the model (which would burn a turn).
APPROVAL_COMMANDS = frozenset({"/approve", "/deny", "approve", "deny"})


def is_approval_command(text: str) -> bool:
    """``True`` when the whole message is a bare /approve or /deny command."""
    return str(text or "").strip().lower().strip("。!！. ") in APPROVAL_COMMANDS


def parse_approval(text: str) -> bool | None:
    """``True`` = approve, ``False`` = deny, ``None`` = not an answer."""
    t = str(text or "").strip().lower().strip("。!！. ")
    if t in APPROVE_WORDS:
        return True
    if t in DENY_WORDS:
        return False
    return None


class PendingApproval:
    """One security ``ask`` waiting for the user's chat reply."""

    def __init__(self, tool: str, args: dict[str, Any], reason: str) -> None:
        self.tool = tool
        self.args = args or {}
        self.reason = reason
        self.event = threading.Event()
        self.approved: bool | None = None

    def summary(self) -> str:
        return f"· 工具：`{self.tool}`\n· 参数：`{json.dumps(self.args, ensure_ascii=False)[:400]}`\n· 原因：{self.reason}"


def split_media_mentions(answer: str) -> tuple[str, list[Path]]:
    """Pull ``MEDIA:/abs/path`` lines out of an assistant answer (attachment convention)."""
    keep: list[str] = []
    media: list[Path] = []
    for line in answer.splitlines():
        stripped = line.strip()
        if stripped.startswith("MEDIA:"):
            candidate = Path(stripped[len("MEDIA:") :].strip()).expanduser()
            if candidate.is_file():
                media.append(candidate)
                continue
        keep.append(line)
    return "\n".join(keep).strip(), media


def _mime_ext(mime: str) -> str:
    return mimetypes.guess_extension(mime or "") or ".png"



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
        cron_store: CronStore | None = None,
        allow_paths: list[Path] | None = None,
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
        self.cron_store = cron_store
        if allow_paths is None:
            allow_paths = [REPO_ROOT, *([DEFAULT_VENV_BIN] if DEFAULT_VENV_BIN.is_dir() else [])]
        self.allow_paths = list(allow_paths)
        self._session_meta: dict[str, dict[str, Any]] = {}
        # interactive approval (security "ask") over the IM channel
        self.manager: Any = None
        self._loop: asyncio.AbstractEventLoop | None = None
        self._approvals: dict[str, PendingApproval] = {}
        import os

        self.approval_timeout = float(os.environ.get("AGENT3_APPROVAL_TIMEOUT", "300"))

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
            sub = DeepAgentsSubstrate(
                model=make_chat_model(self.model),
                memory_bank=self.memory_bank,
                memory_autosave=self.memory_autosave,
                security=self.security,
                approver=self._make_approver(key),
                allow_paths=self.allow_paths,
            )
            self._subs[key] = sub
        return sub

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

    # -- chat approval ---------------------------------------------------------
    def _make_approver(self, key: str):
        """Approver callback: --yes approves everything; otherwise ask in chat and wait for a reply."""
        if self.auto_approve:
            return lambda tool, args, reason: True

        def _ask(tool: str, args: dict[str, Any], reason: str) -> bool:
            if self.manager is None or self._loop is None:
                return False
            meta = self._session_meta.get(key) or {}
            if not meta.get("channel_id") or not meta.get("subject"):
                return False
            req = PendingApproval(tool, args, reason)
            self._approvals[key] = req
            try:
                asyncio.run_coroutine_threadsafe(
                    self._send_approval_prompt(meta["channel_id"], meta["subject"], req), self._loop
                )
                log.info("approval requested session=%s tool=%s", key, tool)
                answered = req.event.wait(self.approval_timeout)
            finally:
                self._approvals.pop(key, None)
            if not answered:
                log.info("approval timeout session=%s tool=%s", key, tool)
                return False
            log.info("approval answered session=%s tool=%s approved=%s", key, tool, req.approved)
            return bool(req.approved)

        return _ask

    async def _send_approval_prompt(self, channel_id: str, subject: dict[str, Any], req: PendingApproval) -> None:
        from octop_gateway.models import ChannelSubject

        channel = self.manager.get_channel(channel_id) if self.manager is not None else None
        if channel is None:
            log.warning("approval: no channel %r to ask", channel_id)
            return
        text = (
            "⚠️ 需要你确认一个操作：\n"
            f"{req.summary()}\n\n"
            f"回复 /approve 或「同意」执行；/deny 或「拒绝」取消（{int(self.approval_timeout)} 秒内有效）。"
        )
        try:
            await channel.push_text(ChannelSubject(**subject), text)
        except Exception:  # noqa: BLE001
            log.exception("approval prompt push failed channel=%s", channel_id)

    def _extra_tools(self, key: str) -> list[Any]:
        """Session-scoped extra tools: cron (if a store is attached) + session_search/read."""
        from .sessions import make_session_tools

        tools = list(self._cron_tools(key) or [])
        dirs = [self.output_dir / "sessions"]
        for extra in (REPO_ROOT / "gateway_runs" / "sessions", REPO_ROOT / "a2a_runs" / "sessions"):
            if extra.is_dir() and extra not in dirs:
                dirs.append(extra)
        tools += make_session_tools(dirs, default_session=key)
        return tools

    def _harness_snapshot(self, ws: Path) -> str:
        """Fingerprint the whole harness (systemprompt.md, skills/, notes) for hot reload."""
        return fingerprint_tree(ws)

    def _inbound_images(self, message: Any, key: str) -> list[Path]:
        """Save image parts of an inbound message under <session>/images/ and return the paths."""
        parts = getattr(message, "content", None) or []
        saved: list[Path] = []
        for part in parts:
            if getattr(part, "type", "") != "image":
                continue
            data = getattr(part, "data", None)
            url = getattr(part, "url", "") or ""
            local_path = getattr(part, "local_path", None)
            mime = getattr(part, "mime_type", "") or "image/png"
            raw: bytes | None = None
            try:
                if data:
                    raw = base64.b64decode(data)
                elif local_path and Path(local_path).is_file():
                    raw = Path(local_path).read_bytes()
                    mime = mimetypes.guess_type(local_path)[0] or mime
                elif url:
                    import httpx

                    resp = httpx.get(url, follow_redirects=True, timeout=30.0)
                    resp.raise_for_status()
                    raw = resp.content
                    mime = resp.headers.get("content-type", mime).split(";")[0] or mime
            except Exception:  # noqa: BLE001
                log.exception("image download failed session=%s url=%.80s", key, url)
                continue
            if not raw:
                continue
            img_dir = self.session_dir(key) / "images"
            img_dir.mkdir(parents=True, exist_ok=True)
            digest = hashlib.sha1(raw).hexdigest()[:12]
            target = img_dir / f"img-{digest}{_mime_ext(mime)}"
            if not target.exists():
                target.write_bytes(raw)
            saved.append(target.resolve())
            log.info("inbound image session=%s path=%s bytes=%d mime=%s", key, target, len(raw), mime)
        return saved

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
            agent = sub.build(ws, memory_context=memory_context, extra_tools=self._extra_tools(key))
            self._agents[key] = agent
            self._prompts[key] = snapshot
        elif self._prompts.get(key) != snapshot:
            # the agent (or the user) edited its harness (prompt/skills) — reload it now
            log.info("harness changed session=%s — rebuilding agent", key)
            agent = sub.build(ws, memory_context=self._mem_ctx.get(key), extra_tools=self._extra_tools(key))
            self._agents[key] = agent
            self._prompts[key] = snapshot

        history = self._histories.get(key)
        if history is None:
            history = self._load_history(key)
            if history:
                self._turns.setdefault(key, len(history) // 2)
                log.info("restored history session=%s messages=%d", key, len(history))
        from .hooks import dispatch as _dispatch_hooks

        hook_pre = _dispatch_hooks("UserPromptSubmit", {"prompt": text}, ws)
        if hook_pre.blocked:
            return f"Blocked by hook (UserPromptSubmit): {hook_pre.reason}"
        hook_note = hook_pre.text()
        prompt_text = f"[hook context] {hook_note}\n\n{text}" if hook_note else text
        prior_len = len(history)
        history = history + [{"role": "user", "content": prompt_text}]
        result = agent.invoke({"messages": history}, {"recursion_limit": 150})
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
        pending = self._approvals.get(key)
        if pending is not None and not pending.event.is_set():
            verdict = parse_approval(text)
            if verdict is None:
                yield MessageEvent.text(
                    "⏳ 还有一条待确认的操作：\n" + pending.summary() + "\n请回复 /approve（同意）或 /deny（拒绝）。"
                )
                yield MessageEvent.completed()
                return
            pending.approved = verdict
            pending.event.set()
            yield MessageEvent.text("✅ 已同意，正在继续执行…" if verdict else "❌ 已拒绝，操作已取消。")
            yield MessageEvent.completed()
            return
        if is_approval_command(text):
            yield MessageEvent.text("当前没有待确认的操作。")
            yield MessageEvent.completed()
            return
        images = self._inbound_images(message, key)
        if images:
            notes = "\n".join(
                f"[用户发送了图片，已保存到 {p} — 调用 vision_analyze(image='{p}', question='...') 查看]"
                for p in images
            )
            text = (text + "\n" + notes).strip() if text else notes
        if not text:
            yield MessageEvent.text("（收到空消息）")
            yield MessageEvent.completed()
            return
        subject = getattr(message, "channel_subject", None)
        if subject is not None:
            from dataclasses import asdict

            self._session_meta[key] = {
                "channel_id": str(getattr(message, "channel_id", "") or ""),
                "subject": asdict(subject),
            }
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
        body, media = split_media_mentions(answer)
        if body or not media:
            yield MessageEvent.text(body or "(no answer)")
        from octop_gateway.models import AudioContent, FileContent, ImageContent

        for path in media[:3]:
            try:
                mime = mimetypes.guess_type(str(path))[0] or "application/octet-stream"
                payload = base64.b64encode(path.read_bytes()).decode()
                if mime.startswith("image/"):
                    part: Any = ImageContent(data=payload, mime_type=mime)
                elif mime.startswith("audio/"):
                    part = AudioContent(data=payload, mime_type=mime)
                else:
                    part = FileContent(data=payload, mime_type=mime, filename=path.name)
                log.info("outbound media session=%s path=%s bytes=%d mime=%s", key, path, path.stat().st_size, mime)
                yield MessageEvent(content=[part])
            except Exception:  # noqa: BLE001
                log.exception("outbound media failed session=%s path=%s", key, path)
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


async def _deliver_push(manager: Any, job: CronJob, text: str) -> bool:
    """Push a scheduled-task answer back to the conversation that created it."""
    from octop_gateway.models import ChannelSubject

    channel = manager.get_channel(job.channel_id) if manager else None
    if channel is None or not job.subject:
        log.warning("cron %s: no channel/subject to deliver (channel_id=%r)", job.id, job.channel_id)
        return False
    await channel.push_text(ChannelSubject(**job.subject), text)
    return True


async def _run_cron_job(processor: Agent3Processor, manager: Any, job: CronJob) -> None:
    log.info("cron fire %s (%s) session=%s", job.id, job.schedule, job.session_key)
    try:
        answer = await asyncio.to_thread(processor._run_turn, job.session_key, job.prompt)  # noqa: SLF001
    except Exception:  # noqa: BLE001
        log.exception("cron %s failed", job.id)
        answer = "（定时任务执行出错，详见网关日志）"
    try:
        ok = await _deliver_push(manager, job, f"⏰ 定时任务 {job.id}\n{answer}")
        log.info("cron %s delivered=%s", job.id, ok)
    except Exception:  # noqa: BLE001
        log.exception("cron %s delivery failed", job.id)


async def _cron_loop(processor: Agent3Processor, manager: Any, tick: float = 15.0) -> None:
    """Poll the cron store and fire due jobs (runs inside the gateway event loop)."""
    store = processor.cron_store
    if store is None:
        return
    log.info("cron loop started (%d job(s))", len(store.list()))
    while True:
        try:
            store.refresh()
            for job in store.due():
                store.mark_run(job)
                asyncio.create_task(_run_cron_job(processor, manager, job))
        except Exception:  # noqa: BLE001
            log.exception("cron loop error")
        await asyncio.sleep(tick)


async def run_gateway(config: dict[str, Any], processor: Agent3Processor) -> None:
    """Start the ChannelManager with every channel listed in ``config``."""
    import logging
    import os

    logging.basicConfig(
        level=getattr(logging, os.environ.get("AGENT3_GATEWAY_LOG", "INFO").upper(), logging.INFO),
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    import logging as _logging

    from octop_gateway.manager import ChannelManager

    _log = _logging.getLogger("agent3.gateway")
    if processor.cron_store is None:
        processor.cron_store = CronStore()
    manager = ChannelManager(processor=processor)
    processor.manager = manager
    processor._loop = asyncio.get_running_loop()  # noqa: SLF001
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
    _log.info("cron store: %s (%d job(s))", processor.cron_store.path, len(processor.cron_store.list()))
    cron_task = asyncio.create_task(_cron_loop(processor, manager))
    try:
        await asyncio.Event().wait()
    finally:
        cron_task.cancel()
        save_transcripts(processor)
