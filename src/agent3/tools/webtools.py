"""Web tools for agent³: ``web_search`` (Baidu AI Search MCP) + ``web_extract`` (fetch → text).

The search backend is the same Baidu Qianfan AI-search MCP endpoint Hermes uses
(``https://qianfan.baidubce.com/v2/ai_search/mcp``, tool ``chatCompletions``).
The API key is read from the environment or from ``~/.hermes/.env``
(``BAIDU_SEARCH_API_KEY``) — never stored in the repo.

This host cannot reach DuckDuckGo (timeout), so Baidu is the default provider.
"""

from __future__ import annotations

import html as _html
import re

from ..core.ssrf import UnsafeAgentFetchUrlError, validate_agent_fetch_url
from ..infra import http as _http
from .mcp import McpError, baidu_search_client


def web_search_text(query: str, top_k: int = 8, max_chars: int = 6000) -> str:
    """Search the web through the Baidu MCP server; returns title/content/URL blocks."""
    top_k = min(max(int(top_k), 1), 10)
    try:
        text = baidu_search_client().call_tool(
            "chatCompletions",
            {"query": query, "resource_type_filter": [{"type": "web", "top_k": top_k}]},
        )
    except McpError as exc:
        return f"search error: {exc}"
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
    if not re.match(r"^https?://", url.strip()):
        return "web_extract only accepts http(s) URLs"
    try:
        validate_agent_fetch_url(url.strip())
    except UnsafeAgentFetchUrlError as exc:
        return f"web_extract blocked: {exc}"
    headers = {
        "User-Agent": (
            "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
            "(KHTML, like Gecko) Chrome/124.0 Safari/537.36"
        ),
        "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
    }
    try:
        resp = _http.get(url.strip(), timeout=30.0, headers=headers, retries=1)
    except Exception as exc:
        return f"fetch failed: {type(exc).__name__}: {exc}"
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
