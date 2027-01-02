"""Minimal MCP (Model Context Protocol) client for agent³.

Streamable-HTTP MCP servers speak JSON-RPC 2.0 over HTTP POST.  Baidu's
Qianfan AI-Search endpoint is stateless (no ``Mcp-Session-Id`` required), so a
client call is: ``initialize`` → the actual request (``tools/list`` or
``tools/call``).  Responses are plain JSON; SSE-framed replies
(``data: {...}``) are unwrapped too.

Built-in: Baidu AI Search (``chatCompletions``), which :mod:`agent3.webtools`
exposes to the agent as ``web_search``.

Multi-server: additional streamable-HTTP **or stdio** MCP servers are configured in
``~/.agent3/mcp.json`` (or ``$AGENT3_MCP_CONFIG``)::

    {"servers": {
      "notes": {"url": "http://127.0.0.1:9100/mcp", "headers": {"Authorization": "Bearer ${TOKEN}"}},
      "knowledge": {"command": "/root/start-knowledge-mcp.sh", "args": [], "timeout": 120},
      "search": {"url": "https://...", "enabled": false, "tools": ["query"]}
    }}

``${VAR}`` in url/headers/args/env is expanded from the environment.

Each server's tools are exposed to the agent as ``mcp_<server>_<tool>`` (see
:func:`make_mcp_tools`).  Unreachable servers are skipped with a warning; they
never break agent construction.
"""

from __future__ import annotations

import json
import logging
import os
import re
import subprocess
import threading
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


class _McpClientBase:
    """Shared MCP methods: ``initialize`` → ``tools/list`` / ``tools/call``."""

    timeout: float
    _initialized: bool

    def _rpc(self, method: str, params: dict | None = None) -> dict:
        raise NotImplementedError

    def _notify(self, method: str) -> None:
        raise NotImplementedError

    def initialize(self) -> dict:
        if self._initialized:
            return {}
        result = self._rpc("initialize", _MCP_INIT)
        try:  # best-effort notification (not all servers need it)
            self._notify("notifications/initialized")
        except Exception:
            pass
        self._initialized = True
        return result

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

    def close(self) -> None:
        return None


class HttpMcpClient(_McpClientBase):
    """Stateless streamable-HTTP MCP client (JSON-RPC 2.0)."""

    def __init__(
        self, url: str, headers: dict[str, str] | None = None, timeout: float = 60.0
    ) -> None:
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
        for raw in reversed(text.splitlines()):
            line = raw.strip()
            if line.startswith("data:"):
                payload = line[5:].strip()
                if payload.startswith("{"):
                    return json.loads(payload)
        raise McpError(f"unexpected MCP response: {text[:120]!r}")

    def _rpc(self, method: str, params: dict | None = None) -> dict:
        self._id += 1
        headers = {
            "Content-Type": "application/json",
            "Accept": "application/json, text/event-stream",
        }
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
        if data.get("error"):
            raise McpError(str(data["error"]))
        return data.get("result") or {}

    def initialize(self) -> dict:
        if self._initialized:
            return {}
        result = self._rpc("initialize", _MCP_INIT)
        try:  # best-effort notification (not all servers need it)
            self._notify("notifications/initialized")
        except Exception:
            pass
        self._initialized = True
        return result

    def _notify(self, method: str) -> None:
        headers = {
            "Content-Type": "application/json",
            "Accept": "application/json, text/event-stream",
        }
        headers.update(self.headers)
        if self._session_id:
            headers["Mcp-Session-Id"] = self._session_id
        http.post(
            self.url,
            headers=headers,
            json={"jsonrpc": "2.0", "method": method},
            timeout=self.timeout,
            retries=0,
        )


def _content_text(result: dict) -> str:
    parts = [
        str(it.get("text") or "") for it in (result.get("content") or []) if isinstance(it, dict)
    ]
    return "\n".join(p for p in parts if p).strip()


def baidu_search_client() -> HttpMcpClient:
    """MCP client for Baidu AI Search (``chatCompletions`` tool)."""
    key = baidu_key()
    if not key:
        raise McpError("BAIDU_SEARCH_API_KEY is not set (env or ~/.hermes/.env)")
    return HttpMcpClient(BAIDU_MCP_URL, headers={"Authorization": f"Bearer {key}"})


class StdioMcpClient(_McpClientBase):
    """Stdio MCP client: JSON-RPC over a child process' stdin/stdout (newline-delimited JSON)."""

    def __init__(
        self,
        command: str,
        args: list[str] | None = None,
        env: dict[str, str] | None = None,
        cwd: str | None = None,
        timeout: float = 60.0,
    ) -> None:
        self.command = command
        self.args = list(args or [])
        self.env = dict(env or {})
        self.cwd = cwd
        self.timeout = timeout
        self._id = 0
        self._initialized = False
        self._proc: subprocess.Popen | None = None
        self._pending: dict[int, dict] = {}
        self._lock = threading.RLock()

    # -- process lifecycle ------------------------------------------------------
    def start(self) -> None:
        if self._proc is not None and self._proc.poll() is None:
            return
        env = os.environ.copy()
        env.update(self.env)
        try:
            self._proc = subprocess.Popen(
                [self.command, *self.args],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                bufsize=1,
                env=env,
                cwd=self.cwd,
            )
        except OSError as exc:
            raise McpError(f"cannot start stdio MCP server {self.command!r}: {exc}") from exc
        threading.Thread(target=self._read_stdout, args=(self._proc,), daemon=True).start()
        threading.Thread(target=self._read_stderr, args=(self._proc,), daemon=True).start()

    @staticmethod
    def _read_stdout(proc: subprocess.Popen) -> None:
        for raw in proc.stdout or []:
            line = raw.strip()
            if not line:
                continue
            try:
                msg = json.loads(line)
            except ValueError:
                log.debug("mcp stdio non-JSON line: %s", line[:200])
                continue
            mid = msg.get("id") if isinstance(msg, dict) else None
            slot = _PENDING.get((id(proc), mid)) if mid is not None else None
            if slot is not None:
                slot["msg"] = msg
                slot["event"].set()

    @staticmethod
    def _read_stderr(proc: subprocess.Popen) -> None:
        for line in proc.stderr or []:
            log.debug("mcp stdio stderr: %s", line.rstrip()[:300])

    def close(self) -> None:
        proc, self._proc = self._proc, None
        if proc is None:
            return
        try:
            proc.terminate()
            proc.wait(timeout=3)
        except Exception:
            try:
                proc.kill()
            except Exception:
                pass

    # -- JSON-RPC over pipes ----------------------------------------------------
    def _send(self, payload: dict) -> None:
        if self._proc is None or self._proc.stdin is None:
            raise McpError("stdio MCP server is not running")
        try:
            self._proc.stdin.write(json.dumps(payload) + "\n")
            self._proc.stdin.flush()
        except (BrokenPipeError, OSError, ValueError) as exc:
            raise McpError(f"stdio MCP write failed: {exc}") from exc

    def _rpc(self, method: str, params: dict | None = None) -> dict:
        with self._lock:
            self.start()
            self._id += 1
            mid = self._id
            assert self._proc is not None
            slot: dict = {"event": threading.Event(), "msg": None}
            _PENDING[(id(self._proc), mid)] = slot
            payload: dict[str, Any] = {"jsonrpc": "2.0", "id": mid, "method": method}
            if params is not None:
                payload["params"] = params
            try:
                self._send(payload)
                if not slot["event"].wait(self.timeout):
                    raise McpError(
                        f"MCP stdio timeout after {self.timeout:g}s waiting for {method}"
                    )
                msg = slot["msg"] or {}
                if msg.get("error"):
                    raise McpError(str(msg["error"]))
                return msg.get("result") or {}
            finally:
                _PENDING.pop((id(self._proc), mid), None)

    def _notify(self, method: str) -> None:
        with self._lock:
            self.start()
            self._send({"jsonrpc": "2.0", "method": method})


#: (id(proc), jsonrpc id) → pending slot shared with the stdout reader thread
_PENDING: dict[tuple[int, int], dict] = {}


# -- multi-server configuration ------------------------------------------------


@dataclass
class McpServer:
    """One configured MCP server (streamable HTTP via ``url`` or stdio via ``command``)."""

    name: str
    url: str = ""
    command: str = ""
    args: list[str] = field(default_factory=list)
    env: dict[str, str] = field(default_factory=dict)
    cwd: str | None = None
    headers: dict[str, str] = field(default_factory=dict)
    timeout: float = 60.0
    enabled: bool = True
    #: optional allow-list of tool names (None = all tools)
    tools: list[str] | None = None
    #: OAuth settings from the server config (``"oauth": {...}`` or ``"auth": "oauth"``)
    oauth: dict[str, Any] | None = None

    @property
    def transport(self) -> str:
        return "stdio" if self.command else "http"

    @property
    def uses_oauth(self) -> bool:
        return isinstance(self.oauth, dict)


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
    except Exception as exc:
        raise McpError(f"invalid MCP config {p}: {exc}") from exc
    raw = data.get("servers") if isinstance(data, dict) else None
    if isinstance(raw, dict):
        items = list(raw.items())
    elif isinstance(raw, list):
        items = [
            (str(s.get("name") or f"server{i}"), s)
            for i, s in enumerate(raw)
            if isinstance(s, dict)
        ]
    else:
        items = []
    servers: list[McpServer] = []
    for name, spec in items:
        if not isinstance(spec, dict):
            continue
        url = _expand(str(spec.get("url") or "")).strip()
        command = _expand(str(spec.get("command") or "")).strip()
        if not url and not command:
            continue
        headers = {str(k): _expand(str(v)) for k, v in (spec.get("headers") or {}).items()}
        env = {str(k): _expand(str(v)) for k, v in (spec.get("env") or {}).items()}
        raw_args = spec.get("args")
        args = [_expand(str(a)) for a in raw_args] if isinstance(raw_args, list) else []
        cwd_raw = spec.get("cwd")
        cwd = str(Path(_expand(str(cwd_raw))).expanduser()) if cwd_raw else None
        tools = spec.get("tools")
        raw_oauth = spec.get("oauth")
        auth_flag = str(spec.get("auth") or "").strip().lower()
        if isinstance(raw_oauth, dict):
            oauth_cfg: dict[str, Any] | None = {
                str(k): _expand(str(v)) if isinstance(v, str) else v for k, v in raw_oauth.items()
            }
        elif raw_oauth is True or auth_flag == "oauth":
            oauth_cfg = {}
        else:
            oauth_cfg = None
        servers.append(
            McpServer(
                name=str(name or url or command),
                url=url,
                command=command,
                args=args,
                env=env,
                cwd=cwd,
                headers=headers,
                timeout=float(spec.get("timeout") or 60.0),
                enabled=bool(spec.get("enabled", True)),
                tools=[str(t) for t in tools] if isinstance(tools, list) else None,
                oauth=oauth_cfg,
            )
        )
    return servers


_VAR_RE = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)\}")


def _expand(value: str) -> str:
    """Expand ``${VAR}`` placeholders from the environment (missing → empty string)."""
    return _VAR_RE.sub(lambda m: os.environ.get(m.group(1), ""), value)


def make_client(server: McpServer) -> _McpClientBase:
    """Build the transport client for ``server`` (stdio when ``command`` is set, else HTTP)."""
    if server.command:
        return StdioMcpClient(
            server.command, server.args, server.env, server.cwd, timeout=server.timeout
        )
    headers = dict(server.headers)
    if server.uses_oauth and "Authorization" not in headers:
        from ..core import mcp_oauth

        try:
            headers.update(mcp_oauth.authorization_headers(server.name))
        except mcp_oauth.McpOAuthError as exc:
            raise McpError(str(exc)) from exc
    return HttpMcpClient(server.url, headers=headers, timeout=server.timeout)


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
        client = (client_factory or make_client)(spec)
        try:
            available = client.list_tools()
        except Exception as exc:
            log.warning(
                "mcp server %r unreachable (%s): %s", spec.name, spec.url or spec.command, exc
            )
            try:
                client.close()
            except Exception:
                pass
            continue
        for tool in available:
            if spec.tools is not None and tool.name not in spec.tools:
                continue
            tname = _tool_name(spec.name, tool.name)

            def _call(_client=client, _tool=tool.name, **kwargs):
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
