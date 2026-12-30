"""ACP (Agent Client Protocol) server for agent³ — editor clients over stdio.

Implements the agent side of ACP v1 (``agent-client-protocol`` SDK) on top of the
same :class:`Agent3Processor`/``TurnEngine`` used by the IM gateway and the web UI
so sessions, history, ledger, security mode, hooks and the user's ``self/`` harness
behave identically.

Agent methods:

* ``initialize``  → protocol v1, prompt capabilities (text + image box), no auth
* ``new_session`` → one ACP session per client (key ``acp:<sessionId>``); the
  client ``cwd`` is added to the security allow-list for that session, and
  ``mcpServers`` (stdio + streamable-HTTP) become extra tools for that session only
* ``load_session`` → re-attach an existing ``acp:<sessionId>`` session (history
  loaded from disk) and replay it as ``user_message_chunk`` / ``agent_message_chunk``
* ``list_sessions`` → ACP sessions persisted under the output dir (cwd filter aware)
* ``resume_session`` → re-attach an existing session for prompting without replaying history
* ``prompt``      → runs one turn in a worker thread, streams ``session/update``
  chunks (``agent_message_chunk``), returns ``stopReason``; text blocks are joined,
  image blocks (base64) are saved under ``<session>/images/`` and surfaced to the
  model as vision notes (same convention as the IM gateway)
* ``cancel``      → marks the session cancelled; a pending permission ask is
  aborted → the prompt returns ``stopReason: "cancelled"``

Security ``ask`` decisions are sent to the client as ACP
``session/request_permission`` requests (allow_once / reject_once); timeout =
deny (fail-closed).  ``--yes`` auto-approves instead.
"""

from __future__ import annotations

import asyncio
import logging
import threading
import uuid
from pathlib import Path
from typing import Any

from acp import PROTOCOL_VERSION, Agent, RequestError

log = logging.getLogger("agent3.acp")

CHUNK_CHARS = 1200


def _block_attr(block: Any, name: str, default: Any = None) -> Any:
    """Read a prompt block field from either a pydantic object or a raw dict (snake or camel case)."""
    parts = name.split("_")
    camel = parts[0] + "".join(p.title() for p in parts[1:]) if len(parts) > 1 else name
    if isinstance(block, dict):
        for key in (name, camel, name.replace("_", "")):
            if key in block:
                return block[key]
        return default
    for key in (name, camel):
        value = getattr(block, key, None)
        if value is not None:
            return value
    return default


def _save_image_block(block: Any, images_dir: Path) -> Path | None:
    """Decode one ACP image content block and save it under ``images_dir``."""
    import base64
    import hashlib

    from ..infra import http
    from .media import mime_ext

    data = _block_attr(block, "data")
    if not data or not isinstance(data, str):
        return None
    mime = str(_block_attr(block, "mime_type") or _block_attr(block, "mimeType") or "image/png")
    try:
        raw = base64.b64decode(data, validate=False)
    except Exception:  # noqa: BLE001
        return None
    if not raw:
        return None
    images_dir.mkdir(parents=True, exist_ok=True)
    digest = hashlib.sha1(raw).hexdigest()[:12]
    target = images_dir / f"img-{digest}{mime_ext(mime)}"
    if not target.exists():
        http.save_bytes(target, raw)
    return target.resolve()


def _chunk_text(text: str, size: int = CHUNK_CHARS) -> list[str]:
    if not text:
        return []
    return [text[i : i + size] for i in range(0, len(text), size)]


def _message_text(message: Any) -> tuple[str, str]:
    """``(text, role)`` of one stored history message (dict or LangChain message); role is user/assistant."""
    if isinstance(message, dict):
        content, raw_role = message.get("content"), message.get("role")
    else:
        content, raw_role = getattr(message, "content", ""), getattr(message, "type", "")
    if isinstance(content, list):
        parts = []
        for block in content:
            parts.append(
                str(block.get("text") or "")
                if isinstance(block, dict)
                else str(getattr(block, "text", "") or "")
            )
        content = "\n".join(p for p in parts if p)
    text = str(content or "").strip()
    role = (
        "user"
        if raw_role in ("user", "human")
        else "assistant"
        if raw_role in ("assistant", "ai")
        else ""
    )
    return text, role


def _write_acp_meta(session_dir: Path, session_id: str, cwd: str) -> None:
    """Persist the ACP-side session metadata (cwd) next to the turn store's session files."""
    import time

    from ..infra import store

    resolved = ""
    try:
        resolved = str(Path(cwd).expanduser().resolve()) if cwd else ""
    except Exception:  # noqa: BLE001
        resolved = str(cwd or "")
    try:
        store.atomic_write_json(
            Path(session_dir) / "acp.json",
            {"session_id": session_id, "cwd": resolved, "updated_at": round(time.time(), 3)},
        )
    except Exception:  # noqa: BLE001
        log.exception("failed to persist ACP session metadata for %s", session_id)


def _read_acp_meta(session_dir: Path) -> dict[str, Any]:
    import json

    try:
        doc = json.loads((Path(session_dir) / "acp.json").read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return {}
    return doc if isinstance(doc, dict) else {}


def _mcp_specs_from_acp(mcp_servers: Any) -> tuple[list[Any], list[str]]:
    """Convert ACP ``session/new.mcpServers`` entries to agent3 McpServer specs.

    Returns ``(specs, skipped)`` where ``skipped`` holds short labels for entries that
    cannot be served (SSE transport, ACP-transport servers, malformed entries).
    """
    from ..tools.mcp import McpServer

    specs: list[Any] = []
    skipped: list[str] = []
    for entry in mcp_servers or []:
        try:
            name = str(_block_attr(entry, "name") or "").strip()
            btype = str(_block_attr(entry, "type") or "").strip().lower()
            command = str(_block_attr(entry, "command") or "").strip()
            url = str(_block_attr(entry, "url") or "").strip()
            if btype == "sse":
                skipped.append(f"{name or '?'}(sse-unsupported)")
                continue
            if btype == "acp":
                skipped.append(f"{name or '?'}(acp-transport-unsupported)")
                continue
            if command:
                env: dict[str, str] = {}
                for item in _block_attr(entry, "env") or []:
                    if isinstance(item, dict):
                        env[str(item.get("name") or "")] = str(item.get("value") or "")
                    else:
                        env[str(getattr(item, "name", "") or "")] = str(
                            getattr(item, "value", "") or ""
                        )
                env.pop("", None)
                args = [str(a) for a in (_block_attr(entry, "args") or [])]
                specs.append(
                    McpServer(
                        name=name or command.rsplit("/", 1)[-1], command=command, args=args, env=env
                    )
                )
                continue
            if url and btype in ("", "http"):
                headers: dict[str, str] = {}
                for item in _block_attr(entry, "headers") or []:
                    if isinstance(item, dict):
                        headers[str(item.get("name") or "")] = str(item.get("value") or "")
                    else:
                        headers[str(getattr(item, "name", "") or "")] = str(
                            getattr(item, "value", "") or ""
                        )
                headers.pop("", None)
                specs.append(McpServer(name=name or url, url=url, headers=headers))
                continue
            skipped.append(f"{name or '?'}(missing-url-or-command)")
        except Exception:  # noqa: BLE001
            skipped.append("malformed")
    return specs, skipped


class AcpApprover:
    """Approver that asks the ACP client via ``session/request_permission``.

    Called from the turn's worker thread; the request runs on the event loop that
    serves the ACP connection.  Timeout / client error / cancel → deny.
    """

    def __init__(self, timeout: float = 300.0) -> None:
        self.timeout = timeout
        self._conn: Any = None
        self._loop: asyncio.AbstractEventLoop | None = None
        self._session_id = ""
        self._pending: Any = None
        self._lock = threading.Lock()

    def bind(self, conn: Any, loop: asyncio.AbstractEventLoop, session_id: str) -> None:
        self._conn = conn
        self._loop = loop
        self._session_id = session_id

    def cancel(self, session_id: str | None = None) -> None:  # noqa: ARG002
        with self._lock:
            fut = self._pending
        if fut is not None:
            fut.cancel()

    def ask(self, tool: str, args: dict[str, Any], reason: str) -> bool:
        conn, loop, sid = self._conn, self._loop, self._session_id
        if conn is None or loop is None:
            return False
        from acp.schema import PermissionOption, ToolCallUpdate

        options = [
            PermissionOption(option_id="allow", name="允许本次", kind="allow_once"),
            PermissionOption(option_id="reject", name="拒绝", kind="reject_once"),
        ]
        tool_call = ToolCallUpdate(
            tool_call_id=f"agent3-sec-{uuid.uuid4().hex[:8]}",
            kind="execute",
            title=f"{tool}: {str(args)[:160]}",
            raw_input=args if isinstance(args, dict) else {},
        )
        try:
            coro = conn.request_permission(session_id=sid, tool_call=tool_call, options=options)
            fut = asyncio.run_coroutine_threadsafe(coro, loop)
        except Exception as exc:  # noqa: BLE001
            log.warning("permission request could not be sent: %s", exc)
            return False
        with self._lock:
            self._pending = fut
        try:
            resp = fut.result(timeout=self.timeout)
        except Exception as exc:  # noqa: BLE001  (timeout / cancelled / transport error)
            log.info("permission not granted (%s): %s", tool, exc)
            return False
        finally:
            with self._lock:
                self._pending = None
        outcome = getattr(resp, "outcome", None)
        selected = getattr(outcome, "outcome", "") == "selected" and getattr(
            outcome, "option_id", ""
        ) in (
            "allow",
            "allow_always",
        )
        log.info("permission %s for %s", "granted" if selected else "denied", tool)
        return bool(selected)


def make_acp_processor(
    *,
    approver: AcpApprover | None = None,
    model: str | None = None,
    memory_bank: str | None = None,
    memory_autosave: bool = False,
    security: str = "standard",
    output_dir: Any = "runs/acp",
    workspace: Any = None,
    harness: Any = None,
    self_dir: Any = None,
    auto_approve: bool = False,
    allow_paths: Any = None,
) -> Any:
    """Build an :class:`Agent3Processor` whose approvals go to the ACP client."""
    from .gateway import Agent3Processor

    class AcpProcessor(Agent3Processor):
        """agent³ processor for ACP: permission asks + per-session cwd allow-list."""

        def __init__(self, **kw: Any) -> None:
            super().__init__(**kw)
            self._cwds: dict[str, Path] = {}
            self._mcp_specs: dict[str, list[Any]] = {}

        def register_mcp_servers(self, key: str, servers: list[Any]) -> None:
            """MCP servers supplied by the ACP client for this session only."""
            self._mcp_specs[key] = list(servers or [])
            log.info("acp mcp servers session=%s count=%d", key, len(self._mcp_specs[key]))

        def _extra_tools(self, key: str) -> list[Any]:
            tools = list(super()._extra_tools(key))
            specs = self._mcp_specs.get(key)
            if specs:
                from ..tools.mcp import make_mcp_tools

                try:
                    tools += make_mcp_tools(servers=specs)
                except Exception:  # noqa: BLE001  (bad MCP server must not break the turn)
                    log.exception("acp mcp servers failed session=%s", key)
            return tools

        def register_cwd(self, key: str, cwd: str) -> None:
            try:
                p = Path(cwd).expanduser().resolve()
            except Exception:  # noqa: BLE001
                return
            if p.is_dir():
                self._cwds[key] = p

        def _make_approver(self, key: str):  # noqa: ARG002
            if self.auto_approve:
                return lambda tool, args, reason: True
            if approver is None:
                return lambda tool, args, reason: False
            return approver.ask

        def _allow_paths_for(self, key: str) -> list[Path]:
            allow = list(self.engine.allow_paths)
            cwd = self._cwds.get(key)
            if cwd is not None and cwd not in allow:
                allow.append(cwd)
            return allow

    proc = AcpProcessor(
        model=model,
        memory_bank=memory_bank,
        memory_autosave=memory_autosave,
        security=security,
        output_dir=output_dir,
        workspace=workspace,
        harness=harness,
        self_dir=self_dir,
        auto_approve=auto_approve,
        allow_paths=allow_paths,
    )
    return proc


class AcpAgent(Agent):
    """ACP agent implementation over an :class:`Agent3Processor`."""

    def __init__(self, processor: Any) -> None:
        self.processor = processor
        self._conn: Any = None
        self._sessions: dict[str, dict[str, Any]] = {}
        self._counter = 0
        self._cancelled: set[str] = set()
        self.approver: AcpApprover | None = getattr(processor, "acp_approver", None)

    # -- connection -------------------------------------------------------------
    def on_connect(self, conn: Any) -> None:
        self._conn = conn

    # -- ACP methods ------------------------------------------------------------
    async def initialize(
        self,
        protocol_version: int,
        client_capabilities: Any = None,  # noqa: ARG002
        client_info: Any = None,
        **kwargs: Any,  # noqa: ARG002
    ) -> Any:
        from acp.schema import (
            AgentCapabilities,
            Implementation,
            InitializeResponse,
            McpCapabilities,
            PromptCapabilities,
            SessionCapabilities,
            SessionListCapabilities,
            SessionResumeCapabilities,
        )

        from .. import __version__

        log.info(
            "initialize client_protocol=%s client=%s",
            protocol_version,
            getattr(client_info, "name", "") or "",
        )
        return InitializeResponse(
            protocol_version=PROTOCOL_VERSION,
            agent_capabilities=AgentCapabilities(
                load_session=True,
                prompt_capabilities=PromptCapabilities(
                    image=True, audio=False, embedded_context=False
                ),
                mcp_capabilities=McpCapabilities(http=True, sse=False, acp=False),
                session_capabilities=SessionCapabilities(
                    list=SessionListCapabilities(), resume=SessionResumeCapabilities()
                ),
            ),
            agent_info=Implementation(name="agent3", version=__version__),
        )

    async def new_session(
        self,
        cwd: str,
        additional_directories: Any = None,  # noqa: ARG002
        mcp_servers: Any = None,
        system_prompt: Any = None,  # noqa: ARG002
        config_options: Any = None,  # noqa: ARG002
        **kwargs: Any,  # noqa: ARG002
    ) -> Any:
        from acp.schema import NewSessionResponse

        self._counter += 1
        sid = f"acp-{self._counter}"
        key = f"acp:{sid}"
        self._sessions[sid] = {"key": key, "cwd": cwd}
        specs, skipped = _mcp_specs_from_acp(mcp_servers)
        if hasattr(self.processor, "register_mcp_servers"):
            self.processor.register_mcp_servers(key, specs)
        try:
            self.processor.engine.workspace_for(key)
            if hasattr(self.processor, "register_cwd"):
                self.processor.register_cwd(key, cwd)
        except Exception:  # noqa: BLE001
            log.exception("new_session setup failed for %s", cwd)
        try:
            _write_acp_meta(self.processor.session_dir(key), sid, cwd)
        except Exception:  # noqa: BLE001
            log.exception("new_session metadata write failed for %s", cwd)
        log.info(
            "session/new id=%s cwd=%s mcp_servers=%d accepted=%d skipped=%s",
            sid,
            cwd,
            len(mcp_servers or []),
            len(specs),
            skipped,
        )
        if skipped:
            log.warning("session/new id=%s ignored mcp servers: %s", sid, ", ".join(skipped))
        return NewSessionResponse(session_id=sid)

    async def load_session(
        self,
        cwd: str,
        session_id: str,
        mcp_servers: Any = None,
        additional_directories: Any = None,  # noqa: ARG002
        system_prompt: Any = None,  # noqa: ARG002
        config_options: Any = None,  # noqa: ARG002
        **kwargs: Any,  # noqa: ARG002
    ) -> Any:
        """Resume an existing ``acp:<sessionId>`` session: register it and replay its history."""
        from acp.schema import (
            AgentMessageChunk,
            LoadSessionResponse,
            TextContentBlock,
            UserMessageChunk,
        )

        key = f"acp:{session_id}"
        session_dir = None
        try:
            session_dir = self.processor.session_dir(key)
        except Exception:  # noqa: BLE001
            session_dir = None
        try:
            history = list(self.processor.engine.load_history(key) or [])
        except Exception:  # noqa: BLE001
            history = []
        if not history and (session_dir is None or not Path(session_dir).is_dir()):
            raise RequestError.session_not_found(session_id)
        self._sessions[session_id] = {"key": key, "cwd": cwd}
        specs, skipped = _mcp_specs_from_acp(mcp_servers)
        if hasattr(self.processor, "register_mcp_servers"):
            self.processor.register_mcp_servers(key, specs)
        self._cancelled.discard(session_id)
        suffix = session_id.rsplit("-", 1)[-1]
        if suffix.isdigit() and int(suffix) > self._counter:
            self._counter = int(suffix)
        try:
            self.processor.engine.workspace_for(key)
            if hasattr(self.processor, "register_cwd"):
                self.processor.register_cwd(key, cwd)
        except Exception:  # noqa: BLE001
            log.exception("load_session setup failed for %s", cwd)
        replayed = 0
        if self._conn is not None:
            for message in history:
                text, role = _message_text(message)
                if not text or not role:
                    continue
                chunk = (UserMessageChunk if role == "user" else AgentMessageChunk)(
                    content=TextContentBlock(text=text)
                )
                await self._conn.session_update(session_id=session_id, update=chunk)
                replayed += 1
        try:
            _write_acp_meta(self.processor.session_dir(key), session_id, cwd)
        except Exception:  # noqa: BLE001
            log.exception("load_session metadata write failed for %s", cwd)
        log.info(
            "session/load id=%s cwd=%s messages=%d replayed=%d mcp_servers=%d accepted=%d skipped=%s",
            session_id,
            cwd,
            len(history),
            replayed,
            len(mcp_servers or []),
            len(specs),
            skipped,
        )
        return LoadSessionResponse()

    async def resume_session(
        self,
        session_id: str,
        cwd: str,
        additional_directories: Any = None,  # noqa: ARG002
        mcp_servers: Any = None,
        system_prompt: Any = None,  # noqa: ARG002
        config_options: Any = None,  # noqa: ARG002
        **kwargs: Any,  # noqa: ARG002
    ) -> Any:
        """Re-attach an existing ``acp:<sessionId>`` session without replaying its history."""
        from acp.schema import ResumeSessionResponse

        key = f"acp:{session_id}"
        session_dir = None
        try:
            session_dir = self.processor.session_dir(key)
        except Exception:  # noqa: BLE001
            session_dir = None
        try:
            history = list(self.processor.engine.load_history(key) or [])
        except Exception:  # noqa: BLE001
            history = []
        if not history and (session_dir is None or not Path(session_dir).is_dir()):
            raise RequestError.session_not_found(session_id)
        self._sessions[session_id] = {"key": key, "cwd": cwd}
        specs, skipped = _mcp_specs_from_acp(mcp_servers)
        if hasattr(self.processor, "register_mcp_servers"):
            self.processor.register_mcp_servers(key, specs)
        self._cancelled.discard(session_id)
        suffix = session_id.rsplit("-", 1)[-1]
        if suffix.isdigit() and int(suffix) > self._counter:
            self._counter = int(suffix)
        try:
            self.processor.engine.workspace_for(key)
            if hasattr(self.processor, "register_cwd"):
                self.processor.register_cwd(key, cwd)
        except Exception:  # noqa: BLE001
            log.exception("resume_session setup failed for %s", cwd)
        try:
            _write_acp_meta(self.processor.session_dir(key), session_id, cwd)
        except Exception:  # noqa: BLE001
            log.exception("resume_session metadata write failed for %s", cwd)
        log.info(
            "session/resume id=%s cwd=%s messages=%d mcp_servers=%d accepted=%d skipped=%s",
            session_id,
            cwd,
            len(history),
            len(mcp_servers or []),
            len(specs),
            skipped,
        )
        if skipped:
            log.warning(
                "session/resume id=%s ignored mcp servers: %s", session_id, ", ".join(skipped)
            )
        return ResumeSessionResponse()

    async def list_sessions(
        self,
        cwd: str | None = None,
        cursor: str | None = None,  # noqa: ARG002
        archived: Any = None,
        **kwargs: Any,  # noqa: ARG002
    ) -> Any:
        """Return the ACP sessions stored under this processor's output dir (newest first)."""
        from acp.schema import ListSessionsResponse, SessionInfo

        base = getattr(self.processor, "output_dir", None)
        if base is None:
            base = getattr(getattr(self.processor, "engine", None), "output_dir", None)
        sessions: list[Any] = []
        if not base:
            return ListSessionsResponse(sessions=sessions)
        root = Path(base) / "sessions"
        if not root.is_dir():
            return ListSessionsResponse(sessions=sessions)
        want_archived = str(archived or "").strip().lower()
        if want_archived == "only":
            return ListSessionsResponse(sessions=sessions)  # agent³ has no archive flag
        wanted_cwd: str | None = None
        if cwd:
            try:
                wanted_cwd = str(Path(cwd).expanduser().resolve())
            except Exception:  # noqa: BLE001
                wanted_cwd = str(cwd)
        rows: list[tuple[float, Any]] = []
        for sd in sorted(root.iterdir()):
            if not sd.is_dir():
                continue
            meta = _read_acp_meta(sd)
            sid = str(meta.get("session_id") or "")
            if not sid:
                continue
            sess_cwd = str(meta.get("cwd") or "")
            if wanted_cwd is not None and sess_cwd != wanted_cwd:
                continue
            updated_ts = 0.0
            try:
                updated_ts = float(meta.get("updated_at") or 0.0)
            except (TypeError, ValueError):
                updated_ts = 0.0
            updated = ""
            if updated_ts:
                import datetime as _dt

                updated = _dt.datetime.fromtimestamp(updated_ts, _dt.timezone.utc).isoformat()
            rows.append(
                (
                    updated_ts,
                    SessionInfo(
                        session_id=sid, cwd=sess_cwd, updated_at=updated or None, archived=False
                    ),
                )
            )
        rows.sort(key=lambda r: r[0], reverse=True)
        return ListSessionsResponse(sessions=[info for _, info in rows])

    async def prompt(self, session_id: str, prompt: list[Any], **kwargs: Any) -> Any:  # noqa: ARG002
        from acp.schema import AgentMessageChunk, PromptResponse, TextContentBlock

        sess = self._sessions.get(session_id)
        if sess is None:
            raise RequestError.invalid_params(
                {"sessionId": session_id, "reason": "unknown session"}
            )
        parts: list[str] = []
        images: list[Path] = []
        for block in prompt or []:
            btype = _block_attr(block, "type")
            if btype == "text":
                parts.append(str(_block_attr(block, "text", "") or ""))
            elif btype == "image":
                try:
                    images_dir = self.processor.session_dir(sess["key"]) / "images"
                except Exception:  # noqa: BLE001
                    log.warning("session_dir unavailable for %s — image block skipped", session_id)
                    continue
                saved = _save_image_block(block, images_dir)
                if saved is not None:
                    images.append(saved)
        text = "\n".join(p for p in parts if p).strip()
        if images:
            notes = "\n".join(
                f"[用户发送了图片，已保存到 {p} — 调用 vision_analyze(image='{p}', question='...') 查看]"
                for p in images
            )
            text = (text + "\n" + notes).strip() if text else notes
        self._cancelled.discard(session_id)
        if self.approver is not None and self._conn is not None:
            self.approver.bind(self._conn, asyncio.get_running_loop(), session_id)
        cwd = str(sess.get("cwd") or "")
        engine_text = f"[ACP client cwd: {cwd}]\n{text}" if cwd and text else text
        try:
            answer = await asyncio.to_thread(
                self.processor.engine.run_turn, sess["key"], engine_text
            )
        except Exception as exc:  # noqa: BLE001
            log.exception("prompt failed session=%s", session_id)
            answer = f"error: {exc}"
        if session_id in self._cancelled:
            log.info("prompt cancelled session=%s", session_id)
            return PromptResponse(stop_reason="cancelled")
        if self._conn is not None:
            for chunk in _chunk_text(str(answer or "")):
                await self._conn.session_update(
                    session_id=session_id,
                    update=AgentMessageChunk(content=TextContentBlock(text=chunk)),
                )
        return PromptResponse(stop_reason="end_turn")

    async def cancel(self, session_id: str, **kwargs: Any) -> None:  # noqa: ARG002
        self._cancelled.add(session_id)
        if self.approver is not None:
            self.approver.cancel(session_id)
        log.info("cancel session=%s", session_id)


async def serve_acp(processor: Any) -> None:
    """Run the ACP agent on stdio until the client disconnects."""
    from acp import run_agent

    agent = AcpAgent(processor)
    await run_agent(agent)


def run_acp_stdio(processor: Any) -> None:
    asyncio.run(serve_acp(processor))
