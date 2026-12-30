"""Tests for the octop-gateway bridge (no network, no model calls)."""

from __future__ import annotations

import asyncio
from pathlib import Path

from agent3.channels.gateway import Agent3Processor, make_dry_run_message


def test_session_key_and_default_workspace(tmp_path: Path) -> None:
    p = Agent3Processor(model="deepseek-flash", output_dir=tmp_path)
    msg = make_dry_run_message("hi")
    key = p.session_key(msg)
    assert key == "dryrun:dryrun-user"
    ws = p._workspace_for(key)
    assert (ws / "systemprompt.md").is_file()
    assert p.session_dir(key) == p.session_dir(key)


def test_processor_yields_message_then_completed(tmp_path: Path, monkeypatch) -> None:
    p = Agent3Processor(model="deepseek-flash", output_dir=tmp_path)
    monkeypatch.setattr(p, "_run_turn", lambda key, text: "pong")

    async def collect() -> list[str]:
        return [ev.type.value async for ev in p(make_dry_run_message("ping"))]

    events = asyncio.run(collect())
    assert "message" in events
    assert events[-1] == "completed"


def test_channel_manager_dispatches_and_delivers(tmp_path: Path) -> None:
    """octop-gateway ChannelManager → our processor → channel send (fake channel, no network)."""
    from octop_gateway.channel import BaseChannel
    from octop_gateway.manager import ChannelManager

    class FakeChannel(BaseChannel):
        channel_type = "fake"

        def __init__(self, processor, **kw):
            super().__init__(processor, **kw)
            self.sent: list[tuple[str, str]] = []

        async def start(self) -> None:
            return None

        async def stop(self) -> None:
            return None

        async def _send_content(self, subject, parts) -> None:
            self.sent.append(("content", [getattr(p, "text", str(p)) for p in parts]))

        async def _send_text(self, subject, text) -> None:
            self.sent.append(("text", text))

        async def _send_media(self, subject, media) -> None:
            self.sent.append(("media", str(media)))

        def parse_inbound(self, raw):
            return raw

    async def scenario() -> list[tuple[str, str]]:
        proc = Agent3Processor(model="deepseek-flash", output_dir=tmp_path)
        proc._run_turn = lambda key, text: f"echo:{text}"  # no model call
        ch = FakeChannel(proc, channel_id="fake1")
        cm = ChannelManager(channels={"fake1": ch})
        await cm.start()
        msg = make_dry_run_message("ping")
        msg.channel_id = "fake1"
        await ch.handle_inbound(msg)
        await asyncio.sleep(0.5)
        return ch.sent

    sent = asyncio.run(scenario())
    assert any(kind == "text" and "echo:ping" in str(value) for kind, value in sent)


def test_history_survives_restart(tmp_path: Path) -> None:
    p = Agent3Processor(model="deepseek-flash", output_dir=tmp_path)
    key = "dryrun:dryrun-user"
    d = p.session_dir(key)
    d.mkdir(parents=True, exist_ok=True)
    (d / "transcript.jsonl").write_text(
        '{"turn": 1, "user": "hello", "assistant": "hi there"}\n', encoding="utf-8"
    )
    p2 = Agent3Processor(model="deepseek-flash", output_dir=tmp_path)
    hist = p2._load_history(key)
    assert [m["role"] for m in hist] == ["user", "assistant"]
    assert hist[0]["content"] == "hello"


def test_prompt_edit_rebuilds_agent(tmp_path: Path) -> None:
    """Editing workspace/systemprompt.md takes effect on the very next turn."""
    from langchain_core.messages import AIMessage

    class FakeAgent:
        def invoke(self, payload, _cfg=None):
            return {"messages": list(payload["messages"]) + [AIMessage(content="ok")]}

    seen: list[str | None] = []

    class FakeSub:
        def build(self, ws, memory_context=None, extra_tools=None):
            seen.append((ws / "systemprompt.md").read_text(encoding="utf-8"))
            return FakeAgent()

    p = Agent3Processor(model="deepseek-flash", output_dir=tmp_path)
    p._substrate_for = lambda key: FakeSub()  # type: ignore[method-assign]
    p._run_turn("s:1", "hi")
    assert len(seen) == 1
    p._workspace_for("s:1").joinpath("systemprompt.md").write_text("NEW PROMPT", encoding="utf-8")
    p._run_turn("s:1", "again")
    assert len(seen) == 2 and seen[-1] == "NEW PROMPT"


def test_html_to_text_strips_scripts_and_keeps_article() -> None:
    from agent3.tools.webtools import html_to_text

    raw = (
        "<html><head><title>Demo</title><style>p{color:red}</style></head><body>"
        "<nav>menu junk</nav><article><h1>Hello</h1><p>world &amp; friends</p></article>"
        "<script>alert(1)</script></body></html>"
    )
    out = html_to_text(raw)
    assert out.startswith("Demo")
    assert "Hello" in out and "world & friends" in out
    assert "color:red" not in out and "alert(1)" not in out and "menu junk" not in out


def test_web_search_uses_mcp_client(monkeypatch) -> None:
    from agent3.tools import webtools

    captured = {}

    class FakeClient:
        def call_tool(self, name, arguments=None):
            captured["name"], captured["args"] = name, arguments
            return "Title: X\nURL: https://x"

    monkeypatch.setattr(webtools, "baidu_search_client", lambda: FakeClient())
    out = webtools.web_search_text("hello", top_k=3)
    assert "Title: X" in out
    assert captured["name"] == "chatCompletions"
    assert captured["args"]["query"] == "hello"
    assert captured["args"]["resource_type_filter"] == [{"type": "web", "top_k": 3}]
