"""Minimal MCP (Model Context Protocol) client for agent³.

Streamable-HTTP MCP servers speak JSON-RPC 2.0 over HTTP POST.  Baidu's
Qianfan AI-Search endpoint is stateless (no ``Mcp-Session-Id`` required), so a
client call is: ``initialize`` → the actual request (``tools/list`` or
``tools/call``).  Responses are plain JSON; SSE-framed replies
(``data: {...}``) are unwrapped too.

Built-in: Baidu AI Search (``chatCompletions``), which :mod:`agent3.webtools`
exposes to the agent as ``web_search``.

Multi-server: additional streamable-HTTP MCP servers are configured in
``~/.agent3/mcp.json`` (or ``$AGENT3_MCP_CONFIG``)::

    {"servers": {
      "notes": {"url": "http://127.0.0.1:9100/mcp", "headers": {"Authorization": "Bearer ..."}},
      "search": {"url": "https://...", "enabled": false, "tools": ["query"]}
    }}

Each server's tools are exposed to the agent as ``mcp_<server>_<tool>`` (see
:func:`make_mcp_tools`).  Unreachable servers are skipped with a warning; they
never break agent construction.
"""

from __future__ import annotations

import json
import logging
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from ..infra import config, http

log = logging.getLogger("agent3.mcp")
DEFAULT_MCP_CONFIG = "mcp.json"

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
        val = config.env(var)
        if val:
            return val
    return config.hermes_dotenv("BAIDU_SEARCH_API_KEY") or None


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
        self._id += 1
        headers = {"Content-Type": "application/json", "Accept": "application/json, text/event-stream"}
        headers.update(self.headers)
        if self._session_id:
            headers["Mcp-Session-Id"] = self._session_id
        payload: dict[str, Any] = {"jsonrpc": "2.0", "id": self._id, "method": method}
        if params is not None:
            payload["params"] = params
        try:
            resp = http.post(self.url, headers=headers, json=payload, timeout=self.timeout)
        except http.HttpError as exc:
            raise McpError(str(exc)) from exc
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
        headers = {"Content-Type": "application/json", "Accept": "application/json, text/event-stream"}
        headers.update(self.headers)
        if self._session_id:
            headers["Mcp-Session-Id"] = self._session_id
        http.post(self.url, headers=headers, json={"jsonrpc": "2.0", "method": method}, timeout=self.timeout, retries=0)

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


# -- multi-server configuration ------------------------------------------------


@dataclass
class McpServer:
    """One configured streamable-HTTP MCP server."""

    name: str
    url: str
    headers: dict[str, str] = field(default_factory=dict)
    timeout: float = 60.0
    enabled: bool = True
    #: optional allow-list of tool names (None = all tools)
    tools: list[str] | None = None


def mcp_config_path() -> Path:
    raw = config.env("AGENT3_MCP_CONFIG")
    return Path(raw).expanduser() if raw else config.agent3_home() / DEFAULT_MCP_CONFIG


def load_mcp_servers(path: Path | str | None = None) -> list[McpServer]:
    """Parse an MCP config file; missing file → ``[]``, malformed file → :class:`McpError`."""
    p = Path(path) if path else mcp_config_path()
    if not p.is_file():
        return []
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
    except Exception as exc:  # noqa: BLE001
        raise McpError(f"invalid MCP config {p}: {exc}") from exc
    raw = data.get("servers") if isinstance(data, dict) else None
    if isinstance(raw, dict):
        items = list(raw.items())
    elif isinstance(raw, list):
        items = [(str(s.get("name") or f"server{i}"), s) for i, s in enumerate(raw) if isinstance(s, dict)]
    else:
        items = []
    servers: list[McpServer] = []
    for name, spec in items:
        if not isinstance(spec, dict):
            continue
        url = str(spec.get("url") or "").strip()
        if not url:
            continue
        headers = {str(k): str(v) for k, v in (spec.get("headers") or {}).items()}
        tools = spec.get("tools")
        servers.append(
            McpServer(
                name=str(name or url),
                url=url,
                headers=headers,
                timeout=float(spec.get("timeout") or 60.0),
                enabled=bool(spec.get("enabled", True)),
                tools=[str(t) for t in tools] if isinstance(tools, list) else None,
            )
        )
    return servers


def _tool_name(server: str, tool: str) -> str:
    return re.sub(r"[^A-Za-z0-9_-]+", "_", f"mcp_{server}_{tool}")[:64]


_TYPE_MAP: dict[str, type] = {
    "string": str,
    "integer": int,
    "number": float,
    "boolean": bool,
    "array": list,
    "object": dict,
}


def _args_model(name: str, schema: dict[str, Any]) -> type:
    """Build a pydantic args model from a JSON-schema subset (enough for MCP tools)."""
    from pydantic import create_model

    props = schema.get("properties") if isinstance(schema, dict) else None
    required = set(schema.get("required") or []) if isinstance(schema, dict) else set()
    fields: dict[str, Any] = {}
    for key, prop in (props or {}).items():
        ptype = prop.get("type") if isinstance(prop, dict) else "string"
        ptyp = ptype if isinstance(ptype, str) else "string"
        py_type = _TYPE_MAP.get(ptyp, str)
        fields[str(key)] = (py_type, ... if key in required else None)
    if not fields:  # tools that take no arguments still need an empty model
        from pydantic import BaseModel

        return type(f"{name}_args", (BaseModel,), {})
    return create_model(f"{name}_args", **fields)


def make_mcp_tools(
    config_path: Path | str | None = None,
    servers: list[McpServer] | None = None,
    *,
    client_factory: Any | None = None,
) -> list[Any]:
    """Build LangChain tools for every enabled MCP server in the config.

    Tool names are ``mcp_<server>_<tool>``.  A server that fails ``tools/list`` is
    skipped with a warning (never raises).
    """
    from langchain_core.tools import StructuredTool

    specs = servers if servers is not None else load_mcp_servers(config_path)
    out: list[Any] = []
    for spec in specs:
        if not spec.enabled:
            continue
        client = (client_factory or (lambda s: HttpMcpClient(s.url, headers=s.headers, timeout=s.timeout)))(spec)
        try:
            available = client.list_tools()
        except Exception as exc:  # noqa: BLE001
            log.warning("mcp server %r unreachable (%s): %s", spec.name, spec.url, exc)
            continue
        for tool in available:
            if spec.tools is not None and tool.name not in spec.tools:
                continue
            tname = _tool_name(spec.name, tool.name)

            def _call(_client=client, _tool=tool.name, **kwargs):  # noqa: ANN001, ANN003, ANN202
                # drop unset optional args (langchain passes None defaults)
                clean = {k: v for k, v in kwargs.items() if v is not None}
                return _client.call_tool(_tool, clean)

            desc = (f"[MCP:{spec.name}] {tool.description}").strip()
            out.append(
                StructuredTool.from_function(
                    func=_call,
                    name=tname,
                    description=desc or tname,
                    args_schema=_args_model(tname, tool.input_schema or {}),
                )
            )
    return out
