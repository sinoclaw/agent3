"""ACP session/list: per-session cwd metadata, listing, cwd filter, capability."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path

from agent3.channels.acp import AcpAgent, make_acp_processor


class FakeConn:
    def __init__(self) -> None:
        self.updates: list = []

    async def session_update(self, session_id: str, update):  # noqa: ANN001, ANN201
        self.updates.append((session_id, update))


class BareEngine:
    def __init__(self) -> None:
        self.calls: list = []

    def workspace_for(self, key: str):  # noqa: ANN201, ARG002
        return None

    def load_history(self, key: str) -> list:  # noqa: ARG002
        return []

    def run_turn(self, key: str, text: str) -> str:
        self.calls.append((key, text))
        return "ok"


class BareProc:
    def __init__(self) -> None:
        self.engine = BareEngine()
        self.cwds: dict = {}

    def register_cwd(self, key: str, cwd: str) -> None:
        self.cwds[key] = cwd

    def session_dir(self, key: str) -> Path:  # noqa: ARG002
        raise RuntimeError("no session dir")


def test_capability_and_bare_processor(tmp_path: Path) -> None:
    agent = AcpAgent(BareProc())

    async def go() -> None:
        init = await agent.initialize(1, client_info=None)
        assert init.agent_capabilities.session_capabilities.list is not None
        resp = await agent.list_sessions()
        assert resp.sessions == []

    asyncio.run(go())


def test_list_sessions_empty_when_no_output_dir() -> None:
    class NoDirProc:
        engine = BareEngine()

    asyncio.run(AcpAgent(NoDirProc()).list_sessions())


def test_new_session_writes_metadata_and_list_filters(tmp_path: Path) -> None:
    runs = tmp_path / "runs"
    proj_a = tmp_path / "projA"
    proj_b = tmp_path / "projB"
    proj_a.mkdir()
    proj_b.mkdir()
    proc = make_acp_processor(output_dir=runs, security="off", model="m")
    agent = AcpAgent(proc)
    agent.on_connect(FakeConn())

    async def go() -> None:
        ns1 = await agent.new_session(cwd=str(proj_a))
        ns2 = await agent.new_session(cwd=str(proj_b))
        ns3 = await agent.new_session(cwd="")

        # acp.json is persisted next to the turn store files
        meta = json.loads(
            (proc.session_dir(f"acp:{ns1.session_id}") / "acp.json").read_text(encoding="utf-8")
        )
        assert meta["session_id"] == ns1.session_id and meta["cwd"] == str(proj_a.resolve())
        assert meta["updated_at"] > 0

        listed = await agent.list_sessions()
        ids = {s.session_id for s in listed.sessions}
        assert ids == {ns1.session_id, ns2.session_id, ns3.session_id}
        by = {s.session_id: s for s in listed.sessions}
        assert (
            by[ns1.session_id].cwd == str(proj_a.resolve()) and by[ns1.session_id].archived is False
        )
        assert by[ns3.session_id].cwd == ""
        assert by[ns1.session_id].updated_at

        # cwd filter (path is resolved before comparing)
        only_a = await agent.list_sessions(cwd=str(proj_a))
        assert [s.session_id for s in only_a.sessions] == [ns1.session_id]
        assert (await agent.list_sessions(cwd=str(tmp_path / "nope"))).sessions == []

        # archived="only" → empty (no archive concept), decoys ignored
        root = runs / "sessions"
        (root / "decoy-meta").mkdir(parents=True)
        (root / "decoy-meta" / "acp.json").write_text("{}", encoding="utf-8")
        (root / "decoy-bad").mkdir()
        (root / "decoy-bad" / "acp.json").write_text("{bad", encoding="utf-8")
        (root / "stray.txt").write_text("x", encoding="utf-8")
        assert (await agent.list_sessions(archived="only")).sessions == []
        assert len((await agent.list_sessions()).sessions) == 3

        # load_session refreshes cwd metadata
        await agent.load_session(cwd=str(proj_b), session_id=ns1.session_id)
        only_b = await agent.list_sessions(cwd=str(proj_b))
        assert ns1.session_id in {s.session_id for s in only_b.sessions}

    asyncio.run(go())


def test_list_sessions_newest_first(tmp_path: Path) -> None:
    runs = tmp_path / "runs"
    root = runs / "sessions"
    for sid, ts in (("acp-old", 100.0), ("acp-new", 300.0), ("acp-mid", 200.0)):
        d = root / f"dir-{sid}"
        d.mkdir(parents=True)
        (d / "acp.json").write_text(
            json.dumps({"session_id": sid, "cwd": "/tmp", "updated_at": ts}), encoding="utf-8"
        )
    proc = make_acp_processor(output_dir=runs, security="off", model="m")
    resp = asyncio.run(AcpAgent(proc).list_sessions())
    assert [s.session_id for s in resp.sessions] == ["acp-new", "acp-mid", "acp-old"]


def test_new_session_metadata_failure_is_logged(tmp_path: Path, caplog) -> None:
    proc = BareProc()
    proc.register_mcp_servers = lambda key, servers: None  # type: ignore[attr-defined]
    agent = AcpAgent(proc)
    agent.on_connect(FakeConn())

    async def go() -> None:
        ns = await agent.new_session(cwd=str(tmp_path))
        assert ns.session_id == "acp-1"

    with caplog.at_level("ERROR"):
        asyncio.run(go())
    assert "metadata write failed" in caplog.text or "new_session setup failed" in caplog.text
