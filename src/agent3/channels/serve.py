"""HTTP API server for agent³ (``agent3 serve``).

OpenAI-compatible surface plus small native endpoints, stdlib only:

* ``GET  /health``                 — liveness + version/model (no auth)
* ``GET  /v1/models``              — the configured model as an OpenAI model list
* ``POST /v1/chat/completions``    — OpenAI Chat Completions (``stream: true`` = SSE framing with one
  final content delta; NOT incremental token streaming)
* ``POST /api/turn``               — native sync turn: ``{session?, message}`` -> ``{answer, elapsed_s}``
* ``GET  /api/sessions``           — ledger roll-up of sessions
* ``GET  /api/info``               — model / security / session count

Auth: ``Authorization: Bearer <token>`` or ``X-Agent3-Token`` when a token is configured
(``--token`` / ``$AGENT3_SERVE_TOKEN``); binding a non-loopback host without a token is refused.
Sessions: ``X-Agent3-Session`` header or ``session`` JSON field (default ``serve:default``); a
session retains history between calls exactly like a chat session.  Approvals are fail-closed by
default (no interactive channel) unless the server was started with ``--yes``.
"""

from __future__ import annotations

import hmac
import json
import logging
import os
import re
import time
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

from .. import __version__
from ..infra import ledger

log = logging.getLogger("agent3.serve")

MAX_BODY_BYTES = 256 * 1024
MAX_PROMPT_CHARS = 100_000
DEFAULT_SESSION = "serve:default"
DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 8770
SESSION_RE = re.compile(r"^[\w:.,@+=/-]{1,200}$")


def is_loopback(host: str) -> bool:
    h = str(host or "").strip().lower()
    return h in ("127.0.0.1", "localhost", "::1") or h.startswith("127.")


def _authorized(headers: Any, token: str) -> bool:
    if not token:
        return True
    auth = str(headers.get("Authorization") or "")
    supplied = (
        auth[7:].strip()
        if auth.lower().startswith("bearer ")
        else str(headers.get("X-Agent3-Token") or "").strip()
    )
    return bool(supplied) and hmac.compare_digest(supplied, token)


def _content_text(content: Any) -> str:
    if isinstance(content, str):
        return content.strip()
    if isinstance(content, list):
        parts: list[str] = []
        for item in content:
            if isinstance(item, str):
                parts.append(item)
            elif (
                isinstance(item, dict)
                and item.get("type") in ("text", "input_text")
                and isinstance(item.get("text"), str)
            ):
                parts.append(item["text"])
        return "\n".join(parts).strip()
    return ""


class ServeApi:
    """Transport-agnostic request handlers (easier to test than the HTTP handler)."""

    def __init__(
        self,
        processor: Any,
        *,
        model: str = "",
        security: str = "standard",
        token: str = "",
    ) -> None:
        self.processor = processor
        self.model = str(model or getattr(processor, "model", "") or "")
        self.security = str(security or "")
        self.token = str(token or "")

    def info(self) -> dict[str, Any]:
        out_dir = getattr(self.processor, "output_dir", None)
        sessions = 0
        if out_dir is not None:
            from pathlib import Path

            sd = Path(out_dir) / "sessions"
            if sd.is_dir():
                sessions = sum(1 for p in sd.iterdir() if p.is_dir())
        return {
            "ok": True,
            "version": __version__,
            "model": self.model,
            "security": self.security,
            "sessions": sessions,
            "auth_required": bool(self.token),
        }

    def sessions(self) -> dict[str, Any]:
        out_dir = getattr(self.processor, "output_dir", None)
        rows = ledger.read_ledger(out_dir) if out_dir is not None else []
        summary = ledger.summarize(rows)
        items = [
            {
                "id": key,
                "turns": s["turns"],
                "prompt_tokens": s["prompt_tokens"],
                "completion_tokens": s["completion_tokens"],
                "cost_cny": s["cost_cny"],
                "tool_calls": s["tool_calls"],
                "model": s["model"],
                "last_ts": s["last_ts"],
            }
            for key, s in summary["sessions"].items()
        ]
        items.sort(key=lambda x: float(x.get("last_ts") or 0), reverse=True)
        return {"ok": True, "total": summary["total"], "sessions": items}

    def _session_from(self, body: dict[str, Any], headers: Any) -> str:
        raw = body.get("session") or headers.get("X-Agent3-Session") or DEFAULT_SESSION
        session = str(raw or "").strip()
        if not SESSION_RE.match(session):
            raise ValueError("invalid session id")
        return session

    def run_turn(self, session: str, prompt: str) -> str:
        from ..core import switch

        st = switch.paused()
        if st is not None:
            raise RuntimeError("paused: " + switch.paused_notice(st))
        return str(self.processor._run_turn(session, prompt))

    def chat_payload(self, body: dict[str, Any], headers: Any) -> tuple[dict[str, Any], str]:
        """Validate an OpenAI chat body; returns (normalized_info, prompt)."""
        messages = body.get("messages")
        if not isinstance(messages, list) or not messages:
            raise ValueError("messages must be a non-empty list")
        system_parts: list[str] = []
        user_text = ""
        for msg in messages:
            if not isinstance(msg, dict):
                raise ValueError("each message must be an object")
            role = str(msg.get("role") or "").strip().lower()
            text = _content_text(msg.get("content"))
            if role == "system":
                if text:
                    system_parts.append(text)
            elif role == "user" and text:
                user_text = text
        if not user_text:
            raise ValueError("no user message with text content")
        session = self._session_from(body, headers)
        system_text = "\n".join(system_parts).strip()
        prompt = f"[client system] {system_text}\n\n{user_text}" if system_text else user_text
        if len(prompt) > MAX_PROMPT_CHARS:
            raise ValueError(f"prompt too long (max {MAX_PROMPT_CHARS} chars)")
        model = str(body.get("model") or self.model or "agent3")
        return {"session": session, "model": model, "stream": bool(body.get("stream"))}, prompt


def make_handler(api: ServeApi, token: str = "") -> Any:
    class Handler(BaseHTTPRequestHandler):
        server_version = "agent3-serve"

        def log_message(self, format: str, *args: Any) -> None:
            log.debug("serve http: " + format, *args)

        def _json(self, status: int, obj: Any, *, close: bool = False) -> None:
            data = json.dumps(obj, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            if close:
                self.send_header("Connection", "close")
            self.end_headers()
            try:
                self.wfile.write(data)
            except OSError:
                pass

        def _err(self, status: int, error: str, *, close: bool = False) -> None:
            self._json(status, {"ok": False, "error": error}, close=close)

        def _read_body(self) -> tuple[dict[str, Any] | None, int, str]:
            try:
                length = int(self.headers.get("Content-Length") or 0)
            except ValueError:
                return None, 400, "invalid Content-Length"
            if length < 0 or length > MAX_BODY_BYTES:
                return None, 413, "payload too large"
            raw = self.rfile.read(length) if length else b"{}"
            try:
                body = json.loads(raw.decode("utf-8") or "{}")
            except (UnicodeDecodeError, ValueError):
                return None, 400, "invalid json"
            if not isinstance(body, dict):
                return None, 400, "body must be an object"
            return body, 200, ""

        def do_GET(self) -> None:
            path = self.path.split("?", 1)[0].rstrip("/") or "/"
            if path == "/health":
                self._json(200, {"ok": True, "version": __version__, "model": api.model})
                return
            if not _authorized(self.headers, token):
                self._err(401, "unauthorized", close=True)
                return
            if path == "/v1/models":
                self._json(
                    200,
                    {
                        "object": "list",
                        "data": [
                            {
                                "id": api.model or "agent3",
                                "object": "model",
                                "created": 0,
                                "owned_by": "agent3",
                            }
                        ],
                    },
                )
                return
            if path == "/api/sessions":
                self._json(200, api.sessions())
                return
            if path == "/api/info":
                self._json(200, api.info())
                return
            self._err(404, "not found")

        def do_POST(self) -> None:
            path = self.path.split("?", 1)[0].rstrip("/") or "/"
            if path not in ("/v1/chat/completions", "/api/turn"):
                self._json(404, {"ok": False, "error": "not found"})
                return
            if not _authorized(self.headers, token):
                self._err(401, "unauthorized", close=True)
                return
            body, status, err = self._read_body()
            if body is None:
                self._err(status, err, close=status == 413)
                return
            started = time.time()
            if path == "/v1/chat/completions":
                try:
                    info, prompt = api.chat_payload(body, self.headers)
                except ValueError as exc:
                    self._err(400, str(exc))
                    return
                stream = bool(info.get("stream"))
                try:
                    answer = api.run_turn(info["session"], prompt)
                except RuntimeError as exc:
                    if str(exc).startswith("paused:"):
                        self._json(
                            503, {"ok": False, "error": "paused", "message": str(exc)[7:].strip()}
                        )
                    else:
                        log.exception("serve turn failed session=%s", info["session"])
                        self._err(500, f"turn failed ({type(exc).__name__})")
                    return
                except Exception as exc:
                    log.exception("serve turn failed session=%s", info["session"])
                    self._err(500, f"turn failed ({type(exc).__name__})")
                    return
                log.info(
                    "serve chat session=%s chars_in=%d chars_out=%d elapsed=%.1fs stream=%s",
                    info["session"],
                    len(prompt),
                    len(answer),
                    time.time() - started,
                    stream,
                )
                cid = "chatcmpl-" + uuid.uuid4().hex[:24]
                created = int(time.time())
                if stream:
                    self.send_response(200)
                    self.send_header("Content-Type", "text/event-stream; charset=utf-8")
                    self.send_header("Cache-Control", "no-cache")
                    self.send_header("Connection", "close")
                    self.end_headers()
                    chunks = [
                        {
                            "id": cid,
                            "object": "chat.completion.chunk",
                            "created": created,
                            "model": info["model"],
                            "choices": [
                                {
                                    "index": 0,
                                    "delta": {"role": "assistant", "content": answer},
                                    "finish_reason": None,
                                }
                            ],
                        },
                        {
                            "id": cid,
                            "object": "chat.completion.chunk",
                            "created": created,
                            "model": info["model"],
                            "choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}],
                        },
                    ]
                    try:
                        for ch in chunks:
                            self.wfile.write(
                                f"data: {json.dumps(ch, ensure_ascii=False)}\n\n".encode()
                            )
                        self.wfile.write(b"data: [DONE]\n\n")
                    except OSError:
                        pass
                    return
                self._json(
                    200,
                    {
                        "id": cid,
                        "object": "chat.completion",
                        "created": created,
                        "model": info["model"],
                        "choices": [
                            {
                                "index": 0,
                                "message": {"role": "assistant", "content": answer},
                                "finish_reason": "stop",
                            }
                        ],
                        "x_agent3_session": info["session"],
                    },
                )
                return
            # native /api/turn
            msg = str(body.get("message") or "").strip()
            if not msg:
                self._err(400, "missing message")
                return
            if len(msg) > MAX_PROMPT_CHARS:
                self._err(400, f"message too long (max {MAX_PROMPT_CHARS})")
                return
            try:
                session = api._session_from(body, self.headers)
            except ValueError as exc:
                self._err(400, str(exc))
                return
            try:
                answer = api.run_turn(session, msg)
            except RuntimeError as exc:
                if str(exc).startswith("paused:"):
                    self._json(
                        503, {"ok": False, "error": "paused", "message": str(exc)[7:].strip()}
                    )
                else:
                    log.exception("serve turn failed session=%s", session)
                    self._err(500, f"turn failed ({type(exc).__name__})")
                return
            except Exception as exc:
                log.exception("serve turn failed session=%s", session)
                self._err(500, f"turn failed ({type(exc).__name__})")
                return
            self._json(
                200,
                {
                    "ok": True,
                    "session": session,
                    "answer": answer,
                    "elapsed_s": round(time.time() - started, 2),
                },
            )

    return Handler


def serve_api(
    processor: Any,
    *,
    model: str | None = None,
    security: str = "standard",
    token: str = "",
    host: str = DEFAULT_HOST,
    port: int = DEFAULT_PORT,
    ready_callback: Any = None,
) -> None:
    """Build the API server and serve until Ctrl-C."""
    if not token:
        token = (os.environ.get("AGENT3_SERVE_TOKEN") or "").strip()
    if not is_loopback(host) and not token:
        raise RuntimeError(
            "refusing to bind a non-loopback address without a token (use --token or AGENT3_SERVE_TOKEN)"
        )
    api = ServeApi(processor, model=model or "", security=security, token=token)
    httpd = ThreadingHTTPServer((host, int(port)), make_handler(api, token))
    httpd.daemon_threads = True
    url = f"http://{host}:{httpd.server_address[1]}"
    print(f"[serve] agent³ API: {url}" + ("  (token required)" if token else ""))
    log.info("serve api listening on %s", url)
    if ready_callback is not None:
        ready_callback(httpd)
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        httpd.server_close()


__all__ = [
    "DEFAULT_PORT",
    "DEFAULT_SESSION",
    "MAX_BODY_BYTES",
    "MAX_PROMPT_CHARS",
    "ServeApi",
    "is_loopback",
    "make_handler",
    "serve_api",
]
