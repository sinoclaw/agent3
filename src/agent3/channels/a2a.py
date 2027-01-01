"""A2A (Agent-to-Agent protocol v1.0) server for agent³.

Implements the subset Hermes' A2A client uses:

* ``GET /.well-known/agent-card.json`` (and the legacy ``/.well-known/agent.json``)
  — Agent Card, no auth required so peers can discover us.
* ``POST /a2a`` — JSON-RPC 2.0, methods ``SendMessage`` / ``message/send``,
  ``tasks/get``.  Each ``contextId`` maps to one agent³ session
  (session key ``a2a:<contextId>``) so a peer can keep a conversation going.

Auth: ``Authorization: Bearer <token>`` on POST (token from ``--token`` /
``$AGENT3_A2A_TOKEN`` / ``~/.agent3/a2a_token``).  Without a token the server
refuses to bind anything but loopback.
"""

from __future__ import annotations

import hmac
import json
import logging
import os
import re
import threading
import uuid
from datetime import UTC, datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

log = logging.getLogger("agent3.a2a")

PROTOCOL_VERSION = "1.0"
ROLE_AGENT = "ROLE_AGENT"
ROLE_USER = "ROLE_USER"
STATE_COMPLETED = "TASK_STATE_COMPLETED"
STATE_FAILED = "TASK_STATE_FAILED"


def now_iso() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"


def text_part(text: str) -> dict[str, Any]:
    return {"text": text, "mediaType": "text/plain"}


def text_message(role: str, text: str, context_id: str = "") -> dict[str, Any]:
    msg: dict[str, Any] = {"role": role, "parts": [text_part(text)], "messageId": uuid.uuid4().hex}
    if context_id:
        msg["contextId"] = context_id
    return msg


def build_task(task_id: str, context_id: str, state: str, agent_text: str = "") -> dict[str, Any]:
    status: dict[str, Any] = {"state": state, "timestamp": now_iso()}
    task: dict[str, Any] = {"id": task_id, "contextId": context_id, "status": status}
    if agent_text:
        task["status"]["message"] = text_message(ROLE_AGENT, agent_text, context_id)
        if state == STATE_COMPLETED:
            task["artifacts"] = [{"artifactId": uuid.uuid4().hex, "parts": [text_part(agent_text)]}]
    return task


def build_agent_card(
    public_url: str, *, name: str = "agent3", description: str = "", auth_required: bool = True
) -> dict[str, Any]:
    url = public_url.rstrip("/")
    iface = {"url": f"{url}/a2a", "protocolBinding": "JSONRPC", "protocolVersion": PROTOCOL_VERSION}
    card: dict[str, Any] = {
        "name": name,
        "description": description
        or "agent³ — deepagents kernel + Harness² self-optimising harness + Hindsight memory",
        "url": f"{url}/a2a",
        "version": "1.0.0",
        "provider": {"organization": "agent3", "url": url},
        "supportedInterfaces": [iface],
        "capabilities": {
            "streaming": False,
            "pushNotifications": False,
            "stateTransitionHistory": False,
            "extendedAgentCard": False,
        },
        "defaultInputModes": ["text/plain"],
        "defaultOutputModes": ["text/plain"],
        "skills": [
            {
                "id": "general",
                "name": "general",
                "description": "General-purpose agent with file/shell tools, web search, memory, cron and its own source repo",
                "tags": ["general", "coding", "research"],
            }
        ],
    }
    if auth_required:
        card["securitySchemes"] = {"bearer": {"type": "http", "scheme": "bearer"}}
        card["security"] = [{"bearer": []}]
    return card


def extract_text(params: dict[str, Any]) -> str:
    """Concatenated text from an A2A message's parts (v1.0 / v0.3 Part shapes)."""
    msg = params.get("message") or {}
    parts = msg.get("parts") if isinstance(msg, dict) else None
    chunks: list[str] = []
    for part in parts or []:
        if not isinstance(part, dict):
            continue
        txt = part.get("text")
        if isinstance(txt, str) and txt:
            chunks.append(txt)
    return "\n".join(chunks).strip()


def extract_context_id(params: dict[str, Any], message_id: str = "") -> str:
    msg = params.get("message") or {}
    if isinstance(msg, dict):
        cid = str(msg.get("contextId") or "")
        if cid:
            return cid
    top = str(params.get("contextId") or "")
    if top:
        return top
    if message_id:
        return "ctx-" + message_id[:16]
    return "ctx-" + uuid.uuid4().hex[:16]


def _load_token(token: str | None, token_file: str | None) -> str | None:
    if token:
        return token
    env = os.environ.get("AGENT3_A2A_TOKEN")
    if env:
        return env
    from ..infra import config

    path = Path(token_file) if token_file else config.a2a_token_file()
    if path.is_file():
        val = path.read_text(encoding="utf-8").strip()
        if val:
            return val
    return None


_PEER_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")


def _parse_peer_config(doc: Any, origin: str) -> tuple[dict[str, str], dict[str, str]]:
    """Parse peer -> token/config; returns (tokens, peer -> profile name map)."""
    if doc is None:
        return {}, {}
    if not isinstance(doc, dict):
        raise ValueError(f"A2A peer tokens {origin} must be a JSON object mapping peer -> token")
    out: dict[str, str] = {}
    profiles: dict[str, str] = {}
    seen_tokens: set[str] = set()
    for raw_name, raw_value in doc.items():
        name = str(raw_name).strip()
        if not _PEER_NAME_RE.match(name):
            raise ValueError(f"A2A peer tokens {origin}: invalid peer name {name!r}")
        value = raw_value.get("token") if isinstance(raw_value, dict) else raw_value
        token = str(value or "").strip()
        if not token:
            raise ValueError(f"A2A peer tokens {origin}: empty token for peer {name!r}")
        if token in seen_tokens:
            raise ValueError(f"A2A peer tokens {origin}: duplicate token values are not allowed")
        seen_tokens.add(token)
        out[name] = token
        if isinstance(raw_value, dict) and raw_value.get("profile") is not None:
            raw_profile = str(raw_value.get("profile") or "").strip()
            if not raw_profile:
                raise ValueError(f"A2A peer tokens {origin}: empty profile for peer {name!r}")
            from ..infra import config as _config

            try:
                profile_name = _config.validate_profile_name(raw_profile)
            except ValueError as exc:
                raise ValueError(
                    f"A2A peer tokens {origin}: invalid profile {raw_profile!r} for peer {name!r}"
                ) from exc
            profiles[name] = profile_name
    return out, profiles


def _parse_peer_tokens(doc: Any, origin: str) -> dict[str, str]:
    return _parse_peer_config(doc, origin)[0]


def _load_peer_config(token_file: str | None = None) -> tuple[dict[str, str], dict[str, str]]:
    """Load per-peer A2A tokens and optional peer -> profile routes."""
    raw = os.environ.get("AGENT3_A2A_PEER_TOKENS", "").strip()
    if raw:
        if raw.startswith("{"):
            try:
                doc = json.loads(raw)
            except ValueError as exc:
                raise ValueError(f"invalid AGENT3_A2A_PEER_TOKENS JSON: {exc}") from exc
            return _parse_peer_config(doc, "$AGENT3_A2A_PEER_TOKENS")
        path = Path(raw).expanduser()
        if not path.is_file():
            raise ValueError(f"AGENT3_A2A_PEER_TOKENS path not found: {path}")
        try:
            doc = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise ValueError(f"invalid A2A peer tokens file {path}: {exc}") from exc
        return _parse_peer_config(doc, str(path))
    override = token_file or os.environ.get("AGENT3_A2A_PEER_TOKENS_FILE")
    if override:
        path = Path(override).expanduser()
        if not path.is_file():
            raise ValueError(f"A2A peer tokens file not found: {path}")
    else:
        from ..infra import config

        path = config.a2a_peer_tokens_file()
        if not path.is_file():
            return {}, {}
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ValueError(f"invalid A2A peer tokens file {path}: {exc}") from exc
    return _parse_peer_config(doc, str(path))


def _load_peer_tokens(token_file: str | None = None) -> dict[str, str]:
    """Load per-peer A2A bearer tokens (env JSON/path, explicit file, or home file)."""
    return _load_peer_config(token_file)[0]


def _load_peer_profiles(token_file: str | None = None) -> dict[str, str]:
    return _load_peer_config(token_file)[1]


class A2AServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(
        self,
        addr: tuple[str, int],
        processor: Any,
        card: dict[str, Any],
        token: str | None,
        peer_tokens: dict[str, str] | None = None,
        peer_profiles: dict[str, str] | None = None,
    ) -> None:
        super().__init__(addr, A2AHandler)
        self.processor = processor
        self.card = card
        self.token = token
        self.peer_tokens = dict(peer_tokens or {})
        self.peer_profiles = dict(peer_profiles or {})
        unknown = set(self.peer_profiles) - set(self.peer_tokens)
        if unknown:
            raise ValueError(f"A2A peer profiles reference peers without tokens: {sorted(unknown)}")
        self.tasks: dict[str, dict[str, Any]] = {}
        self.task_owners: dict[str, str] = {}
        self.lock = threading.Lock()


class A2AHandler(BaseHTTPRequestHandler):
    server: A2AServer  # type: ignore[assignment]
    protocol_version = "HTTP/1.1"

    # -- helpers ---------------------------------------------------------------
    def _send_json(self, status: int, payload: dict[str, Any]) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _authenticate(self) -> tuple[bool, str]:
        """Return (authorized, peer_name).  ``peer_name`` is '' for the legacy shared token."""
        if not self.server.token and not self.server.peer_tokens:
            return True, ""
        header = self.headers.get("Authorization", "")
        if not header.startswith("Bearer "):
            return False, ""
        supplied = header[len("Bearer ") :].strip()
        for peer, token in self.server.peer_tokens.items():
            if hmac.compare_digest(supplied, token):
                return True, peer
        if self.server.token and hmac.compare_digest(supplied, self.server.token):
            return True, ""
        return False, ""

    def _check_auth(self) -> bool:
        return self._authenticate()[0]

    def log_message(self, format: str, *args: Any) -> None:
        log.info("%s - %s", self.address_string(), format % args)

    # -- routes ----------------------------------------------------------------
    def do_GET(self) -> None:
        path = self.path.split("?", 1)[0].rstrip("/") or "/"
        if path in ("/.well-known/agent-card.json", "/.well-known/agent.json"):
            self._send_json(200, self.server.card)
            return
        if path == "/health":
            self._send_json(200, {"ok": True, "name": self.server.card.get("name")})
            return
        self._send_json(404, {"error": "not found"})

    def do_POST(self) -> None:
        path = self.path.split("?", 1)[0]
        if path not in ("/a2a", "/", "/rpc", "/a2a/"):
            self._send_json(404, {"error": "not found"})
            return
        authorized, peer_name = self._authenticate()
        if not authorized:
            self._send_json(401, {"error": "unauthorized"})
            return
        self._peer_name = peer_name
        length = int(self.headers.get("Content-Length") or 0)
        try:
            body = json.loads(self.rfile.read(length).decode("utf-8") or "{}")
        except (ValueError, UnicodeDecodeError):
            self._send_json(400, {"error": "invalid json"})
            return
        req_id = body.get("id")
        method = str(body.get("method") or "")
        params = body.get("params") or {}
        try:
            if method in ("SendMessage", "message/send"):
                result = self._send_message(params)
            elif method == "tasks/get":
                task_id = str(params.get("id") or params.get("taskId") or "")
                task = self.server.tasks.get(task_id)
                owner = self.server.task_owners.get(task_id)
                if task is not None and owner != getattr(self, "_peer_name", ""):
                    task = None
                if task is None:
                    self._send_json(
                        200,
                        {
                            "jsonrpc": "2.0",
                            "id": req_id,
                            "error": {"code": -32001, "message": "Task not found"},
                        },
                    )
                    return
                result = {"task": task}
            else:
                self._send_json(
                    200,
                    {
                        "jsonrpc": "2.0",
                        "id": req_id,
                        "error": {"code": -32601, "message": f"Method not found: {method}"},
                    },
                )
                return
        except Exception as exc:
            log.exception("a2a call failed")
            self._send_json(
                200,
                {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "error": {"code": -32000, "message": f"{type(exc).__name__}: {exc}"},
                },
            )
            return
        self._send_json(200, {"jsonrpc": "2.0", "id": req_id, "result": result})
        # the response is on the wire — now a queued self-restart is safe to spawn
        from ..infra import restart

        restart.flush_pending_restart()

    # -- SendMessage -----------------------------------------------------------
    def _send_message(self, params: dict[str, Any]) -> dict[str, Any]:
        text = extract_text(params).strip()
        msg = params.get("message") or {}
        message_id = str(msg.get("messageId") or "") if isinstance(msg, dict) else ""
        context_id = extract_context_id(params, message_id)
        task_id = "task-" + uuid.uuid4().hex[:16]
        peer_name = getattr(self, "_peer_name", "")
        session_key = f"a2a:{peer_name}:{context_id}" if peer_name else f"a2a:{context_id}"

        def _store(task_obj: dict[str, Any]) -> None:
            self.server.tasks[task_id] = task_obj
            owners = getattr(self.server, "task_owners", None)
            if owners is not None:
                owners[task_id] = peer_name

        if not text:
            task = build_task(task_id, context_id, STATE_FAILED, "empty message")
            _store(task)
            return {"task": task}
        log.info("SendMessage context=%s chars=%d", context_id, len(text))
        from ..core import switch

        paused = switch.paused()
        if paused is not None:
            log.info(
                "SendMessage rejected context=%s — paused (%s)",
                context_id,
                paused.reason or "no reason",
            )
            task = build_task(task_id, context_id, STATE_FAILED, switch.paused_notice(paused))
            _store(task)
            return {"task": task}
        try:
            peer_profile = self.server.peer_profiles.get(peer_name, "") if peer_name else ""
            runner = getattr(self.server.processor, "run_turn_for_profile", None)
            if peer_profile and peer_profile != "default":
                if not callable(runner):
                    raise RuntimeError(
                        f"A2A peer {peer_name!r} maps to profile {peer_profile!r}, "
                        "but this A2A server has no profile router"
                    )
                answer = runner(peer_profile, session_key, text)
            else:
                answer = self.server.processor._run_turn(session_key, text)
        except Exception as exc:
            log.exception("a2a turn failed")
            task = build_task(
                task_id, context_id, STATE_FAILED, f"error: {type(exc).__name__}: {exc}"
            )
        else:
            task = build_task(task_id, context_id, STATE_COMPLETED, answer or "(no answer)")
        _store(task)
        log.info(
            "SendMessage done task=%s state=%s chars=%d",
            task_id,
            task["status"]["state"],
            len(task.get("artifacts", [{}])[0].get("parts", [{}])[0].get("text", "")),
        )
        return {"task": task}


def start_background(
    processor: Any,
    host: str = "127.0.0.1",
    port: int = 9910,
    public_url: str | None = None,
    token: str | None = None,
    token_file: str | None = None,
    peer_token_file: str | None = None,
) -> A2AServer:
    """Start the A2A HTTP server in a daemon thread (mounted inside another process, e.g. the gateway).

    Returns the server; the caller owns ``shutdown()`` + ``server_close()``.
    """
    tok = _load_token(token, token_file)
    peers, peer_profiles = _load_peer_config(peer_token_file)
    if tok is None and not peers and host not in ("127.0.0.1", "localhost", "::1"):
        raise SystemExit(
            "refusing to bind a non-loopback host without a token "
            "(set --token / AGENT3_A2A_TOKEN or per-peer tokens)"
        )
    url = public_url or f"http://{host}:{port}"
    card = build_agent_card(url, auth_required=bool(tok or peers))
    server = A2AServer((host, port), processor, card, tok, peers, peer_profiles)
    bound_host, bound_port = server.server_address[:2]
    threading.Thread(target=server.serve_forever, name="agent3-a2a", daemon=True).start()
    log.info(
        "agent3 A2A server (mounted) on http://%s:%s (token=%s, peer_tokens=%d, "
        "peer_profiles=%d, card=%s/.well-known/agent-card.json)",
        bound_host,
        bound_port,
        bool(tok),
        len(peers),
        len(peer_profiles),
        url,
    )
    return server


def serve(
    processor: Any,
    host: str = "127.0.0.1",
    port: int = 9910,
    public_url: str | None = None,
    token: str | None = None,
    token_file: str | None = None,
    peer_token_file: str | None = None,
) -> None:
    """Blocking: run the A2A server forever."""
    logging.basicConfig(
        level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s"
    )
    tok = _load_token(token, token_file)
    peers, peer_profiles = _load_peer_config(peer_token_file)
    if tok is None and not peers and host not in ("127.0.0.1", "localhost", "::1"):
        raise SystemExit(
            "refusing to bind a non-loopback host without a token "
            "(set --token / AGENT3_A2A_TOKEN or per-peer tokens)"
        )
    url = public_url or f"http://{host}:{port}"
    card = build_agent_card(url, auth_required=bool(tok or peers))
    server = A2AServer((host, port), processor, card, tok, peers, peer_profiles)
    log.info(
        "agent3 A2A server on http://%s:%s (token=%s, card=%s/.well-known/agent-card.json)",
        host,
        port,
        bool(tok),
        url,
    )
    server.serve_forever()
