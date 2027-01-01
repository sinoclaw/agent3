"""Tests for plugin-registered LangChain tools (AGENT3_PLUGIN_TOOLS)."""

from __future__ import annotations

from pathlib import Path

import pytest

from agent3.core.hooks import PluginAPI, load_plugin_tools


def _write_tool_plugin(ws: Path, name: str = "tools_demo") -> None:
    d = ws / "plugin"
    d.mkdir(exist_ok=True)
    (d / f"{name}.py").write_text(
        "from langchain_core.tools import tool\n"
        "\n"
        "@tool\n"
        "def plugin_ping(text: str) -> str:\n"
        '    """Echo text through a plugin tool."""\n'
        '    return "pong:" + text\n'
        "\n"
        "def register(api):\n"
        "    api.register_tool(plugin_ping)\n",
        encoding="utf-8",
    )


def test_plugin_api_validates_tool() -> None:
    api = PluginAPI("plugin/x.py")

    def named() -> str:
        """Docstring."""
        return "ok"

    api.register_tool(named)
    assert api.tools == [named]
    with pytest.raises(ValueError):
        api.register_tool(42)
    with pytest.raises(ValueError):
        api.register_tool(lambda: "no-name")


def test_load_plugin_tools(tmp_path: Path) -> None:
    _write_tool_plugin(tmp_path)
    tools = load_plugin_tools(tmp_path)
    assert len(tools) == 1
    assert tools[0].name == "plugin_ping"
    assert tools[0].invoke({"text": "hi"}) == "pong:hi"


def test_substrate_loads_plugin_tools_only_when_enabled(tmp_path: Path, monkeypatch) -> None:
    from agent3.core import substrate as SUB

    _write_tool_plugin(tmp_path)
    cap: dict = {}
    monkeypatch.setattr(SUB, "build_agent", lambda **kw: cap.update(kw) or "AGENT")
    flags = {
        "model": object(),
        "security": "standard",
        "web": False,
        "browser": False,
        "vision": False,
        "tts": False,
        "imagegen": False,
        "stt": False,
        "video": False,
        "a2a_client": False,
        "mcp_servers": False,
        "cognition": False,
        "worldgraph": False,
        "workflow": False,
    }
    monkeypatch.delenv("AGENT3_PLUGIN_TOOLS", raising=False)
    sub = SUB.DeepAgentsSubstrate(**flags)
    sub.build(tmp_path)
    assert sub.last_plugin_tools == []
    assert "plugin_ping" not in {getattr(t, "name", "") for t in cap["tools"]}

    monkeypatch.setenv("AGENT3_PLUGIN_TOOLS", "1")
    cap.clear()
    sub2 = SUB.DeepAgentsSubstrate(**flags)
    sub2.build(tmp_path)
    assert sub2.last_plugin_tools == ["plugin_ping"]
    assert "plugin_ping" in {getattr(t, "name", "") for t in cap["tools"]}
