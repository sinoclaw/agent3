"""Crash recovery (write-ahead turn markers) + turn watchdog + fallback credentials.

v0.25.0 stability round:
* a turn that dies mid-flight (kill -9 / OOM / hard restart) leaves an ``inflight.json``
  marker; the next boot turns it into a transcript row and a chat notice;
* a turn that runs past ``AGENT3_TURN_TIMEOUT_SECONDS`` is stopped cooperatively at the
  next model/tool boundary instead of running forever;
* the fallback model may live on another provider (env or the shared Hermes config's
  ``fallback_model`` block), so it actually works on the live gateway.
"""

from __future__ import annotations

import time
from pathlib import Path
from typing import Any

from langchain_core.messages import AIMessage

from agent3.channels.gateway import Agent3Processor
from agent3.core import progress as P
from agent3.core.turn_engine import INTERRUPTED_TURN_NOTICE
from agent3.infra import config as C
from agent3.infra import ledger, store


# -- helpers ------------------------------------------------------------------
class _OkAgent:
    def invoke(self, payload, cfg=None):
        return {"messages": [*list(payload["messages"]), AIMessage(content="done")]}


class _Sub:
    def __init__(self, agent: Any) -> None:
        self.agent, self.last_budget = agent, None

    def build(self, ws, memory_context=None, extra_tools=None):
        return self.agent


def _no_fallback(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.delenv("AGENT3_FALLBACK_MODEL", raising=False)
    monkeypatch.setenv("AGENT3_HERMES_CONFIG", str(tmp_path / "no-such-config.yaml"))


# -- write-ahead marker -------------------------------------------------------
def test_inflight_marker_roundtrip(tmp_path: Path) -> None:
    assert store.read_inflight(tmp_path) is None
    store.write_inflight(tmp_path, {"session": "s:1", "turn": 3, "user": "hello"})
    rec = store.read_inflight(tmp_path)
    assert rec and rec["session"] == "s:1" and rec["turn"] == 3 and rec["user"] == "hello"
    assert rec["pid"] and rec["ts"]
    store.clear_inflight(tmp_path)
    assert store.read_inflight(tmp_path) is None
    store.clear_inflight(tmp_path)  # idempotent


def test_inflight_marker_redacts_secrets(tmp_path: Path) -> None:
    store.write_inflight(
        tmp_path, {"session": "s:1", "turn": 1, "user": "api_key=sk-abcdef0123456789abcdef"}
    )
    rec = store.read_inflight(tmp_path) or {}
    assert "sk-abcdef0123456789abcdef" not in str(rec.get("user"))


def test_inflight_marker_uses_the_persisted_turn_counter(tmp_path: Path, monkeypatch) -> None:
    """Right after a restart the in-memory counter is empty — session.json knows better."""
    _no_fallback(monkeypatch, tmp_path)
    seen: dict[str, Any] = {}
    holder: dict[str, Any] = {}

    class _Peek:
        def invoke(self, payload, cfg=None):
            seen.update(store.read_inflight(holder["dir"]) or {})
            return {"messages": [*list(payload["messages"]), AIMessage(content="done")]}

    p = Agent3Processor(model="any-model", output_dir=tmp_path)
    sdir = p.session_dir("s:turnno")
    sdir.mkdir(parents=True, exist_ok=True)
    holder["dir"] = sdir
    store.save_session_meta(sdir, {"session": "s:turnno", "turns": 7})
    p._substrate_for = lambda key: _Sub(_Peek())  # type: ignore[method-assign]

    assert p._run_turn("s:turnno", "hello") == "done"
    assert seen["turn"] == 8 and seen["session"] == "s:turnno" and seen["user"] == "hello"


def test_inflight_marker_is_cleared_after_a_successful_turn(tmp_path: Path, monkeypatch) -> None:
    _no_fallback(monkeypatch, tmp_path)
    p = Agent3Processor(model="any-model", output_dir=tmp_path)
    p._substrate_for = lambda key: _Sub(_OkAgent())  # type: ignore[method-assign]
    assert p._run_turn("s:ok", "hello") == "done"
    assert store.read_inflight(p.session_dir("s:ok")) is None


def test_inflight_marker_is_cleared_after_a_failed_turn(tmp_path: Path, monkeypatch) -> None:
    _no_fallback(monkeypatch, tmp_path)

    class _Boom:
        def invoke(self, payload, cfg=None):
            raise RuntimeError("boom")

    p = Agent3Processor(model="any-model", output_dir=tmp_path)
    p._substrate_for = lambda key: _Sub(_Boom())  # type: ignore[method-assign]
    assert p._run_turn("s:bad", "hello").startswith("⚠️ 本回合失败：")
    assert store.read_inflight(p.session_dir("s:bad")) is None


# -- boot recovery ------------------------------------------------------------
def test_recover_interrupted_turn_appends_a_transcript_row(tmp_path: Path) -> None:
    _no_fallback  # noqa: B018  (documented: recovery does not need credentials)
    p = Agent3Processor(model="any-model", output_dir=tmp_path)
    sdir = p.session_dir("s:crash")
    sdir.mkdir(parents=True, exist_ok=True)
    store.write_inflight(sdir, {"session": "s:crash", "turn": 4, "user": "帮我看下日志"})

    recovered = p.engine.recover_interrupted()
    assert [r["session"] for r in recovered] == ["s:crash"]
    assert recovered[0]["turn"] == 4 and recovered[0]["user"] == "帮我看下日志"

    rows = store.read_jsonl(sdir / store.TRANSCRIPT_FILE)
    assert rows[-1]["turn"] == 4 and rows[-1]["user"] == "帮我看下日志"
    assert rows[-1]["assistant"] == INTERRUPTED_TURN_NOTICE
    # the marker is gone → a second boot does not report it twice
    assert p.engine.recover_interrupted() == []
    assert store.read_inflight(sdir) is None


def test_recover_interrupted_without_markers_is_a_noop(tmp_path: Path) -> None:
    p = Agent3Processor(model="any-model", output_dir=tmp_path)
    assert p.engine.recover_interrupted() == []
    (p.output_dir / "sessions" / "deadbeef").mkdir(parents=True, exist_ok=True)
    assert p.engine.recover_interrupted() == []


def test_recover_interrupted_falls_back_to_session_meta_for_the_key(tmp_path: Path) -> None:
    p = Agent3Processor(model="any-model", output_dir=tmp_path)
    sdir = p.session_dir("s:meta")
    sdir.mkdir(parents=True, exist_ok=True)
    store.save_session_meta(sdir, {"session": "s:meta", "turns": 2})
    store.write_inflight(sdir, {"turn": 3, "user": "x"})  # no session field

    recovered = p.engine.recover_interrupted()
    assert recovered[0]["session"] == "s:meta" and recovered[0]["turn"] == 3


# -- watchdog -----------------------------------------------------------------
def test_turn_timeout_env(monkeypatch) -> None:
    monkeypatch.delenv("AGENT3_TURN_TIMEOUT_SECONDS", raising=False)
    assert P.turn_timeout_seconds() == 1800.0 == P.DEFAULT_TURN_TIMEOUT_SECONDS
    monkeypatch.setenv("AGENT3_TURN_TIMEOUT_SECONDS", "600")
    assert P.turn_timeout_seconds() == 600.0
    monkeypatch.setenv("AGENT3_TURN_TIMEOUT_SECONDS", "0")
    assert P.turn_timeout_seconds() == 0.0
    monkeypatch.setenv("AGENT3_TURN_TIMEOUT_SECONDS", "nonsense")
    assert P.turn_timeout_seconds() == 1800.0


def test_progress_deadline_check() -> None:
    tp = P.TurnProgress()
    tp.reset(90, 60)
    assert tp.over_deadline() is False
    tp.check_deadline()  # no raise yet
    tp._started = tp._last_activity = time.time() - 120
    assert tp.over_deadline() is True
    try:
        tp.check_deadline()
    except P.TurnTimeout as exc:
        assert "AGENT3_TURN_TIMEOUT_SECONDS" in str(exc)
    else:  # pragma: no cover
        raise AssertionError("check_deadline must raise once the deadline passed")
    tp.reset(90, 0)  # 0 disables the watchdog
    tp._started = tp._last_activity = time.time() - 999
    assert tp.over_deadline() is False


def test_watchdog_clock_is_inactivity_not_wall_clock() -> None:
    """Hermes parity: a long turn that keeps working is never killed."""
    tp = P.TurnProgress()
    tp.reset(90, 60)
    tp._started = time.time() - 3600  # an hour of wall clock ...
    tp._last_activity = time.time() - 5  # ... but activity 5s ago
    assert tp.over_deadline() is False
    tp.on_tool_start("execute")  # a tool boundary restarts the clock
    tp._last_activity = time.time() - 30
    tp.on_tool_end("execute")
    assert tp.idle_seconds() < 2
    assert tp.over_deadline() is False
    # a stalled turn (no boundary for > timeout) trips it
    tp._last_activity = time.time() - 120
    assert tp.over_deadline() is True
    assert tp.snapshot()["idle"] >= 119


def test_idle_warning_is_once_per_turn(monkeypatch) -> None:
    monkeypatch.delenv("AGENT3_TURN_TIMEOUT_WARNING_SECONDS", raising=False)
    assert P.turn_timeout_warning_seconds() == 900.0 == P.DEFAULT_TURN_TIMEOUT_WARNING_SECONDS
    monkeypatch.setenv("AGENT3_TURN_TIMEOUT_WARNING_SECONDS", "0")
    assert P.turn_timeout_warning_seconds() == 0.0
    monkeypatch.setenv("AGENT3_TURN_TIMEOUT_WARNING_SECONDS", "nope")
    assert P.turn_timeout_warning_seconds() == 900.0

    tp = P.TurnProgress()
    tp.reset(90, 1800, 900)
    assert tp.warning_due() is False
    tp._last_activity = time.time() - 1000
    assert tp.warning_due() is True
    assert tp.over_deadline() is False  # notify-only: the turn keeps running
    assert tp.warning_due() is False  # once per turn
    tp.on_api_call(3, 90)  # activity resets the clock, not the warning latch
    tp._last_activity = time.time() - 1000
    assert tp.warning_due() is False
    tp.reset(90, 1800, 0)  # 0 disables the warning
    tp._last_activity = time.time() - 5000
    assert tp.warning_due() is False
    text = P.format_idle_warning(
        {"idle": 960, "activity": "running: execute", "iteration": 4, "max_turns": 90}
    )
    assert text.startswith(
        "⏳ 本回合已经 16 分钟没有进展（第 4/90 次模型调用，最后一步：running: execute）"
    )
    assert "/stop" in text


def test_progress_middleware_raises_when_the_deadline_passed() -> None:
    from agent3.core import budget as B

    tp = P.TurnProgress()
    tp.reset(10, 60)
    tp._started = tp._last_activity = time.time() - 120
    mw = P.make_progress_middleware(tp, B.TurnBudget(10))

    class _Req:
        tool_call = {"name": "execute"}

    for call in (mw.wrap_model_call, mw.wrap_tool_call):
        try:
            call(_Req(), lambda request: None)
        except P.TurnTimeout:
            pass
        else:  # pragma: no cover
            raise AssertionError(f"{call.__name__} must raise TurnTimeout past the deadline")


def test_turn_engine_stops_a_timed_out_turn_with_a_notice(tmp_path: Path, monkeypatch) -> None:
    _no_fallback(monkeypatch, tmp_path)
    monkeypatch.setenv("AGENT3_TURN_TIMEOUT_SECONDS", "60")
    p = Agent3Processor(model="any-model", output_dir=tmp_path)

    class _Slow:
        def invoke(self, payload, cfg=None):
            raise P.TurnTimeout("turn stalled for 1 minute(s) (AGENT3_TURN_TIMEOUT_SECONDS)")

    p._substrate_for = lambda key: _Sub(_Slow())  # type: ignore[method-assign]
    answer = p._run_turn("s:slow", "long task")
    assert answer.startswith("⏱ 本回合已经 1 分钟没有任何进展")
    row = ledger.read_ledger(tmp_path)[-1]
    assert "TurnTimeout" in row["error"]
    events = (p.session_dir("s:slow") / "events.jsonl").read_text(encoding="utf-8")
    assert '"kind": "turn_timeout"' in events
    assert store.read_inflight(p.session_dir("s:slow")) is None


# -- fallback credentials -----------------------------------------------------
def test_fallback_spec_from_env(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("AGENT3_HERMES_CONFIG", str(tmp_path / "none.yaml"))
    monkeypatch.delenv("AGENT3_FALLBACK_MODEL", raising=False)
    assert C.fallback_model_spec() is None
    monkeypatch.setenv("AGENT3_FALLBACK_MODEL", "backup-model")
    monkeypatch.setenv("AGENT3_FALLBACK_BASE_URL", "https://backup.example/v1")
    monkeypatch.setenv("AGENT3_FALLBACK_API_KEY", "k-backup")
    spec = C.fallback_model_spec()
    assert spec == {
        "model": "backup-model",
        "base_url": "https://backup.example/v1",
        "api_key": "k-backup",
    }


def test_fallback_spec_from_hermes_config(tmp_path: Path, monkeypatch) -> None:
    for name in ("AGENT3_FALLBACK_MODEL", "AGENT3_FALLBACK_BASE_URL", "AGENT3_FALLBACK_API_KEY"):
        monkeypatch.delenv(name, raising=False)
    cfg = tmp_path / "config.yaml"
    cfg.write_text(
        "providers:\n"
        "  openrouter:\n"
        "    base_url: https://openrouter.ai/api/v1\n"
        "    api_key: k-openrouter\n"
        "fallback_model:\n"
        "  model: stealth/ox-alpha\n"
        "  provider: openrouter\n",
        encoding="utf-8",
    )
    monkeypatch.setenv("AGENT3_HERMES_CONFIG", str(cfg))
    spec = C.fallback_model_spec()
    assert spec == {
        "model": "stealth/ox-alpha",
        "base_url": "https://openrouter.ai/api/v1",
        "api_key": "k-openrouter",
    }


def test_fallback_spec_inline_credentials_win(tmp_path: Path, monkeypatch) -> None:
    for name in ("AGENT3_FALLBACK_MODEL", "AGENT3_FALLBACK_BASE_URL", "AGENT3_FALLBACK_API_KEY"):
        monkeypatch.delenv(name, raising=False)
    cfg = tmp_path / "config.yaml"
    cfg.write_text(
        "providers:\n  openrouter:\n    api_key: k-provider\n"
        "fallback_model:\n  model: m2\n  provider: openrouter\n"
        "  base_url: https://inline.example/v1\n  api_key: k-inline\n",
        encoding="utf-8",
    )
    monkeypatch.setenv("AGENT3_HERMES_CONFIG", str(cfg))
    spec = C.fallback_model_spec() or {}
    assert spec["base_url"] == "https://inline.example/v1" and spec["api_key"] == "k-inline"


def test_env_fallback_model_does_not_inherit_the_block_endpoint(
    tmp_path: Path, monkeypatch
) -> None:
    """An env model that differs from the block model uses the primary endpoint instead.

    (Mixing `AGENT3_FALLBACK_MODEL=deepseek-chat` with the block's OpenRouter endpoint was
    ambiguous — OpenRouter answered 400 "matches multiple models".)
    """
    for name in ("AGENT3_FALLBACK_BASE_URL", "AGENT3_FALLBACK_API_KEY"):
        monkeypatch.delenv(name, raising=False)
    cfg = tmp_path / "config.yaml"
    cfg.write_text(
        "providers:\n  openrouter:\n    base_url: https://openrouter.ai/api/v1\n    api_key: k-or\n"
        "fallback_model:\n  model: stealth/ox-alpha\n  provider: openrouter\n",
        encoding="utf-8",
    )
    monkeypatch.setenv("AGENT3_HERMES_CONFIG", str(cfg))
    monkeypatch.setenv("AGENT3_FALLBACK_MODEL", "deepseek-chat")
    assert C.fallback_model_spec() == {"model": "deepseek-chat", "base_url": "", "api_key": ""}

    monkeypatch.setenv("AGENT3_FALLBACK_MODEL", "stealth/ox-alpha")  # same as the block → inherit
    spec = C.fallback_model_spec() or {}
    assert spec["base_url"] == "https://openrouter.ai/api/v1" and spec["api_key"] == "k-or"


def test_engine_carries_the_fallback_credentials(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("AGENT3_HERMES_CONFIG", str(tmp_path / "none.yaml"))
    monkeypatch.setenv("AGENT3_FALLBACK_MODEL", "backup-model")
    monkeypatch.setenv("AGENT3_FALLBACK_BASE_URL", "https://backup.example/v1")
    monkeypatch.setenv("AGENT3_FALLBACK_API_KEY", "k-backup")
    p = Agent3Processor(model="any-model", output_dir=tmp_path)
    assert p.engine.fallback_model == "backup-model"
    assert p.engine.fallback_base_url == "https://backup.example/v1"
    assert p.engine.fallback_api_key == "k-backup"


def test_fallback_agent_uses_its_own_endpoint(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("AGENT3_HERMES_CONFIG", str(tmp_path / "none.yaml"))
    monkeypatch.setenv("AGENT3_FALLBACK_MODEL", "backup-model")
    monkeypatch.setenv("AGENT3_FALLBACK_BASE_URL", "https://backup.example/v1")
    monkeypatch.setenv("AGENT3_FALLBACK_API_KEY", "k-backup")
    import agent3.core.turn_engine as te

    engine = te.TurnEngine(model="any-model", output_dir=tmp_path)
    seen: dict[str, Any] = {}

    def _fake_make_chat_model(model=None, **kwargs):
        seen["model"] = model
        seen.update(kwargs)
        return object()

    monkeypatch.setattr(te, "make_chat_model", _fake_make_chat_model)

    class _FakeSubstrate:
        def __init__(self, **kwargs) -> None:
            seen["substrate_model"] = kwargs.get("model")
            self.last_budget = None

        def build(self, ws, memory_context=None, extra_tools=None):
            return "fallback-agent"

    monkeypatch.setattr(te, "DeepAgentsSubstrate", _FakeSubstrate)
    agent = engine._fallback_agent_for("s:fb", tmp_path, "hi")
    assert agent == "fallback-agent" and seen["substrate_model"] is not None
    assert seen["model"] == "backup-model"
    assert seen["base_url"] == "https://backup.example/v1" and seen["api_key"] == "k-backup"


def test_fallback_answer_is_labelled_in_chat_and_transcript(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("AGENT3_HERMES_CONFIG", str(tmp_path / "none.yaml"))
    monkeypatch.setenv("AGENT3_FALLBACK_MODEL", "backup-model")
    p = Agent3Processor(model="primary-model", output_dir=tmp_path)

    class _Boom:
        def invoke(self, payload, cfg=None):
            raise ConnectionError("primary endpoint down")

    class _Backup:
        def invoke(self, payload, cfg=None):
            return {"messages": [*list(payload["messages"]), AIMessage(content="backup says hi")]}

    p._substrate_for = lambda key: _Sub(_Boom())  # type: ignore[method-assign]
    monkeypatch.setattr(p.engine, "_fallback_agent_for", lambda key, ws, text: _Backup())

    answer = p._run_turn("s:fbnote", "hello")
    assert answer.startswith(
        "🔄 主模型（primary-model）调用失败，本轮由备用模型 backup-model 回答。"
    )
    assert answer.endswith("backup says hi")
    transcript = (p.session_dir("s:fbnote") / "transcript.jsonl").read_text(encoding="utf-8")
    assert "本轮由备用模型 backup-model 回答" in transcript


def test_gateway_fallback_substrate_honours_its_own_credentials(
    tmp_path: Path, monkeypatch
) -> None:
    monkeypatch.setenv("AGENT3_HERMES_CONFIG", str(tmp_path / "none.yaml"))
    monkeypatch.setenv("AGENT3_FALLBACK_MODEL", "backup-model")
    monkeypatch.setenv("AGENT3_FALLBACK_BASE_URL", "https://backup.example/v1")
    monkeypatch.setenv("AGENT3_FALLBACK_API_KEY", "k-backup")
    import agent3.core.llm as llm_mod

    seen: dict[str, Any] = {}

    def _fake_make_chat_model(model=None, **kwargs):
        seen.update(model=model, **kwargs)
        return object()

    monkeypatch.setattr(llm_mod, "make_chat_model", _fake_make_chat_model)
    p = Agent3Processor(model="primary-model", output_dir=tmp_path)
    p._fallback_substrate_for("s:fbcred")
    assert seen["model"] == "backup-model"
    assert seen["base_url"] == "https://backup.example/v1" and seen["api_key"] == "k-backup"


# -- gateway env file ---------------------------------------------------------
def test_load_env_file(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.delenv("AGENT3_TEST_ONE", raising=False)
    monkeypatch.setenv("AGENT3_TEST_TWO", "from-process")
    f = tmp_path / "gateway.env"
    f.write_text(
        "# comment\n\n"
        "AGENT3_TEST_ONE=alpha\n"
        "AGENT3_TEST_TWO=from-file\n"
        "export AGENT3_TEST_THREE='quoted value'\n"
        "not a pair\n",
        encoding="utf-8",
    )
    assert C.load_env_file(f) == 2
    import os

    assert os.environ["AGENT3_TEST_ONE"] == "alpha"
    assert os.environ["AGENT3_TEST_TWO"] == "from-process"  # the process env wins
    assert os.environ["AGENT3_TEST_THREE"] == "quoted value"
    assert C.load_env_file(tmp_path / "missing.env") == 0


def test_gateway_env_file_next_to_the_config(tmp_path: Path) -> None:
    cfg = tmp_path / "agent3-gateway.yaml"
    assert C.gateway_env_file(cfg) == tmp_path / "agent3-gateway.env"
    assert C.gateway_env_file(None).name == "gateway.env"
