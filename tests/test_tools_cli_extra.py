"""CLI mcp + memory/tts/egress/guard edge branches."""

from __future__ import annotations

import json
import sys
import types
from pathlib import Path
from types import SimpleNamespace

import pytest

from agent3.core import egress, guard
from agent3.tools import mcp, memory, tts

# ---- cli mcp ------------------------------------------------------------------


def _srv(name="s1", enabled=True, url="http://x", command=""):  # noqa: ANN001, ANN202
    return mcp.McpServer(name=name, url=url, command=command, enabled=enabled)


def test_cli_mcp_list_and_errors(capsys, monkeypatch) -> None:
    from agent3.cli import mcp as cli_mcp

    monkeypatch.setattr(
        mcp, "load_mcp_servers", lambda *a, **k: (_ for _ in ()).throw(mcp.McpError("bad config"))
    )
    assert cli_mcp.cmd_mcp(["list"]) == 1 and "error: bad config" in capsys.readouterr().out

    monkeypatch.setattr(mcp, "load_mcp_servers", lambda *a, **k: [])
    assert cli_mcp.cmd_mcp(["list"]) == 0 and "no MCP servers configured" in capsys.readouterr().out

    class OkCli:
        def list_tools(self):  # noqa: ANN201
            return [SimpleNamespace(name="t1"), SimpleNamespace(name="t2")]

        def call_tool(self, tool, args):  # noqa: ANN001, ANN202
            return f"{tool}:{args}"

    class FailCli:
        def list_tools(self):  # noqa: ANN201
            raise RuntimeError("boom")

        def call_tool(self, tool, args):  # noqa: ANN001, ANN003, ANN002
            raise RuntimeError("call boom")

    servers = [_srv("ok"), _srv("bad"), _srv("off", enabled=False)]
    monkeypatch.setattr(mcp, "load_mcp_servers", lambda *a, **k: servers)
    monkeypatch.setattr(cli_mcp, "_client_for", lambda s: OkCli() if s.name == "ok" else FailCli())

    assert cli_mcp.cmd_mcp(["list"]) == 0
    out = capsys.readouterr().out
    assert "2 tool(s)" in out and "error: boom" in out and "[off]" in out and "· t1" in out

    assert cli_mcp.cmd_mcp(["list", "--json"]) == 0
    doc = json.loads(capsys.readouterr().out)
    assert doc["servers"][1]["error"] == "boom" and doc["servers"][2]["enabled"] is False

    # test: unknown server, disabled skip, ok + failure → rc 1
    assert (
        cli_mcp.cmd_mcp(["test", "nope"]) == 1 and "no such server: nope" in capsys.readouterr().out
    )
    assert cli_mcp.cmd_mcp(["test"]) == 1
    out = capsys.readouterr().out
    assert (
        "ok: OK — 2 tool(s): t1, t2" in out and "bad: FAIL — boom" in out and "off: disabled" in out
    )

    # call: unknown server / invalid JSON / non-object / call failure / success
    assert (
        cli_mcp.cmd_mcp(["call", "nope", "t"]) == 1
        and "no such server: nope" in capsys.readouterr().out
    )
    assert (
        cli_mcp.cmd_mcp(["call", "ok", "t", "{not json"]) == 1
        and "invalid arguments JSON" in capsys.readouterr().out
    )
    assert (
        cli_mcp.cmd_mcp(["call", "ok", "t", "[1]"]) == 1
        and "arguments must be a JSON object" in capsys.readouterr().out
    )
    assert (
        cli_mcp.cmd_mcp(["call", "bad", "t"]) == 1 and "error: call boom" in capsys.readouterr().out
    )
    assert cli_mcp.cmd_mcp(["call", "ok", "t1", '{"query":"hi"}']) == 0
    assert "t1:{'query': 'hi'}" in capsys.readouterr().out


# ---- memory -------------------------------------------------------------------


class NotFoundException(Exception):
    pass


class FakeMemClient:
    def __init__(self) -> None:
        self.calls: list = []
        self.closed = False
        self.close_raises = False

    def create_bank(self, bank_id=None, name=None):  # noqa: ANN001, ANN202
        self.calls.append(("create_bank", bank_id))

    def recall(self, **kw):  # noqa: ANN003, ANN202
        self.calls.append(("recall", kw))
        return SimpleNamespace(results=[SimpleNamespace(text="a"), "b", SimpleNamespace(text=" ")])

    def retain(self, **kw):  # noqa: ANN003, ANN202
        self.calls.append(("retain", kw))
        return SimpleNamespace(success=True, items_count=1, usage=SimpleNamespace(total_tokens=9))

    def reflect(self, **kw):  # noqa: ANN003, ANN202
        self.calls.append(("reflect", kw))
        return SimpleNamespace(answer="synthesised")

    def close(self):  # noqa: ANN201
        self.closed = True
        if self.close_raises:
            raise RuntimeError("close failed")


def test_memory_edge_paths(monkeypatch) -> None:
    fake = FakeMemClient()
    monkeypatch.setattr(memory, "_client", lambda url=None: fake)
    out = memory.recall_text("q", bank_id="b", max_tokens=10)
    assert out == "- a\n- b" and fake.calls[-1][0] == "recall" and fake.closed

    def recall_nf(**kw):  # noqa: ANN003, ANN202
        raise NotFoundException("not found")

    monkeypatch.setattr(fake, "recall", recall_nf)
    assert "(no memories yet" in memory.recall_text("q")

    def recall_bad(**kw):  # noqa: ANN003, ANN202
        raise RuntimeError("500")

    monkeypatch.setattr(fake, "recall", recall_bad)
    with pytest.raises(RuntimeError, match="500"):
        memory.recall_text("q")

    monkeypatch.setattr(fake, "recall", lambda **kw: SimpleNamespace(results=[]))
    assert memory.recall_text("q") == "(no memories found)"

    # retain scrubs content/context; missing bank → create then retry; close failure swallowed
    fake2 = FakeMemClient()
    attempts = {"n": 0}

    def retain_first_404(**kw):  # noqa: ANN003, ANN202
        fake2.calls.append(("retain", kw))
        attempts["n"] += 1
        if attempts["n"] == 1:
            raise RuntimeError("(404) missing")
        return SimpleNamespace(success=True, items_count=2, usage=SimpleNamespace(total_tokens=7))

    fake2.retain = retain_first_404  # type: ignore[method-assign]
    fake2.close_raises = True
    monkeypatch.setattr(memory, "_client", lambda url=None: fake2)
    secret = "sk-" + "z" * 24
    res = memory.retain_text(f"key={secret}", bank_id="bank", context="mail me a@b.com")
    assert "ok=True items=2 tokens=7" in res
    assert any(c[0] == "create_bank" for c in fake2.calls)
    sent = [c for c in fake2.calls if c[0] == "retain"][-1][1]
    assert secret not in sent["content"] and "a@b.com" not in (sent["context"] or "")

    monkeypatch.setattr(fake2, "retain", lambda **kw: (_ for _ in ()).throw(RuntimeError("nope")))
    with pytest.raises(RuntimeError, match="nope"):
        memory.retain_text("x")
    monkeypatch.setattr(fake2, "retain", lambda **kw: (_ for _ in ()).throw(NotFoundException("x")))
    monkeypatch.setattr(
        fake2, "create_bank", lambda **kw: (_ for _ in ()).throw(RuntimeError("create fail"))
    )
    with pytest.raises(RuntimeError, match="create fail"):
        memory.retain_text("x")

    # reflect branches
    fake3 = FakeMemClient()
    monkeypatch.setattr(memory, "_client", lambda url=None: fake3)
    assert memory.reflect_text("q") == "synthesised"
    monkeypatch.setattr(
        fake3, "reflect", lambda **kw: SimpleNamespace(answer=None, text="from-text")
    )
    assert memory.reflect_text("q") == "from-text"
    monkeypatch.setattr(fake3, "reflect", lambda **kw: "plain-str")
    assert memory.reflect_text("q") == "plain-str"
    monkeypatch.setattr(
        fake3, "reflect", lambda **kw: (_ for _ in ()).throw(NotFoundException("gone"))
    )
    assert "(no memories yet" in memory.reflect_text("q")
    monkeypatch.setattr(fake3, "reflect", lambda **kw: (_ for _ in ()).throw(RuntimeError("500")))
    with pytest.raises(RuntimeError, match="500"):
        memory.reflect_text("q")


# ---- tts ----------------------------------------------------------------------


def test_tts_edges(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.delenv("AGENT3_TTS_VOICE", raising=False)
    assert tts.pick_voice("你好", None) == tts.DEFAULT_VOICE_ZH
    assert tts.pick_voice("hello", None) == tts.DEFAULT_VOICE_EN
    assert tts.pick_voice("hello", "custom") == "custom"
    monkeypatch.setenv("AGENT3_TTS_VOICE", "env-voice")
    assert tts.pick_voice("你", None) == "env-voice"
    monkeypatch.delenv("AGENT3_TTS_VOICE", raising=False)

    seen: dict = {}

    class FakeCommunicate:
        def __init__(self, text, voice, rate="", volume="") -> None:  # noqa: ANN001
            seen.update(text=text, voice=voice, rate=rate, volume=volume)

        async def save(self, path: str) -> None:
            Path(path).write_bytes(b"ID3" + b"0" * 200)

    mod = types.ModuleType("edge_tts")
    mod.Communicate = FakeCommunicate  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "edge_tts", mod)

    out = tts.synthesize("你好世界", out_dir=tmp_path)
    assert out.is_file() and out.suffix == ".mp3" and seen["voice"] == tts.DEFAULT_VOICE_ZH
    long_text = "a" * 6000
    tts.synthesize(long_text, out_dir=tmp_path)
    assert len(seen["text"]) == 5000
    with pytest.raises(ValueError, match="text is empty"):
        tts.synthesize("   ")

    class TinyCommunicate(FakeCommunicate):
        async def save(self, path: str) -> None:
            Path(path).write_bytes(b"x")

    mod.Communicate = TinyCommunicate  # type: ignore[attr-defined]
    with pytest.raises(RuntimeError, match="tts produced no audio"):
        tts.synthesize("hi", out_dir=tmp_path / "tiny")


# ---- egress / guard -----------------------------------------------------------


def test_egress_edges(monkeypatch) -> None:
    assert egress.host_of("http://[::1") == ""
    assert egress.check("") is None
    assert egress.is_allowed("http://169.254.169.254/latest/meta-data/") is False
    assert egress.is_allowed("http://127.0.0.1:8080/x") is True
    assert egress._matches("a.example.com", "*.example.com") is True  # noqa: SLF001


def test_guard_edges() -> None:
    assert guard.luhn_ok("123") is False
    assert guard.mask_pii("") == ""
    assert guard.redact_secrets("") == ""
    assert guard.findings("") == []
    text = (
        "Bearer " + "a" * 24 + "\n"
        "https://user:" + "pw12345" + "@example.com/path\n"
        "api_key=" + "abcdef\n"
        "card 4111 1111 1111 1111\n"
    )
    kinds = guard.findings(text)
    assert {"bearer", "url_password", "assign_secret", "bank_card"} <= set(kinds)
    masked = guard.scrub(text)
    assert "pw12345" not in masked and "4111" not in masked and "abcdef" not in masked
