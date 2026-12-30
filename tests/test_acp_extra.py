"""ACP edge cases: chunking, approver cancel/failure, processor cwd allow-list, prompt/cancel/serve paths."""

from __future__ import annotations

import asyncio
from pathlib import Path
from types import SimpleNamespace

import pytest
from acp import RequestError

from agent3.channels.acp import (
    AcpAgent,
    AcpApprover,
    _chunk_text,
    make_acp_processor,
    run_acp_stdio,
    serve_acp,
)


class FakeEngine:
    def __init__(self, fail: bool = False) -> None:
        self.calls: list[tuple[str, str]] = []
        self.fail = fail
        self.fail_workspace = False
        self.history: dict[str, list] = {}

    def load_history(self, key: str) -> list:
        return list(self.history.get(key, []))

    def workspace_for(self, key: str):  # noqa: ANN201, ARG002
        if self.fail_workspace:
            raise RuntimeError("workspace boom")
        return None

    def run_turn(self, key: str, text: str) -> str:  # noqa: ARG002
        self.calls.append((key, text))
        if self.fail:
            raise RuntimeError("turn boom")
        return "ANSWER"


class FakeProc:
    def __init__(self, fail: bool = False, base_dir: Path | None = None) -> None:
        self.engine = FakeEngine(fail=fail)
        self.acp_approver = None
        self.cwds: dict = {}
        self.registered: list[tuple[str, str]] = []
        self.base_dir = base_dir
        self.history: dict[str, list] = {}

    def load_history(self, key: str) -> list:
        return list(self.history.get(key, []))

    def register_cwd(self, key: str, cwd: str) -> None:
        self.registered.append((key, cwd))

    def session_dir(self, key: str) -> Path:
        if self.base_dir is None:
            raise RuntimeError("no session dir in fake")
        import hashlib

        return self.base_dir / hashlib.sha1(key.encode()).hexdigest()[:12]


class FakeConn:
    def __init__(self) -> None:
        self.updates: list = []

    async def session_update(self, session_id: str, update):  # noqa: ANN001, ANN201
        self.updates.append((session_id, update))


def test_chunk_text_and_approver_cancel_and_failure(caplog) -> None:
    assert _chunk_text("") == []
    assert _chunk_text("abcdef", size=2) == ["ab", "cd", "ef"]

    ap = AcpApprover()
    fut = SimpleNamespace(cancelled=False)

    def _cancel() -> None:
        fut.cancelled = True

    fut.cancel = _cancel
    ap._pending = fut  # noqa: SLF001
    ap.cancel("sess-1")
    assert fut.cancelled is True
    ap.cancel()  # no pending afterwards? still set → cancel again harmless
    ap._pending = None  # noqa: SLF001
    ap.cancel("sess-1")

    # no connection bound → deny
    assert ap.ask("execute", {"a": 1}, "why") is False

    loop = asyncio.new_event_loop()
    try:

        class BadConn:
            def request_permission(self, **kw):  # noqa: ANN003
                raise RuntimeError("synchronous boom")

        ap.bind(BadConn(), loop, "s1")
        with caplog.at_level("WARNING"):
            assert ap.ask("execute", {"a": 1}, "why") is False
        assert "permission request could not be sent" in caplog.text
    finally:
        loop.close()


def test_make_acp_processor_cwd_and_approvers(tmp_path: Path) -> None:
    proc = make_acp_processor(output_dir=tmp_path, security="standard", model="m")
    proc.register_cwd("acp:1", "\x00bad")
    proc.register_cwd("acp:1", str(tmp_path / "missing-dir"))
    assert proc._cwds == {}  # noqa: SLF001
    proc.register_cwd("acp:1", str(tmp_path))
    assert proc._cwds["acp:1"] == tmp_path.resolve()  # noqa: SLF001
    assert tmp_path.resolve() in proc._allow_paths_for("acp:1")  # noqa: SLF001
    assert proc._allow_paths_for("acp:none") == proc.engine.allow_paths  # noqa: SLF001
    assert proc._make_approver("acp:1")("execute", {}, "r") is False  # noqa: SLF001  (no approver → deny)

    ap = AcpApprover()
    proc2 = make_acp_processor(output_dir=tmp_path, security="standard", model="m", approver=ap)
    assert proc2._make_approver("acp:1") == ap.ask  # noqa: SLF001

    auto = make_acp_processor(
        output_dir=tmp_path, security="standard", model="m", auto_approve=True
    )
    assert auto._make_approver("acp:1")("execute", {}, "r") is True  # noqa: SLF001


def test_agent_prompt_edges(tmp_path: Path) -> None:
    proc = FakeProc()
    agent = AcpAgent(proc)
    agent.on_connect(FakeConn())

    async def go() -> None:
        with pytest.raises(RequestError):
            await agent.prompt("missing", [])

        resp = await agent.new_session(cwd=str(tmp_path), mcp_servers=["a", "b"])
        sid = resp.session_id
        assert sid == "acp-1" and proc.registered == [(f"acp:{sid}", str(tmp_path))]

        # dict blocks + non-text blocks; cwd prefix injected
        out = await agent.prompt(
            sid, [{"type": "text", "text": "hello"}, {"type": "image"}, "junk"]
        )
        assert out.stop_reason == "end_turn"
        assert proc.engine.calls[-1] == (f"acp:{sid}", f"[ACP client cwd: {tmp_path}]\nhello")
        assert agent._conn.updates and agent._conn.updates[-1][1].content.text == "ANSWER"  # noqa: SLF001

        # without connection: no crash, no session_update
        agent2 = AcpAgent(proc)
        resp2 = await agent2.new_session(cwd="")
        out2 = await agent2.prompt(resp2.session_id, [SimpleNamespace(type="text", text="hi")])
        assert out2.stop_reason == "end_turn" and proc.engine.calls[-1] == (
            f"acp:{resp2.session_id}",
            "hi",
        )

        # run_turn failure → error text streamed back
        bad = AcpAgent(FakeProc(fail=True))
        bad.on_connect(FakeConn())
        rb = await bad.new_session(cwd="")
        ob = await bad.prompt(rb.session_id, [{"type": "text", "text": "x"}])
        assert ob.stop_reason == "end_turn"
        assert "error: turn boom" in bad._conn.updates[-1][1].content.text  # noqa: SLF001

    asyncio.run(go())


def test_agent_cancel_binds_approver_and_workspace_failure(tmp_path: Path) -> None:
    proc = FakeProc()
    binds: list = []
    cancels: list = []

    class Appr:
        def bind(self, conn, loop, sid):  # noqa: ANN001
            binds.append((conn, sid))

        def cancel(self, sid):  # noqa: ANN001
            cancels.append(sid)

    proc.acp_approver = Appr()
    agent = AcpAgent(proc)
    conn = FakeConn()
    agent.on_connect(conn)

    async def go() -> None:
        # workspace_for raises → logged, session still created
        proc.engine.fail_workspace = True
        resp = await agent.new_session(cwd="/tmp")
        sid = resp.session_id

        # a prompt binds the approver with the running loop + session id
        await agent.prompt(sid, [{"type": "text", "text": "hi"}])
        assert binds and binds[-1][0] is conn and binds[-1][1] == sid

        # cancel while a prompt is running → approver.cancel called and prompt returns cancelled
        import threading

        started = threading.Event()
        release = threading.Event()

        def slow_run_turn(key, text):  # noqa: ANN001, ARG002
            started.set()
            release.wait(5)
            return "LATE"

        proc.engine.run_turn = slow_run_turn
        task = asyncio.create_task(agent.prompt(sid, [{"type": "text", "text": "again"}]))
        await asyncio.to_thread(started.wait, 3)
        await agent.cancel(sid)
        assert cancels == [sid]
        release.set()
        out = await task
        assert out.stop_reason == "cancelled"
        assert conn.updates[-1][1].content.text != "LATE"

    asyncio.run(go())


def test_serve_acp_and_run_acp_stdio(monkeypatch) -> None:
    import acp as acp_pkg

    seen: dict = {}

    async def fake_run_agent(agent):  # noqa: ANN001
        seen["agent"] = agent

    monkeypatch.setattr(acp_pkg, "run_agent", fake_run_agent)
    proc = FakeProc()
    asyncio.run(serve_acp(proc))
    assert isinstance(seen["agent"], AcpAgent) and seen["agent"].processor is proc

    seen.clear()
    run_acp_stdio(proc)
    assert isinstance(seen["agent"], AcpAgent)


async def _noop() -> None:
    return None


def test_prompt_image_blocks_saved_and_annotated(tmp_path: Path) -> None:
    import base64
    import io

    from PIL import Image

    buf = io.BytesIO()
    Image.new("RGB", (6, 6), color=(9, 9, 9)).save(buf, format="PNG")
    raw = buf.getvalue()
    b64 = base64.b64encode(raw).decode()

    proc = FakeProc(base_dir=tmp_path)
    agent = AcpAgent(proc)
    agent.on_connect(FakeConn())

    async def go() -> None:
        sid = (await agent.new_session(cwd="")).session_id
        key = f"acp:{sid}"
        # dict block with camelCase mimeType + one pydantic-style block + junk blocks
        blocks = [
            {"type": "text", "text": "看看这张图"},
            {"type": "image", "data": b64, "mimeType": "image/png"},
            SimpleNamespace(type="image", data=b64, mime_type="image/png"),  # duplicate → same file
            SimpleNamespace(
                type="image", data="!!!!", mime_type="image/png"
            ),  # undecodable/empty → skipped
            SimpleNamespace(type="image"),  # no data → skipped
        ]
        await agent.prompt(sid, blocks)
        expected = proc.session_dir(key) / "images"
        saved = list(expected.glob("img-*.png"))
        assert len(saved) == 1 and saved[0].read_bytes() == raw
        sent = proc.engine.calls[-1]
        assert sent[0] == key and "看看这张图" in sent[1]
        assert "vision_analyze(image='" in sent[1] and saved[0].as_posix() in sent[1]

        # image-only prompt still produces a usable turn (no cwd prefix)
        await agent.prompt(sid, [{"type": "image", "data": b64, "mime_type": "image/png"}])
        assert proc.engine.calls[-1][1].startswith("[用户发送了图片，已保存到 ")

    asyncio.run(go())


def test_prompt_image_without_session_dir_is_skipped(caplog) -> None:
    import base64

    proc = FakeProc(base_dir=None)  # session_dir raises
    agent = AcpAgent(proc)

    async def go() -> None:
        sid = (await agent.new_session(cwd="")).session_id
        await agent.prompt(
            sid,
            [
                {
                    "type": "image",
                    "data": base64.b64encode(b"abc").decode(),
                    "mime_type": "image/png",
                },
                {"type": "text", "text": "hi"},
            ],
        )
        assert proc.engine.calls[-1] == (f"acp:{sid}", "hi")

    with caplog.at_level("WARNING"):
        asyncio.run(go())
    assert "session_dir unavailable" in caplog.text


def test_block_attr_and_save_image_helper(tmp_path: Path) -> None:
    from agent3.channels.acp import _block_attr, _save_image_block

    assert _block_attr({"type": "image", "mimeType": "a/b"}, "mime_type") == "a/b"
    assert _block_attr({"type": "text"}, "text", "") == ""
    assert _block_attr(SimpleNamespace(type="text", text="x"), "text") == "x"
    assert _save_image_block({"data": ""}, tmp_path) is None
    assert _save_image_block(SimpleNamespace(data=None), tmp_path) is None
    assert _save_image_block({"data": "!!!!"}, tmp_path) is None
    out = _save_image_block({"data": "QUJD", "mimeType": "application/octet-stream"}, tmp_path)
    assert out is not None and out.read_bytes() == b"ABC"


def test_prompt_with_sdk_image_block(tmp_path: Path) -> None:
    import base64

    from acp.schema import ImageContentBlock, TextContentBlock

    raw = b"\x89PNG\r\n\x1a\n" + b"0" * 40
    proc = FakeProc(base_dir=tmp_path)
    agent = AcpAgent(proc)

    async def go() -> None:
        sid = (await agent.new_session(cwd="")).session_id
        await agent.prompt(
            sid,
            [
                TextContentBlock(text="what is this?"),
                ImageContentBlock(data=base64.b64encode(raw).decode(), mime_type="image/png"),
            ],
        )
        key, text = proc.engine.calls[-1]
        assert "what is this?" in text and "vision_analyze(image='" in text
        files = list((proc.session_dir(key) / "images").glob("img-*.png"))
        assert len(files) == 1 and files[0].read_bytes() == raw

    asyncio.run(go())


def test_message_text_helper() -> None:
    from agent3.channels.acp import _message_text

    assert _message_text({"role": "user", "content": "hi"}) == ("hi", "user")
    assert _message_text({"role": "assistant", "content": "yo"}) == ("yo", "assistant")
    assert _message_text({"role": "tool", "content": "x"}) == ("x", "")
    assert _message_text(
        {
            "role": "human",
            "content": [{"type": "text", "text": "a"}, {"x": 1}, SimpleNamespace(text="b")],
        }
    ) == ("a\nb", "user")
    assert _message_text(SimpleNamespace(type="ai", content="from-obj")) == (
        "from-obj",
        "assistant",
    )
    assert _message_text(SimpleNamespace(type="human", content="  ")) == ("", "user")


def test_load_session_replays_history_and_advances_counter(tmp_path: Path) -> None:
    from acp.schema import LoadSessionResponse

    proc = FakeProc(base_dir=tmp_path)
    proc.engine.history["acp:acp-3"] = [
        {"role": "user", "content": "q1"},
        {"role": "assistant", "content": "a1"},
        {"role": "tool", "content": "skip-me"},
        {"role": "user", "content": [{"type": "text", "text": "q2"}]},
        SimpleNamespace(type="human", content="q3"),
    ]
    agent = AcpAgent(proc)
    conn = FakeConn()
    agent.on_connect(conn)

    async def go() -> None:
        resp = await agent.load_session(cwd=str(tmp_path), session_id="acp-3", mcp_servers=["m"])
        assert isinstance(resp, LoadSessionResponse)
        kinds = [type(u).__name__ for _, u in conn.updates]
        assert kinds == [
            "UserMessageChunk",
            "AgentMessageChunk",
            "UserMessageChunk",
            "UserMessageChunk",
        ]
        assert [u.content.text for _, u in conn.updates] == ["q1", "a1", "q2", "q3"]
        assert all(sid == "acp-3" for sid, _ in conn.updates)
        assert proc.registered[-1] == ("acp:acp-3", str(tmp_path))

        # the resumed session can prompt, and new_session continues numbering after acp-3
        await agent.prompt("acp-3", [{"type": "text", "text": "hello again"}])
        key, text = proc.engine.calls[-1]
        assert key == "acp:acp-3" and text.endswith("hello again") and "ACP client cwd:" in text
        ns = await agent.new_session(cwd="")
        assert ns.session_id == "acp-4"

    asyncio.run(go())


def test_load_session_errors_and_no_connection(tmp_path: Path) -> None:
    proc = FakeProc(base_dir=tmp_path)
    agent = AcpAgent(proc)

    async def go() -> None:
        # nothing on disk and no history → not found
        try:
            await agent.load_session(cwd="", session_id="acp-request-missing")
            raise AssertionError("expected RequestError")
        except RequestError as exc:
            assert exc.code == -32002  # type: ignore[attr-defined]

        # a session directory that exists (even without messages) loads fine; no conn → no replay
        sdir = proc.session_dir("acp:acp-9")
        sdir.mkdir(parents=True)
        resp = await agent.load_session(cwd="", session_id="acp-9")
        assert resp is not None and agent._conn is None  # noqa: SLF001

        # engine history failure + existing dir → treated as empty, still loads
        class BoomEngine(FakeEngine):
            def load_history(self, key: str):  # noqa: ANN201, ARG002
                raise RuntimeError("disk error")

        proc.engine = BoomEngine()
        resp2 = await agent.load_session(cwd="", session_id="acp-9")
        assert resp2 is not None

    asyncio.run(go())
