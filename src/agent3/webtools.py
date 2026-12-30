"""Web tools for agent³: ``web_search`` (Baidu AI Search MCP) + ``web_extract`` (fetch → text).

The search backend is the same Baidu Qianfan AI-search MCP endpoint Hermes uses
(``https://qianfan.baidubce.com/v2/ai_search/mcp``, tool ``chatCompletions``).
The API key is read from the environment or from ``~/.hermes/.env``
(``BAIDU_SEARCH_API_KEY``) — never stored in the repo.

This host cannot reach DuckDuckGo (timeout), so Baidu is the default provider.
"""

from __future__ import annotations

import html as _html
import os
import re
from pathlib import Path

BAIDU_MCP_URL = "https://qianfan.baidubce.com/v2/ai_search/mcp"
_MCP_INIT = {
    "protocolVersion": "2025-03-26",
    "capabilities": {},
    "clientInfo": {"name": "agent3", "version": "0.1"},
}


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


def _mcp_call(method: str, params: dict | None = None, timeout: float = 60.0) -> dict:
    """POST one JSON-RPC request to the Baidu MCP endpoint (stateless: initialize + call)."""
    import httpx

    key = baidu_key()
    if not key:
        raise RuntimeError("BAIDU_SEARCH_API_KEY is not set (env or ~/.hermes/.env)")
    headers = {
        "Authorization": f"Bearer {key}",
        "Content-Type": "application/json",
        "Accept": "application/json, text/event-stream",
    }
    payload: dict = {"jsonrpc": "2.0", "id": 1, "method": method}
    if params is not None:
        payload["params"] = params
    with httpx.Client(timeout=timeout) as client:
        client.post(
            BAIDU_MCP_URL,
            headers=headers,
            json={"jsonrpc": "2.0", "id": 0, "method": "initialize", "params": _MCP_INIT},
        )
        resp = client.post(BAIDU_MCP_URL, headers=headers, json=payload)
        resp.raise_for_status()
        return resp.json()


def web_search_text(query: str, top_k: int = 8, max_chars: int = 6000) -> str:
    """Search the web; returns Baidu's result block (title / content / URL per hit)."""
    top_k = min(max(int(top_k), 1), 10)
    data = _mcp_call(
        "tools/call",
        {
            "name": "chatCompletions",
            "arguments": {
                "query": query,
                "resource_type_filter": [{"type": "web", "top_k": top_k}],
            },
        },
    )
    if "error" in data:
        return f"search error: {data['error']}"
    content = (data.get("result") or {}).get("content") or []
    parts = [str(item.get("text") or "") for item in content if isinstance(item, dict)]
    text = "\n".join(parts).strip()
    if not text:
        return "(no results)"
    return text[:max_chars]


_TAG_RE = re.compile(r"(?is)<(script|style|noscript|svg|head)[^>]*>.*?</\1>")
_STRIP_RE = re.compile(r"(?s)<[^>]+>")
_TITLE_RE = re.compile(r"(?is)<title[^>]*>(.*?)</title>")


def html_to_text(raw: str) -> str:
    """Very small readability-ish HTML → text converter (no external dependency)."""
    title = ""
    m = _TITLE_RE.search(raw)
    if m:
        title = _html.unescape(m.group(1)).strip()
    article = re.search(r"(?is)<article[^>]*>(.*?)</article>", raw)
    body = article.group(1) if article else raw
    body = _TAG_RE.sub(" ", body)
    body = _STRIP_RE.sub(" ", body)
    body = _html.unescape(body)
    body = re.sub(r"[ \t\xa0]+", " ", body)
    body = re.sub(r"\s*\n\s*", "\n", body)
    body = re.sub(r"\n{2,}", "\n", body).strip()
    return f"{title}\n{body}".strip() if title else body


def web_extract_text(url: str, max_chars: int = 6000) -> str:
    """Fetch ``url`` (http/https only) and return its readable text."""
    import httpx

    if not re.match(r"^https?://", url.strip()):
        return "web_extract only accepts http(s) URLs"
    headers = {
        "User-Agent": (
            "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
            "(KHTML, like Gecko) Chrome/124.0 Safari/537.36"
        ),
        "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
    }
    try:
        resp = httpx.get(url.strip(), follow_redirects=True, timeout=30.0, headers=headers)
    except Exception as exc:  # noqa: BLE001
        return f"fetch failed: {type(exc).__name__}: {exc}"
    if resp.status_code >= 400:
        return f"fetch failed: HTTP {resp.status_code}"
    ctype = resp.headers.get("content-type", "")
    if "html" in ctype or "<html" in resp.text[:500].lower():
        text = html_to_text(resp.text)
    else:
        text = resp.text
    return text[:max_chars]


def make_web_tools(url: str | None = None) -> list:
    """LangChain tools for ``create_deep_agent(tools=...)``."""
    from langchain_core.tools import tool

    @tool
    def web_search(query: str, top_k: int = 8) -> str:
        """Search the web for current information. Returns results with title, snippet and URL."""
        return web_search_text(query, top_k=top_k)

    @tool
    def web_extract(url: str, max_chars: int = 6000) -> str:
        """Fetch a web page and return its readable text (title + body)."""
        return web_extract_text(url, max_chars=max_chars)

    return [web_search, web_extract]
