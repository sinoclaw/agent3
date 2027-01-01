"""Turn-failure triage: only provider/network faults may trigger the fallback model.

Live evidence (gateway events 2026-12-31): a local ``FileNotFoundError`` from the cron
store was treated as a model failure and re-ran the whole turn on ``deepseek-chat``;
and a 402 ``Insufficient Balance`` fell back to a model on the same key, which could
only fail the same way.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from agent3.channels.gateway import Agent3Processor
from agent3.core import errors as triage


class _APIStatusError(Exception):
    """Stand-in for openai.APIStatusError (matched by name + status_code)."""

    def __init__(self, message: str, status_code: int) -> None:
        super().__init__(message)
        self.status_code = status_code


_APIStatusError.__name__ = "APIStatusError"


class _FailingAgent:
    def __init__(self, exc: BaseException) -> None:
        self.exc = exc
        self.calls = 0

    def invoke(self, payload, cfg=None):
        self.calls += 1
        raise self.exc


class _OkAgent:
    def __init__(self, answer: str) -> None:
        self.answer = answer
        self.calls = 0

    def invoke(self, payload, cfg=None):
        from langchain_core.messages import AIMessage

        self.calls += 1
        return {"messages": [*list(payload["messages"]), AIMessage(content=self.answer)]}


class _Sub:
    def __init__(self, agent) -> None:
        self.agent = agent

    def build(self, ws, memory_context=None, extra_tools=None):
        return self.agent


@pytest.mark.parametrize(
    "exc",
    [
        TimeoutError("timed out"),
        ConnectionError("connection reset"),
        _APIStatusError("rate limited", 429),
        _APIStatusError("server error", 503),
    ],
)
def test_provider_faults_are_model_errors(exc: BaseException) -> None:
    assert triage.is_model_error(exc)


@pytest.mark.parametrize(
    "exc",
    [
        FileNotFoundError("cron.tmp -> cron.json"),
        ValueError("bad tool arg"),
        KeyError("missing"),
        RuntimeError("local bug"),
        _APIStatusError("Insufficient Balance", 402),
        _APIStatusError("invalid api key", 401),
        _APIStatusError("bad request", 400),
    ],
)
def test_local_and_client_faults_are_not_model_errors(exc: BaseException) -> None:
    assert not triage.is_model_error(exc)


def test_wrapped_cause_chain_is_inspected() -> None:
    """langgraph/wrapper exceptions keep the provider fault in __cause__."""
    try:
        try:
            raise ConnectionError("dns failure")
        except ConnectionError as inner:
            raise RuntimeError("agent invoke failed") from inner
    except RuntimeError as outer:
        assert triage.status_code(outer) is None
        assert triage.is_model_error(outer)
        assert triage.error_class(outer) == "RuntimeError"


def test_status_code_reads_response_object() -> None:
    class _Resp:
        status_code = 502

    class _Err(Exception):
        response = _Resp()

    assert triage.status_code(_Err("x")) == 502
    assert triage.error_class(_Err("x")) == "_Err[502]"


def test_error_class_without_status() -> None:
    assert triage.error_class(ValueError("x")) == "ValueError"


def test_same_endpoint_detects_shared_credential() -> None:
    base = "https://api.deepseek.com/v1"
    assert triage.same_endpoint(base, "", "k", "")
    assert triage.same_endpoint(base, base + "/", "k", "k")
    assert not triage.same_endpoint(base, "https://openrouter.ai/api/v1", "k", "k2")
    assert not triage.same_endpoint("", "", "", "")


def test_verdict_reasons() -> None:
    allowed, why = triage.fallback_verdict(
        ConnectionError("down"), primary_model="m1", fallback_model=""
    )
    assert not allowed and "no fallback" in why

    allowed, why = triage.fallback_verdict(
        FileNotFoundError("x"), primary_model="m1", fallback_model="m2"
    )
    assert not allowed and "not a model/network error" in why

    allowed, why = triage.fallback_verdict(
        _APIStatusError("Insufficient Balance", 402),
        primary_model="m1",
        fallback_model="m2",
        primary_base_url="https://api.deepseek.com/v1",
        primary_api_key="k",
    )
    assert not allowed and "endpoint/credential refused" in why

    allowed, why = triage.fallback_verdict(
        _APIStatusError("bad gateway", 502),
        primary_model="same",
        fallback_model="same",
        primary_base_url="https://api.deepseek.com/v1",
        fallback_base_url="https://api.deepseek.com/v1",
        primary_api_key="k",
        fallback_api_key="k",
    )
    assert not allowed and "same model on the same endpoint" in why

    allowed, _ = triage.fallback_verdict(
        ConnectionError("down"),
        primary_model="m1",
        fallback_model="m2",
        primary_base_url="https://api.deepseek.com/v1",
        fallback_base_url="https://openrouter.ai/api/v1",
    )
    assert allowed


def test_local_error_does_not_fall_back(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("AGENT3_FALLBACK_MODEL", "fallback-model")
    p = Agent3Processor(model="primary-model", output_dir=tmp_path)
    primary = _FailingAgent(FileNotFoundError("cron.tmp -> cron.json"))
    backup = _OkAgent("fallback answer")
    called: list[str] = []
    p._substrate_for = lambda key: _Sub(primary)  # type: ignore[method-assign]
    p._fallback_substrate_for = lambda key: called.append(key) or _Sub(backup)  # type: ignore[method-assign]

    answer = p._run_turn("s:local", "hello")
    assert answer.startswith("⚠️ 本回合失败：") and "FileNotFoundError" in answer
    assert primary.calls == 1 and backup.calls == 0 and called == []
    events = (p.session_dir("s:local") / "events.jsonl").read_text(encoding="utf-8")
    assert '"kind": "fallback_skipped"' in events and "not a model/network error" in events
    assert '"kind": "fallback"' not in events


def test_provider_error_falls_back_and_records_class(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("AGENT3_FALLBACK_MODEL", "fallback-model")
    p = Agent3Processor(model="primary-model", output_dir=tmp_path)
    primary = _FailingAgent(_APIStatusError("rate limited", 429))
    backup = _OkAgent("fallback answer")
    p._substrate_for = lambda key: _Sub(primary)  # type: ignore[method-assign]
    p._fallback_substrate_for = lambda key: _Sub(backup)  # type: ignore[method-assign]

    answer = p._run_turn("s:fbclass", "hello")
    assert answer.endswith("fallback answer") and backup.calls == 1
    rows = [
        json.loads(line)
        for line in (p.session_dir("s:fbclass") / "events.jsonl")
        .read_text(encoding="utf-8")
        .splitlines()
    ]
    fb = next(r for r in rows if r.get("kind") == "fallback")
    assert fb["error_class"] == "APIStatusError[429]"
    assert fb["from_model"] == "primary-model" and fb["to_model"] == "fallback-model"


def test_402_on_shared_key_fails_fast(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("AGENT3_FALLBACK_MODEL", "fallback-model")
    p = Agent3Processor(model="primary-model", output_dir=tmp_path)
    primary = _FailingAgent(_APIStatusError("Insufficient Balance", 402))
    backup = _OkAgent("fallback answer")
    called: list[str] = []
    p._substrate_for = lambda key: _Sub(primary)  # type: ignore[method-assign]
    p._fallback_substrate_for = lambda key: called.append(key) or _Sub(backup)  # type: ignore[method-assign]

    answer = p._run_turn("s:402", "hello")
    assert answer.startswith("⚠️ 本回合失败：") and backup.calls == 0 and called == []


def test_primary_endpoint_lookup_is_fault_tolerant(monkeypatch) -> None:
    p = Agent3Processor(model="primary-model", output_dir="/tmp/agent3-errors-test")
    from agent3.core import providers

    monkeypatch.setattr(
        providers, "resolve_model_spec", lambda *a, **k: (_ for _ in ()).throw(ValueError("x"))
    )
    assert p.engine._primary_base_url("primary-model") == ""
    assert p.engine._primary_api_key("primary-model") == ""
