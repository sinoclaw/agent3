"""ACP session/resume: re-attach an existing session without replaying history."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path

import pytest
from acp import RequestError

from agent3.channels.acp import AcpAgent, make_acp_processor
from agent3.infra import store


class FakeConn:
    def __init__(self) -> None:
        self.updates: list = []

    async def session_update(self, session_id: str, update):  # noqa: ANN001, ANN201
        self.updates.append((session_id, update))


def _seed(proc, sid: str) -> None:
    from langchain_core.messages import AIMessage, HumanMessage

    d = proc.session_dir(f"acp:{sid}")
    d.mkdir(parents=True, exist_ok=True)
    store.append_transcript(d, 1, "remember 42", "OK")
    store.append_messages(d, [HumanMessage(content="remember 42"), AIMessage(content="OK")])
    store.save_session_meta(d, {"session": f"acp:{sid}", "turns": 1, "updated_at": 1.0})


def test_resume_reattaches_without_replay(tmp_path: Path) -> None:
    runs = tmp_path / "runs"
    proj = tmp_path / "proj"
    proj.mkdir()
    proc = make_acp_processor(output_dir=runs, security="off", model="m")
    agent = AcpAgent(proc)
    conn = FakeConn()
    agent.on_connect(conn)

    async def go() -> None:
        init = await agent.initialize(1, client_info=None)
        assert init.agent_capabilities.session_capabilities.resume is not None
        ns = await agent.new_session(cwd=str(proj))
        _seed(proc, ns.session_id)
        resp = await agent.resume_session(
            session_id=ns.session_id,
            cwd=str(proj),
            mcp_servers=[
                {"name": "mini", "command": "/bin/true", "args": []},
                {"type": "sse", "url": "http://x/sse"},
            ],
        )
        assert resp is not None
        assert conn.updates == []  # unlike session/load: no history chunks pushed
        assert agent._sessions[ns.session_id]["key"] == f"acp:{ns.session_id}"
        assert str(proj.resolve()) in str(proc._cwds[f"acp:{ns.session_id}"])
        assert len(proc._mcp_specs[f"acp:{ns.session_id}"]) == 1
        meta = json.loads(
            (proc.session_dir(f"acp:{ns.session_id}") / "acp.json").read_text(encoding="utf-8")
        )
        assert meta["session_id"] == ns.session_id and meta["cwd"] == str(proj.resolve())
        # counter continues after the resumed id
        ns2 = await agent.new_session(cwd=str(proj))
        assert ns2.session_id == "acp-2"

    asyncio.run(go())


def test_resume_missing_session_not_found(tmp_path: Path) -> None:
    proc = make_acp_processor(output_dir=tmp_path / "runs", security="off", model="m")
    agent = AcpAgent(proc)
    agent.on_connect(FakeConn())

    async def go() -> None:
        with pytest.raises(RequestError) as ei:
            await agent.resume_session(session_id="acp-404", cwd=str(tmp_path))
        assert ei.value.code == RequestError.session_not_found("x").code

    asyncio.run(go())


def test_resume_survives_setup_and_meta_failures(tmp_path: Path, caplog) -> None:
    proc = make_acp_processor(output_dir=tmp_path / "runs", security="off", model="m")
    agent = AcpAgent(proc)
    agent.on_connect(FakeConn())

    async def go() -> None:
        ns = await agent.new_session(cwd=str(tmp_path))
        _seed(proc, ns.session_id)

        def bad_ws(key):  # noqa: ARG001
            raise OSError("no workspace")

        proc.engine.workspace_for = bad_ws  # type: ignore[assignment]
        with caplog.at_level("ERROR"):
            resp = await agent.resume_session(session_id=ns.session_id, cwd=str(tmp_path))
        assert resp is not None
        assert "resume_session setup failed" in caplog.text

    asyncio.run(go())
