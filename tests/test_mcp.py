"""Tests for the minimal streamable-HTTP MCP client (no network)."""

from __future__ import annotations

from agent3.tools.mcp import HttpMcpClient, McpTool


def test_parse_json_and_sse() -> None:
    assert HttpMcpClient._parse('{"jsonrpc":"2.0","id":1,"result":{"tools":[]}}')["result"] == {
        "tools": []
    }
    sse = 'event: message\ndata: {"jsonrpc":"2.0","id":1,"result":{"ok":true}}\n\n'
    assert HttpMcpClient._parse(sse)["result"] == {"ok": True}


def test_list_tools_and_call_tool() -> None:
    client = HttpMcpClient("http://mcp.invalid")
    client._notify = lambda method: None  # type: ignore[method-assign]
    calls: list[tuple[str, dict | None]] = []

    def fake_rpc(method, params=None):
        calls.append((method, params))
        if method == "initialize":
            return {"protocolVersion": "2025-03-26"}
        if method == "tools/list":
            return {
                "tools": [
                    {
                        "name": "chatCompletions",
                        "description": "search",
                        "inputSchema": {"type": "object"},
                    }
                ]
            }
        if method == "tools/call":
            return {
                "content": [
                    {"type": "text", "text": "Title: X"},
                    {"type": "text", "text": "URL: https://x"},
                ]
            }
        raise AssertionError(method)

    client._rpc = fake_rpc  # type: ignore[method-assign]
    tools = client.list_tools()
    assert tools == [
        McpTool(name="chatCompletions", description="search", input_schema={"type": "object"})
    ]
    assert calls[0][0] == "initialize" and calls[1][0] == "tools/list"

    out = client.call_tool("chatCompletions", {"query": "hi"})
    assert out == "Title: X\nURL: https://x"
    assert calls[-1] == ("tools/call", {"name": "chatCompletions", "arguments": {"query": "hi"}})
    # initialize happens once per client
    assert [m for m, _ in calls].count("initialize") == 1
