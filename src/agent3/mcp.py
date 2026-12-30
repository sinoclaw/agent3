"""Minimal MCP (Model Context Protocol) client for agent³.

Streamable-HTTP MCP servers speak JSON-RPC 2.0 over HTTP POST.  Baidu's
Qianfan AI-Search endpoint is stateless (no ``Mcp-Session-Id`` required), so a
client call is: ``initialize`` → the actual request (``tools/list`` or
``tools/call``).  Responses are plain JSON; SSE-framed replies
(``data: {...}``) are unwrapped too.

Currently wired to one server — Baidu AI Search (``chatCompletions``) — which is
also what :mod:`agent3.webtools` exposes to the agent as ``web_search``.
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any

BAIDU_MCP_URL = "https://qianfan.baidubce.com/v2/ai_search/mcp"
_MCP_INIT = {
    "protocolVersion": "2025-03-26",
    "capabilities": {},
    "clientInfo": {"name": "agent3", "version": "0.1"},
}


class McpError(RuntimeError):
    pass


def baidu_key() -> str | None:
    """Find the Baidu search API key (env first, then Hermes' .env file)."""
    for var in ("AGENT3_BAIDU_SEARCH_API_KEY", "BAIDU_SEARCH_API_KEY"):
        val = os.environ.get(var)
        if val:
            return val
    for path in (Path.home() / ".hermes" / ".env", Path("/root/.hermes/.env")):
        if path.is_file():
            for line in path.read_text(encoding="utf-8", errors="ignore").splitlines():
                if line.startswith("BAIDU_SEARCH_API_KEY="):
                    return line.split("=", 1)[1].strip().strip('"').strip("'")
    return None


@dataclass
class McpTool:
    name: str
    description: str
    input_schema: dict[str, Any]


class HttpMcpClient:
    """Stateless streamable-HTTP MCP client (JSON-RPC 2.0)."""

    def __init__(self, url: str, headers: dict[str, str] | None = None, timeout: float = 60.0) -> None:
        self.url = url
        self.headers = dict(headers or {})
        self.timeout = timeout
        self._id = 0
        self._session_id: str | None = None
        self._initialized = False

    # -- transport -------------------------------------------------------------
    @staticmethod
    def _parse(text: str) -> dict:
        """Parse a JSON or SSE-framed (`data: {...}`) JSON-RPC response."""
        text = text.strip()
        if text.startswith(("{", "[")):
            return json.loads(text)
        # SSE: pick the last data: line carrying a JSON object
        for line in reversed(text.splitlines()):
            line = line.strip()
            if line.startswith("data:"):
                payload = line[5:].strip()
                if payload.startswith("{"):
                    return json.loads(payload)
        raise McpError(f"unexpected MCP response: {text[:120]!r}")

    def _rpc(self, method: str, params: dict | None = None) -> dict:
        import httpx

        self._id += 1
        headers = {"Content-Type": "application/json", "Accept": "application/json, text/event-stream"}
        headers.update(self.headers)
        if self._session_id:
            headers["Mcp-Session-Id"] = self._session_id
        payload: dict[str, Any] = {"jsonrpc": "2.0", "id": self._id, "method": method}
        if params is not None:
            payload["params"] = params
        with httpx.Client(timeout=self.timeout) as client:
            resp = client.post(self.url, headers=headers, json=payload)
            if resp.status_code >= 400:
                raise McpError(f"HTTP {resp.status_code}: {resp.text[:200]}")
            sid = resp.headers.get("mcp-session-id")
            if sid:
                self._session_id = sid
            data = self._parse(resp.text)
        if "error" in data and data["error"]:
            raise McpError(str(data["error"]))
        return data.get("result") or {}

    def initialize(self) -> dict:
        if self._initialized:
            return {}
        result = self._rpc("initialize", _MCP_INIT)
        try:  # best-effort notification (not all servers need it)
            self._notify("notifications/initialized")
        except Exception:  # noqa: BLE001
            pass
        self._initialized = True
        return result

    def _notify(self, method: str) -> None:
        import httpx

        headers = {"Content-Type": "application/json", "Accept": "application/json, text/event-stream"}
        headers.update(self.headers)
        if self._session_id:
            headers["Mcp-Session-Id"] = self._session_id
        with httpx.Client(timeout=self.timeout) as client:
            client.post(self.url, headers=headers, json={"jsonrpc": "2.0", "method": method})

    # -- MCP methods -----------------------------------------------------------
    def list_tools(self) -> list[McpTool]:
        self.initialize()
        result = self._rpc("tools/list")
        return [
            McpTool(
                name=str(t.get("name", "")),
                description=str(t.get("description", "")),
                input_schema=dict(t.get("inputSchema") or {}),
            )
            for t in result.get("tools", [])
        ]

    def call_tool(self, name: str, arguments: dict[str, Any] | None = None) -> str:
        """Call an MCP tool and return its text content joined by newlines."""
        self.initialize()
        result = self._rpc("tools/call", {"name": name, "arguments": arguments or {}})
        if result.get("isError"):
            return "error: " + _content_text(result)
        return _content_text(result)


def _content_text(result: dict) -> str:
    parts = [str(it.get("text") or "") for it in (result.get("content") or []) if isinstance(it, dict)]
    return "\n".join(p for p in parts if p).strip()


def baidu_search_client() -> HttpMcpClient:
    """MCP client for Baidu AI Search (``chatCompletions`` tool)."""
    key = baidu_key()
    if not key:
        raise McpError("BAIDU_SEARCH_API_KEY is not set (env or ~/.hermes/.env)")
    return HttpMcpClient(BAIDU_MCP_URL, headers={"Authorization": f"Bearer {key}"})
