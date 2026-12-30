"""Gateway processor extra paths: cron, approval edge cases, inbound branches, transcripts, cron loop."""

from __future__ import annotations

import asyncio
import base64
import io
from pathlib import Path
from types import SimpleNamespace

from langchain_core.messages import AIMessage

from agent3.channels import gateway as gw
from agent3.tools.cron import CronJob


def _png() -> bytes:
    from PIL import Image

    buf = io.BytesIO()
    Image.new("RGB", (8, 8), color=(1, 2, 3)).save(buf, format="PNG")
    return buf.getvalue()


def test_cron_tools_meta_and_missing(tmp_path: Path, monkeypatch) -> None:
    calls: list = []
    monkeypatch.setattr(
        gw, "make_cron_tools", lambda store, key, **kw: calls.append((key, kw)) or ["T"]
    )
    proc = gw.Agent3Processor(model="m", output_dir=tmp_path)
    assert proc._cron_tools("k") is None  # noqa: SLF001
    proc.cron_store = object()
    assert proc._cron_tools("k") == ["T"]  # noqa: SLF001
    assert calls[-1] == ("k", {"channel_id": "", "subject": None, "label": "k"})
    proc._session_meta["k"] = {"channel_id": "qq-main", "subject": {"subject_id": "u"}}  # noqa: SLF001
    proc._cron_tools("k")  # noqa: SLF001
    assert calls[-1][1]["channel_id"] == "qq-main" and calls[-1][1]["subject"] == {
        "subject_id": "u"
    }


def test_approval_without_meta_and_prompt_errors(tmp_path: Path, monkeypatch, caplog) -> None:
    proc = gw.Agent3Processor(model="m", output_dir=tmp_path)

    class Mgr:
        def __init__(self) -> None:
            self.channel = None

        def get_channel(self, cid):  # noqa: ANN001, ANN201
            return self.channel

    proc.manager = Mgr()
    proc._loop = asyncio.new_event_loop()  # noqa: SLF001  (just non-None)
    try:
        assert proc._make_approver("qq-main:u1")("execute", {}, "why") is False  # noqa: SLF001  meta missing → no channel
    finally:
        proc._loop.close()

    # _send_approval_prompt: channel missing → warning, returns
    req = gw.PendingApproval("execute", {"command": "ls"}, "r")
    loop = asyncio.new_event_loop()
    try:
        loop.run_until_complete(proc._send_approval_prompt("qq-main", {"subject_id": "u"}, req))  # noqa: SLF001
        assert "no channel" in caplog.text

        class BadChannel:
            async def push_text(self, *a, **k):  # noqa: ANN002, ANN003, ANN002
                raise RuntimeError("push failed")

        proc.manager.channel = BadChannel()
        with caplog.at_level("ERROR"):
            loop.run_until_complete(proc._send_approval_prompt("qq-main", {"subject_id": "u"}, req))  # noqa: SLF001
        assert "approval prompt push failed" in caplog.text
    finally:
        loop.close()


def test_approval_timeout_path(tmp_path: Path) -> None:
    proc = gw.Agent3Processor(model="m", output_dir=tmp_path)
    proc.approval_timeout = 0.05

    class Chan:
        async def push_text(self, *a, **k):  # noqa: ANN002, ANN003
            return None

    class Mgr:
        def get_channel(self, cid):  # noqa: ANN001, ANN201
            return Chan()

    async def go() -> bool:
        proc.manager = Mgr()
        proc._loop = asyncio.get_running_loop()  # noqa: SLF001
        proc._session_meta["qq-main:u1"] = {"channel_id": "qq-main", "subject": {"subject_id": "u"}}  # noqa: SLF001
        approver = proc._make_approver("qq-main:u1")  # noqa: SLF001
        return await asyncio.to_thread(approver, "execute", {"command": "ls"}, "why")

    assert asyncio.run(go()) is False


def test_call_inbound_branches(tmp_path: Path, monkeypatch) -> None:
    from octop_gateway.models import ChannelSubject, ImageContent, InboundMessage, TextContent

    proc = gw.Agent3Processor(model="m", output_dir=tmp_path)
    subj = ChannelSubject(subject_id="u1", chat_type="direct")

    def _msg(content):  # noqa: ANN001, ANN202
        return InboundMessage(
            channel_id="qq-main", channel_type="qq", channel_subject=subj, content=content
        )

    async def collect(m):  # noqa: ANN001, ANN202
        return [ev async for ev in proc(m)]

    # image only (no text) → vision note
    seen: dict = {}
    monkeypatch.setattr(proc, "_run_turn", lambda key, text: seen.update(text=text) or "ok")  # noqa: SLF001
    evs = asyncio.run(
        collect(_msg([ImageContent(data=base64.b64encode(_png()).decode(), mime_type="image/png")]))
    )
    texts = [getattr(ev.content[0], "text", "") for ev in evs if ev.content]
    assert texts == ["ok"] and "vision_analyze" in seen["text"]

    # empty message → （收到空消息）
    evs = asyncio.run(collect(_msg([TextContent(text="   ")])))
    assert any("收到空消息" in getattr(ev.content[0], "text", "") for ev in evs if ev.content)

    # turn raises → friendly error
    def boom(key, text):  # noqa: ANN001, ANN202, ARG001
        raise RuntimeError("kaput")

    monkeypatch.setattr(proc, "_run_turn", boom)  # noqa: SLF001
    evs = asyncio.run(collect(_msg([TextContent(text="hi")])))
    assert any(
        "出了点问题：RuntimeError" in getattr(ev.content[0], "text", "") for ev in evs if ev.content
    )

    # outbound media failure is logged but turn still completes
    shot = tmp_path / "shot.png"
    shot.write_bytes(_png())
    monkeypatch.setattr(proc, "_run_turn", lambda key, text: f"body\nMEDIA:{shot}")  # noqa: SLF001
    monkeypatch.setattr(
        gw, "outbound_part", lambda p: (_ for _ in ()).throw(RuntimeError("bad media"))
    )
    evs = asyncio.run(collect(_msg([TextContent(text="send")])))
    assert any(getattr(ev.content[0], "text", "") == "body" for ev in evs if ev.content)

    # message without channel_subject still runs
    proc2 = gw.Agent3Processor(model="m", output_dir=tmp_path)
    monkeypatch.setattr(proc2, "_run_turn", lambda key, text: "plain")  # noqa: SLF001
    msg = SimpleNamespace(text="hello", channel_id="c", content=[])

    async def go2():
        return [ev async for ev in proc2(msg)]

    evs = asyncio.run(go2())
    assert any(getattr(ev.content[0], "text", "") == "plain" for ev in evs if ev.content)


def test_save_transcripts_and_deliver_push(tmp_path: Path, monkeypatch, caplog) -> None:
    proc = gw.Agent3Processor(model="m", output_dir=tmp_path)
    proc._histories["qq-main:u1"] = [AIMessage(content="hi")]  # noqa: SLF001
    gw.save_transcripts(proc)
    assert (proc.session_dir("qq-main:u1") / "trajectory.md").is_file()

    job = CronJob(
        id="j1",
        schedule="every 1m",
        prompt="p",
        session_key="k",
        channel_id="qq-main",
        subject={"subject_id": "u"},
    )
    pushed: list = []

    class Chan:
        async def push_text(self, target, text):  # noqa: ANN001
            pushed.append(text)

    class Mgr:
        def get_channel(self, cid):  # noqa: ANN001, ANN201
            return Chan()

    assert asyncio.run(gw._deliver_push(Mgr(), job, "hello")) is True and pushed == ["hello"]  # noqa: SLF001
    assert asyncio.run(gw._deliver_push(None, job, "x")) is False  # noqa: SLF001
    assert (
        asyncio.run(
            gw._deliver_push(Mgr(), SimpleNamespace(id="j2", channel_id="c", subject=None), "x")
        )
        is False
    )  # noqa: SLF001
    assert "no channel/subject" in caplog.text


def test_run_cron_job_and_loop_edges(tmp_path: Path, monkeypatch, caplog) -> None:
    proc = gw.Agent3Processor(model="m", output_dir=tmp_path)
    job = CronJob(
        id="j1",
        schedule="every 1m",
        prompt="p",
        session_key="k",
        channel_id="c",
        subject={"subject_id": "u"},
    )
    monkeypatch.setattr(
        proc, "_run_turn", lambda key, text: (_ for _ in ()).throw(RuntimeError("cron boom"))
    )  # noqa: SLF001

    async def bad_deliver(*a, **k):  # noqa: ANN002, ANN003
        raise RuntimeError("deliver boom")

    monkeypatch.setattr(gw, "_deliver_push", bad_deliver)
    with caplog.at_level("ERROR"):
        asyncio.run(gw._run_cron_job(proc, None, job))  # noqa: SLF001
    assert "cron j1 failed" in caplog.text and "cron j1 delivery failed" in caplog.text

    # loop: no store returns immediately
    proc.cron_store = None
    asyncio.run(gw._cron_loop(proc, None, tick=0.01))
    proc.cron_store = None

    class Store:
        def __init__(self) -> None:
            self.runs: list = []
            self.phase = 0

        def refresh(self):  # noqa: ANN201
            self.phase += 1
            if self.phase == 2:
                raise RuntimeError("refresh boom")

        def list(self):  # noqa: ANN201
            return [job]

        def due(self):  # noqa: ANN201
            return [job] if self.phase == 1 else []

        def mark_run(self, j):  # noqa: ANN001
            self.runs.append(j.id)

    st = Store()
    proc.cron_store = st
    fired: list = []
    monkeypatch.setattr(gw, "_run_cron_job", lambda p, m, j: fired.append(j.id) or asyncio.sleep(0))  # noqa: SLF001

    async def go() -> None:
        task = asyncio.create_task(gw._cron_loop(proc, None, tick=0.01))
        await asyncio.sleep(0.08)
        task.cancel()
        try:
            await task
        except asyncio.CancelledError:
            pass

    with caplog.at_level("ERROR"):
        asyncio.run(go())
    assert st.runs == ["j1"] and "cron loop error" in caplog.text


def test_prune_old_sessions_logging(tmp_path: Path, monkeypatch, caplog) -> None:
    proc = gw.Agent3Processor(model="m", output_dir=tmp_path)
    proc.retention_days = 1.0
    monkeypatch.setattr(gw, "_prune_old_sessions", gw._prune_old_sessions)
    from agent3.infra import store as store_mod

    monkeypatch.setattr(store_mod, "prune_sessions", lambda d, days: [Path("x"), Path("y")])
    with caplog.at_level("INFO"):
        gw._prune_old_sessions(proc)  # noqa: SLF001
    assert "pruned 2 old session(s)" in caplog.text


def test_run_gateway_dict_config_and_handler_exception(tmp_path: Path, monkeypatch, caplog) -> None:
    import octop_gateway.manager as om

    class FakeManager:
        holder: dict = {}

        def __init__(self, **kw):
            self.kw = kw
            FakeManager.holder["manager"] = self

        async def start(self):
            return None

        async def add_channel(self, **kw):
            return kw.get("channel_id", "x")

    monkeypatch.setattr(om, "ChannelManager", FakeManager)
    proc = gw.Agent3Processor(model="m", output_dir=tmp_path)

    async def boom(channel, message):  # noqa: ANN001, ANN202
        raise RuntimeError("inbound boom")

    monkeypatch.setattr(proc, "handle_approval_inbound", boom)

    async def go() -> None:
        task = asyncio.create_task(
            gw.run_gateway({"channels": [{"type": "qq", "id": "qq-main"}]}, proc)
        )
        await asyncio.sleep(0.2)
        task.cancel()
        try:
            await task
        except asyncio.CancelledError:
            pass

    with caplog.at_level("ERROR"):
        asyncio.run(go())
    handler = FakeManager.holder["manager"].kw["inbound_handler"]
    with caplog.at_level("ERROR"):
        assert asyncio.run(handler(None, None, None)) is False
    assert "inbound approval handler failed" in caplog.text
