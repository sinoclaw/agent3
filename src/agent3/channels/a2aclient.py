"""A2A *client* for agent³ — call other A2A agents (e.g. Hermes) from a tool.

Peers live in ``~/.agent3/a2a_peers.json`` (0600) or ``$AGENT3_A2A_PEERS`` JSON::

    {"hermes": {"url": "http://127.0.0.1:9900", "token": "…", "description": "…"}}

Protocol v1.0 JSON-RPC ``SendMessage`` (same shape Hermes' a2a plugin speaks):
``params.message = {role: ROLE_USER, parts:[{text, mediaType:"text/plain"}], messageId, contextId}``;
the reply is in ``result.task.status.message`` / ``result.task.artifacts``.
"""

from __future__ import annotations

import json
import os
import uuid
from pathlib import Path
from typing import Any

from ..infra import config, http

PEERS_FILE = config.a2a_peers_file()


def load_peers(path: Path | str | None = None) -> dict[str, dict[str, str]]:
    """Read the peer table (file first, then $AGENT3_A2A_PEERS)."""
    raw = os.environ.get("AGENT3_A2A_PEERS", "").strip()
    data: dict[str, Any] = {}
    if raw:
        try:
            data = json.loads(raw)
        except ValueError:
            data = {}
    if not data:
        p = Path(path) if path else PEERS_FILE
        if p.is_file():
            try:
                data = json.loads(p.read_text(encoding="utf-8"))
            except ValueError:
                data = {}
    out: dict[str, dict[str, str]] = {}
    for name, entry in (data or {}).items():
        if isinstance(entry, str):
            out[name] = {"url": entry, "token": ""}
        elif isinstance(entry, dict) and entry.get("url"):
            out[name] = {
                "url": str(entry["url"]).rstrip("/"),
                "token": str(entry.get("token") or ""),
                "description": str(entry.get("description") or ""),
            }
    return out


def _headers(token: str) -> dict[str, str]:
    h = {"Content-Type": "application/json"}
    if token:
        h["Authorization"] = f"Bearer {token}"
    return h


def discover(url: str, token: str = "", timeout: float = 15.0) -> dict[str, Any]:
    """Fetch the Agent Card from ``<url>/.well-known/agent-card.json``."""
    base = url.rstrip("/")
    resp = http.get(
        base + "/.well-known/agent-card.json", headers=_headers(token), timeout=timeout, retries=1
    )
    return resp.json()


def extract_reply(result: dict[str, Any]) -> tuple[str, str, str]:
    """Return ``(text, state, context_id)`` from a SendMessage result."""
    task = result.get("task") if isinstance(result, dict) else None
    if isinstance(task, dict):
        status = task.get("status") or {}
        state = str(status.get("state") or "")
        text = ""
        msg = status.get("message") or {}
        if isinstance(msg, dict):
            for part in msg.get("parts") or []:
                if isinstance(part, dict) and part.get("text"):
                    text += str(part["text"])
        if not text:
            for art in task.get("artifacts") or []:
                for part in (art or {}).get("parts") or []:
                    if isinstance(part, dict) and part.get("text"):
                        text += str(part["text"])
        return text.strip(), state, str(task.get("contextId") or "")
    msg = result.get("message") if isinstance(result, dict) else None
    if isinstance(msg, dict):
        text = "".join(
            str(p.get("text", "")) for p in msg.get("parts") or [] if isinstance(p, dict)
        )
        return text.strip(), "message", str(msg.get("contextId") or "")
    return json.dumps(result, ensure_ascii=False)[:2000], "", ""


def send_message(
    url: str,
    text: str,
    token: str = "",
    context_id: str = "",
    timeout: float = 300.0,
) -> tuple[str, str, str]:
    """``SendMessage`` to an A2A peer → ``(reply_text, state, context_id)``."""
    params = {
        "message": {
            "role": "ROLE_USER",
            "parts": [{"text": text, "mediaType": "text/plain"}],
            "messageId": uuid.uuid4().hex,
        }
    }
    if context_id:
        params["message"]["contextId"] = context_id
    payload = {"jsonrpc": "2.0", "id": uuid.uuid4().hex, "method": "SendMessage", "params": params}
    try:
        resp = http.post(
            url.rstrip("/") + "/a2a",
            headers=_headers(token),
            json=payload,
            timeout=timeout,
            retries=0,
        )
    except http.HttpError as exc:
        if exc.status == 401:
            raise PermissionError("A2A 401 unauthorized (token rejected)") from exc
        if exc.status == 403:
            raise PermissionError(f"A2A 403 forbidden: {exc.body[:200]}") from exc
        raise
    body = resp.json()
    if body.get("error"):
        err = body["error"]
        raise RuntimeError(f"A2A error {err.get('code')}: {err.get('message')}")
    return extract_reply(body.get("result") or {})


def call_peer(
    name: str, text: str, context_id: str = "", timeout: float = 300.0
) -> tuple[str, str, str]:
    """Call a configured peer by name (or pass a URL directly)."""
    peers = load_peers()
    entry = peers.get(name)
    if entry is None and name.startswith(("http://", "https://")):
        entry = {"url": name.rstrip("/"), "token": ""}
    if entry is None:
        known = ", ".join(sorted(peers)) or "(none configured)"
        raise KeyError(f"unknown A2A peer {name!r}; known: {known}")
    return send_message(
        entry["url"], text, token=entry.get("token", ""), context_id=context_id, timeout=timeout
    )


def make_a2a_tools() -> list[Any]:
    from langchain_core.tools import tool

    @tool
    def a2a_peers() -> str:
        """List the configured A2A peers you can call (name, url, description)."""
        peers = load_peers()
        if not peers:
            return "(no A2A peers configured)"
        return "\n".join(
            f"- {name}: {e['url']} {e.get('description', '')}".strip() for name, e in peers.items()
        )

    @tool
    def a2a_discover(url: str) -> str:
        """Fetch an A2A peer's Agent Card (name, description, skills) from its base URL."""
        try:
            card = discover(url)
            skills = ", ".join(s.get("name", "") for s in card.get("skills") or [])
            return f"{card.get('name')} — {card.get('description')}\nskills: {skills}"
        except Exception as exc:  # noqa: BLE001
            return f"a2a_discover error: {type(exc).__name__}: {exc}"

    @tool
    def a2a_call(agent: str, message: str, context_id: str = "") -> str:
        """Send a task/message to another A2A agent (peer name or base URL) and return its reply.

        Pass the same context_id across calls to keep one conversation with that agent.
        """
        try:
            text, state, ctx = call_peer(agent, message, context_id=context_id)
            extra = f" [state={state} context={ctx}]" if state or ctx else ""
            return (text or "(empty reply)") + extra
        except Exception as exc:  # noqa: BLE001
            return f"a2a_call error: {type(exc).__name__}: {exc}"

    return [a2a_peers, a2a_discover, a2a_call]
