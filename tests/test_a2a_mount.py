"""A2A mounted inside the gateway process: shared processor, approval policy, CLI flags."""

from __future__ import annotations

import asyncio
from pathlib import Path

import httpx

from agent3.channels import a2a as a2a_mod
from agent3.channels import gateway as gw


class FakeProcessor:
    def __init__(self) -> None:
        self.calls: list[tuple[str, str]] = []

    def _run_turn(self, key: str, text: str) -> str:
        self.calls.append((key, text))
        return f"mounted:{text}"


def test_a2a_sessions_auto_approve_policy(tmp_path: Path) -> None:
    p = gw.Agent3Processor(model="m", output_dir=tmp_path, security="standard")
    assert p.a2a_auto_approve is False
    a2a_ask = p._make_approver("a2a:ctx1")  # noqa: SLF001
    qq_ask = p._make_approver("qq-main:u1")  # noqa: SLF001
    assert a2a_ask("execute", {}, "why") is False  # fail-closed: no chat channel
    assert qq_ask("execute", {}, "why") is False

    p.a2a_auto_approve = True
    assert p._make_approver("a2a:ctx1")("execute", {}, "why") is True  # noqa: SLF001
    assert p._make_approver("qq-main:u1")("execute", {}, "why") is False  # noqa: SLF001  (QQ still interactive)

    auto = gw.Agent3Processor(model="m", output_dir=tmp_path, security="off", auto_approve=True)
    assert auto._make_approver("qq-main:u1")("execute", {}, "why") is True  # noqa: SLF001


def test_start_background_serves_a2a(tmp_path: Path) -> None:
    proc = FakeProcessor()
    srv = a2a_mod.start_background(proc, host="127.0.0.1", port=0, token="tok")
    try:
        host, port = srv.server_address[:2]
        base = f"http://{host}:{port}"
        assert httpx.get(base + "/health", timeout=10).json() == {"ok": True, "name": "agent3"}
        payload = {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "SendMessage",
            "params": {"message": {"contextId": "c1", "parts": [{"text": "hi"}]}},
        }
        r = httpx.post(
            base + "/a2a", json=payload, headers={"Authorization": "Bearer tok"}, timeout=15
        )
        task = r.json()["result"]["task"]
        assert task["status"]["state"] == "TASK_STATE_COMPLETED"
        assert task["artifacts"][0]["parts"][0]["text"] == "mounted:hi"
        assert proc.calls == [("a2a:c1", "hi")]
    finally:
        srv.shutdown()
        srv.server_close()


def test_run_gateway_mounts_and_shuts_down_a2a(monkeypatch, tmp_path: Path) -> None:
    import octop_gateway.manager as om

    from agent3.infra.config import GatewayConfig

    calls: dict = {}

    class FakeManager:
        def __init__(self, **kw):
            calls["manager_kw"] = kw

        async def start(self):
            return None

        async def add_channel(self, **kw):
            return kw.get("channel_id", "x")

    class FakeServer:
        def __init__(self) -> None:
            self.shutdown_called = False
            self.closed = False

        def shutdown(self) -> None:
            self.shutdown_called = True

        def server_close(self) -> None:
            self.closed = True

    fake_server = FakeServer()

    def fake_start_background(processor, **kw):  # noqa: ANN001, ANN003, ANN202
        calls["a2a_proc"] = processor
        calls["a2a_kw"] = kw
        return fake_server

    monkeypatch.setattr(om, "ChannelManager", FakeManager)
    monkeypatch.setattr(a2a_mod, "start_background", fake_start_background)
    proc = gw.Agent3Processor(model="m", output_dir=tmp_path / "gw", security="standard")
    cfg = GatewayConfig.from_mapping({"channels": [{"type": "qq", "id": "qq-main"}]})
    a2a_cfg = {
        "host": "127.0.0.1",
        "port": 9910,
        "public_url": None,
        "token": None,
        "token_file": None,
    }

    async def go() -> None:
        task = asyncio.create_task(gw.run_gateway(cfg, proc, a2a=a2a_cfg))
        await asyncio.sleep(0.2)
        task.cancel()
        try:
            await task
        except asyncio.CancelledError:
            pass

    asyncio.run(go())
    assert calls["a2a_proc"] is proc and calls["a2a_kw"] == a2a_cfg
    assert fake_server.shutdown_called and fake_server.closed

    # without a2a: no server is started
    calls.clear()
    monkeypatch.setattr(
        a2a_mod,
        "start_background",
        lambda *a, **k: (_ for _ in ()).throw(AssertionError("must not start")),
    )

    async def go2() -> None:
        task = asyncio.create_task(gw.run_gateway(cfg, proc))
        await asyncio.sleep(0.2)
        task.cancel()
        try:
            await task
        except asyncio.CancelledError:
            pass

    asyncio.run(go2())


def test_gateway_cli_mounts_a2a_flags(tmp_path: Path, monkeypatch) -> None:
    from agent3 import cli

    seen: dict = {}

    async def fake_run_gateway(cfg, processor, *, a2a=None):  # noqa: ANN001, ANN202
        seen.update(cfg=cfg, processor=processor, a2a=a2a)

    monkeypatch.setattr(gw, "run_gateway", fake_run_gateway)
    cfg_file = tmp_path / "gw.yaml"
    cfg_file.write_text("channels:\n  - type: qq\n    id: qq-main\n", encoding="utf-8")
    argv = [
        "gateway",
        "--config",
        str(cfg_file),
        "--output",
        str(tmp_path / "out"),
        "--a2a-port",
        "9910",
        "--a2a-yes",
        "--a2a-host",
        "0.0.0.0",
        "--a2a-public-url",
        "http://pub:1",
        "--a2a-token",
        "tok2",
        "--a2a-token-file",
        "/tmp/tokfile",
        "--security",
        "system",
        "--model",
        "m",
    ]
    assert cli.main(argv) == 0
    assert seen["a2a"] == {
        "host": "0.0.0.0",
        "port": 9910,
        "public_url": "http://pub:1",
        "token": "tok2",
        "token_file": "/tmp/tokfile",
    }
    assert seen["processor"].a2a_auto_approve is True

    seen.clear()
    assert (
        cli.main(
            [
                "gateway",
                "--config",
                str(cfg_file),
                "--output",
                str(tmp_path / "out2"),
                "--model",
                "m",
            ]
        )
        == 0
    )
    assert seen["a2a"] is None and seen["processor"].a2a_auto_approve is False

    # dry-run never mounts A2A
    seen.clear()
    monkeypatch.setattr(gw, "make_dry_run_message", lambda text: text)
    assert (
        cli.main(
            [
                "gateway",
                "--dry-run",
                "hi",
                "--a2a-port",
                "9910",
                "--model",
                "m",
                "--output",
                str(tmp_path / "out3"),
            ]
        )
        == 0
    )
    assert not seen
