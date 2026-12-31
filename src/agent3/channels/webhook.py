"""HTTP webhook — trigger one agent³ turn in a session (loopback + bearer token).

``POST /webhook`` with ``Authorization: Bearer <token>`` (or ``X-Webhook-Token``) and JSON::

    {"prompt": "...", "session": "qq-main:...", "wait": true}

``session`` is optional when the server was started with a default session.  The turn runs
through the same processor/engine as IM messages (per-session lock, ledger, history,
approval policy, paused switch) and the answer is returned in the JSON response.  With
``"wait": false`` the request returns 202 immediately and runs in a background thread.

Security: the token is required (never anonymous); missing token file is auto-created 0600
at ``~/.agent3/webhook_token`` (or ``$AGENT3_WEBHOOK_TOKEN_FILE``); the value is never
logged or echoed; the server binds loopback by default.  This is an operator surface — do
not expose it publicly without a TLS reverse proxy.
"""

from __future__ import annotations

import hmac
import json
import logging
import os
import secrets
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from ..infra import config

log = logging.getLogger("agent3.webhook")

DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 9920
MAX_BODY_BYTES = 64 * 1024
MAX_PROMPT_CHARS = 20_000
LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})


def token_file_path(raw: str | Path | None = None) -> Path:
    if raw:
        return Path(raw).expanduser()
    env_raw = config.env("AGENT3_WEBHOOK_TOKEN_FILE")
    if env_raw:
        return Path(env_raw).expanduser()
    return config.agent3_home() / "webhook_token"


def ensure_token(token: str = "", token_file: str | Path | None = None) -> tuple[str, Path]:
    """Resolve the webhook token (explicit > env > file; auto-create the file 0600)."""
    path = token_file_path(token_file)
    explicit = str(token or config.env("AGENT3_WEBHOOK_TOKEN") or "").strip()
    if explicit:
        return explicit, path
    if path.is_file():
        try:
            existing = path.read_text(encoding="utf-8").strip()
        except OSError:
            existing = ""
        if existing:
            return existing, path
    path.parent.mkdir(parents=True, exist_ok=True)
    value = secrets.token_urlsafe(32)
    fd = os.open(str(path), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        os.write(fd, value.encode("utf-8"))
        os.fsync(fd)
    finally:
        os.close(fd)
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass
    log.info("webhook token file created (0600): %s", path)
    return value, path


def is_loopback(host: str) -> bool:
    return str(host or "").strip().lower() in LOOPBACK_HOSTS or str(host).startswith("127.")


class WebhookServer:
    """Threaded HTTP server bound to (host, port); use :func:`start_webhook_background`."""

    def __init__(
        self,
        processor: Any,
        *,
        host: str = DEFAULT_HOST,
        port: int = DEFAULT_PORT,
        token: str = "",
        token_file: str | Path | None = None,
        default_session: str = "",
    ) -> None:
        self.processor = processor
        self.host = str(host or DEFAULT_HOST)
        self.token, self.token_path = ensure_token(token, token_file)
        self.default_session = str(default_session or "").strip()
        if not self.token:
            raise RuntimeError("webhook: refusing to start without a token")
        if not is_loopback(self.host):
            log.warning(
                "webhook bound to non-loopback host %s — use a TLS reverse proxy / firewall",
                self.host,
            )
        outer = self

        class Handler(BaseHTTPRequestHandler):
            server_version = "agent3-webhook"

            def _send(self, status: int, payload: dict[str, Any], *, close: bool = False) -> None:
                data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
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

            def do_GET(self) -> None:
                self._send(404, {"ok": False, "error": "not found"})

            def do_POST(self) -> None:
                path = self.path.split("?", 1)[0].rstrip("/") or "/"
                if path != "/webhook":
                    self._send(404, {"ok": False, "error": "not found"})
                    return
                auth = str(self.headers.get("Authorization") or "")
                supplied = (
                    auth[7:].strip()
                    if auth.lower().startswith("bearer ")
                    else str(self.headers.get("X-Webhook-Token") or "").strip()
                )
                if not supplied or not hmac.compare_digest(supplied, outer.token):
                    log.info("webhook unauthorized request from %s", self.client_address[0])
                    self._send(401, {"ok": False, "error": "unauthorized"}, close=True)
                    return
                try:
                    length = int(self.headers.get("Content-Length") or 0)
                except ValueError:
                    length = -1
                if length < 0 or length > MAX_BODY_BYTES:
                    self._send(413, {"ok": False, "error": "payload too large"}, close=True)
                    return
                raw = self.rfile.read(length) if length else b""
                try:
                    body = json.loads(raw.decode("utf-8") or "{}")
                except (UnicodeDecodeError, ValueError):
                    self._send(400, {"ok": False, "error": "invalid json"})
                    return
                if not isinstance(body, dict):
                    self._send(400, {"ok": False, "error": "body must be an object"})
                    return
                prompt = str(body.get("prompt") or "").strip()
                if not prompt:
                    self._send(400, {"ok": False, "error": "missing prompt"})
                    return
                if len(prompt) > MAX_PROMPT_CHARS:
                    self._send(
                        400, {"ok": False, "error": f"prompt too long (max {MAX_PROMPT_CHARS})"}
                    )
                    return
                session = str(body.get("session") or outer.default_session or "").strip()
                if not session:
                    self._send(400, {"ok": False, "error": "missing session"})
                    return
                from ..core import switch

                st = switch.paused()
                if st is not None:
                    self._send(
                        503,
                        {"ok": False, "error": "paused", "message": switch.paused_notice(st)},
                    )
                    return
                wait = body.get("wait", True) is not False
                started = time.time()

                def _run() -> str:
                    return str(outer.processor._run_turn(session, prompt))

                if not wait:

                    def _bg() -> None:
                        try:
                            _run()
                        except Exception:
                            log.exception("webhook background turn failed session=%s", session)

                    threading.Thread(target=_bg, daemon=True, name="webhook-turn").start()
                    log.info(
                        "webhook accepted session=%s chars=%d wait=false", session, len(prompt)
                    )
                    self._send(202, {"ok": True, "session": session, "accepted": True})
                    return
                try:
                    answer = _run()
                except Exception as exc:
                    log.exception("webhook turn failed session=%s", session)
                    self._send(500, {"ok": False, "error": f"turn failed ({type(exc).__name__})"})
                    return
                log.info(
                    "webhook turn done session=%s chars=%d elapsed=%.1fs",
                    session,
                    len(answer),
                    time.time() - started,
                )
                self._send(
                    200,
                    {
                        "ok": True,
                        "session": session,
                        "answer": answer,
                        "elapsed_s": round(time.time() - started, 2),
                    },
                )

            def log_message(self, format: str, *args: Any) -> None:
                log.debug("webhook http: " + format, *args)

        self.server = ThreadingHTTPServer((self.host, int(port)), Handler)
        self.server.daemon_threads = True
        self.port = int(self.server.server_address[1])
        self._thread: threading.Thread | None = None

    def start(self) -> WebhookServer:
        self._thread = threading.Thread(
            target=self.server.serve_forever, daemon=True, name="agent3-webhook"
        )
        self._thread.start()
        log.info(
            "webhook server listening on http://%s:%d/webhook (token file %s)",
            self.host,
            self.port,
            self.token_path,
        )
        return self

    def stop(self) -> None:
        try:
            self.server.shutdown()
            self.server.server_close()
        except Exception:
            log.debug("webhook server stop failed", exc_info=True)


def start_webhook_background(processor: Any, **kwargs: Any) -> WebhookServer:
    return WebhookServer(processor, **kwargs).start()


__all__ = [
    "DEFAULT_HOST",
    "DEFAULT_PORT",
    "MAX_BODY_BYTES",
    "MAX_PROMPT_CHARS",
    "WebhookServer",
    "ensure_token",
    "is_loopback",
    "start_webhook_background",
    "token_file_path",
]
