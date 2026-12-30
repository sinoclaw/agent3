"""Reliability: LLM retry budget (env), fallback model, graceful turn failures."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path

from agent3.channels.gateway import Agent3Processor
from agent3.core import llm
from agent3.infra import ledger


class _FailAgent:
    def __init__(self, exc: BaseException) -> None:
        self.exc = exc
        self.calls = 0

    def invoke(self, payload, cfg=None):  # noqa: ANN001, ANN003, ARG002
        self.calls += 1
        raise self.exc


class _OkAgent:
    def __init__(self, answer: str) -> None:
        self.answer = answer
        self.calls = 0

    def invoke(self, payload, cfg=None):  # noqa: ANN001, ANN003, ARG002
        from langchain_core.messages import AIMessage

        self.calls += 1
        return {
            "messages": list(payload["messages"])
            + [
                AIMessage(
                    content=self.answer,
                    usage_metadata={"input_tokens": 5, "output_tokens": 2, "total_tokens": 7},
                )
            ]
        }


class _Sub:
    def __init__(self, agent) -> None:  # noqa: ANN001
        self.agent = agent

    def build(self, ws, memory_context=None, extra_tools=None):  # noqa: ANN001, ANN201, ARG002
        return self.agent


def test_llm_retries_env(monkeypatch) -> None:
    monkeypatch.setattr(
        llm, "resolve_credentials", lambda: llm.Credentials("http://127.0.0.1:1/v1", "k")
    )
    monkeypatch.setenv("AGENT3_LLM_RETRIES", "5")
    assert llm.make_chat_model("deepseek-flash").max_retries == 5
    monkeypatch.setenv("AGENT3_LLM_RETRIES", "0")
    assert llm.make_chat_model("deepseek-flash").max_retries == 0
    monkeypatch.setenv("AGENT3_LLM_RETRIES", "not-a-number")
    assert llm.make_chat_model("deepseek-flash").max_retries == 2
    monkeypatch.delenv("AGENT3_LLM_RETRIES", raising=False)
    assert llm.make_chat_model("deepseek-flash").max_retries == 2
    assert llm.make_chat_model("deepseek-flash", max_retries=7).max_retries == 7


def test_fallback_model_answers_when_primary_fails(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("AGENT3_FALLBACK_MODEL", "fallback-model")
    p = Agent3Processor(model="primary-model", output_dir=tmp_path)
    primary = _FailAgent(RuntimeError("primary is down"))
    backup = _OkAgent("fallback answer")
    called: list[str] = []
    p._substrate_for = lambda key: _Sub(primary)  # type: ignore[method-assign]
    p._fallback_substrate_for = lambda key: called.append(key) or _Sub(backup)  # type: ignore[method-assign]

    answer = p._run_turn("s:fb", "hello")
    assert answer.startswith(
        "🔄 主模型（primary-model）调用失败，本轮由备用模型 fallback-model 回答。"
    )
    assert answer.endswith("fallback answer")
    assert primary.calls == 1 and backup.calls == 1 and called == ["s:fb"]
    rows = ledger.read_ledger(tmp_path)
    assert rows[-1]["model"] == "fallback-model" and "error" not in rows[-1]
    meta = json.loads((p.session_dir("s:fb") / "session.json").read_text(encoding="utf-8"))
    assert meta["model"] == "fallback-model" and meta["turns"] == 1
    events = (p.session_dir("s:fb") / "events.jsonl").read_text(encoding="utf-8")
    assert '"kind": "fallback"' in events and "fallback-model" in events


def test_failure_is_recorded_not_raised_then_session_recovers(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("AGENT3_FALLBACK_MODEL", "fb-model")
    p = Agent3Processor(model="primary-model", output_dir=tmp_path)
    p._substrate_for = lambda key: _Sub(_FailAgent(RuntimeError("primary boom")))  # type: ignore[method-assign]
    p._fallback_substrate_for = lambda key: _Sub(_FailAgent(RuntimeError("fallback boom")))  # type: ignore[method-assign]

    answer = p._run_turn("s:fail", "hello")
    assert answer.startswith("⚠️ 本回合失败：") and "fallback boom" in answer
    rows = ledger.read_ledger(tmp_path)
    assert len(rows) == 1
    r = rows[0]
    assert r["turn"] == 1 and "fallback boom" in r["error"] and r["cost_cny"] == 0.0
    assert r["prompt_tokens"] == 0 and r["completion_tokens"] == 0
    session_dir = p.session_dir("s:fail")
    meta = json.loads((session_dir / "session.json").read_text(encoding="utf-8"))
    assert meta["turns"] == 1
    tr = [
        json.loads(x)
        for x in (session_dir / "transcript.jsonl").read_text(encoding="utf-8").splitlines()
    ]
    assert tr[-1]["turn"] == 1 and "本回合失败" in tr[-1]["assistant"]
    # the failed exchange is kept in history (user + error notice) so the model has context
    assert len(p.engine.histories["s:fail"]) == 2

    # next turn succeeds on the primary model and numbering continues
    p._substrate_for = lambda key: _Sub(_OkAgent("recovered"))  # type: ignore[method-assign]
    p.engine._agents.pop("s:fail", None)  # type: ignore[attr-defined]  (drop the cached failing agent)
    assert p._run_turn("s:fail", "again") == "recovered"
    rows = ledger.read_ledger(tmp_path)
    assert [x["turn"] for x in rows] == [1, 2] and "error" not in rows[1]
    assert rows[1]["model"] == "primary-model"


def test_failure_without_fallback(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.delenv("AGENT3_FALLBACK_MODEL", raising=False)
    # the shared Hermes config may define a fallback_model block — point it at nothing
    monkeypatch.setenv("AGENT3_HERMES_CONFIG", str(tmp_path / "no-such-config.yaml"))
    p = Agent3Processor(model="primary-model", output_dir=tmp_path)
    p._substrate_for = lambda key: _Sub(_FailAgent(RuntimeError("boom")))  # type: ignore[method-assign]

    def _no_fallback(key):  # noqa: ANN001, ANN202
        raise AssertionError("fallback must not be used without AGENT3_FALLBACK_MODEL")

    p._fallback_substrate_for = _no_fallback  # type: ignore[method-assign]
    answer = p._run_turn("s:nofb", "hi")
    assert answer.startswith("⚠️ 本回合失败：") and "RuntimeError: boom" in answer
    assert ledger.read_ledger(tmp_path)[0]["error"].startswith("RuntimeError: boom")


def test_trace_reports_error_turns(tmp_path: Path, capsys) -> None:
    from agent3 import cli

    ledger.record(
        tmp_path,
        {"session": "s:e", "ts": 1.0, "turn": 1, "model": "m", "error": "boom", "cost_cny": 0.0},
    )
    assert cli.main(["trace", "--output", str(tmp_path), "--json"]) == 0
    data = json.loads(capsys.readouterr().out)
    assert data["total"]["errors"] == 1 and data["sessions"]["s:e"]["errors"] == 1
    assert cli.main(["trace", "--output", str(tmp_path)]) == 0
    out = capsys.readouterr().out
    assert "errors=1" in out


def test_gateway_builds_fallback_substrate_on_env_model(tmp_path: Path, monkeypatch) -> None:
    import agent3.core.llm as llm_mod

    monkeypatch.setenv("AGENT3_FALLBACK_MODEL", "fb-model")
    seen: list[str] = []
    monkeypatch.setattr(
        llm_mod, "make_chat_model", lambda model=None, **kw: seen.append(model or "") or object()
    )
    p = Agent3Processor(model="main-model", output_dir=tmp_path, security="standard")
    sub = p._fallback_substrate_for("k")  # noqa: SLF001
    assert seen == ["fb-model"] and sub.approver is not None
    p._substrate_for("k")  # noqa: SLF001
    assert seen[-1] == "main-model"
    assert asyncio.get_event_loop_policy() is not None
