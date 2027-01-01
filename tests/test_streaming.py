"""QQ answer-token streaming: handler filtering, media-line filter, engine deltas."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

from agent3.channels.gateway import Agent3Processor, _StreamMediaFilter
from agent3.core.turn_engine import _TokenStreamHandler


def test_stream_media_filter_drops_media_lines() -> None:
    f = _StreamMediaFilter()
    assert f.feed("hello\nME") == "hello\n"
    assert f.feed("DIA:/tmp/a.png\nbye") == "bye"
    assert f.flush() == ""
    f2 = _StreamMediaFilter()
    assert f2.feed("tail") == "tail"
    assert f2.flush() == ""


def test_token_stream_handler_filters_tool_calls_and_subagents() -> None:
    out: list[str] = []
    h = _TokenStreamHandler(out.append)

    class Chunk:
        def __init__(self, text: str, tool_calls=None) -> None:
            self.text = text
            self.message = SimpleNamespace(tool_call_chunks=tool_calls, tool_calls=None)

    # main graph model call
    h.on_chat_model_start(
        {},
        [],
        run_id="r1",
        metadata={
            "langgraph_checkpoint_ns": "model:main",
            "langgraph_node": "model",
        },
    )
    # a delegate subagent on a different namespace must be ignored
    h.on_chat_model_start(
        {},
        [],
        run_id="r2",
        metadata={
            "langgraph_checkpoint_ns": "model:main|subagent:child",
            "langgraph_node": "model",
        },
    )
    h.on_llm_new_token("pon", run_id="r1", chunk=Chunk("pon"))
    h.on_llm_new_token("g", run_id="r1", chunk=Chunk("g"))
    h.on_llm_new_token("secret", run_id="r2", chunk=Chunk("secret"))
    h.on_llm_new_token("not-text", run_id="r1", chunk=Chunk("", tool_calls=[{"name": "x"}]))
    h.on_llm_end(None, run_id="r1")
    assert "".join(out) == "pong"


def test_gateway_streaming_run_forwards_deltas() -> None:
    class FakeEngine:
        _streaming = True

        def run_turn(self, key: str, text: str, on_delta=None) -> str:
            if on_delta is not None:
                on_delta("po")
                on_delta("ng")
            return "pong"

    proc = object.__new__(Agent3Processor)
    proc.engine = FakeEngine()  # type: ignore[assignment]
    proc._session_meta = {}
    proc.manager = None

    async def run() -> list[tuple[str, str]]:
        return [item async for item in proc._run_turn_streaming(SimpleNamespace(), "k", "hi")]

    events = asyncio.run(run())
    assert events == [("delta", "po"), ("delta", "ng"), ("done", "pong")]
