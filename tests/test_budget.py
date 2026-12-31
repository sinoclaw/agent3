"""Turn budget: Hermes-style iteration counting + graceful wrap-up at the limit."""

from __future__ import annotations

import json
import sys
import tempfile
from pathlib import Path
from typing import Any

import pytest
from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessage
from langchain_core.outputs import ChatGeneration, ChatResult

from agent3.channels.gateway import Agent3Processor
from agent3.core import budget as B
from agent3.infra import ledger


# -- config parsing -----------------------------------------------------------
def test_max_turns_env(monkeypatch) -> None:
    monkeypatch.delenv("AGENT3_MAX_TURNS", raising=False)
    assert B.max_turns() == 150 == B.DEFAULT_MAX_TURNS
    monkeypatch.setenv("AGENT3_MAX_TURNS", "30")
    assert B.max_turns() == 30
    monkeypatch.setenv("AGENT3_MAX_TURNS", "12.0")
    assert B.max_turns() == 12
    for spelling in ("0", "-1", "none", "unlimited", "inf", "∞"):
        monkeypatch.setenv("AGENT3_MAX_TURNS", spelling)
        assert B.max_turns() == sys.maxsize, spelling
    monkeypatch.setenv("AGENT3_MAX_TURNS", "many")
    assert B.max_turns() == 150  # unparseable → default, never a crash


def test_recursion_limit_env(monkeypatch) -> None:
    monkeypatch.delenv("AGENT3_RECURSION_LIMIT", raising=False)
    assert B.recursion_limit() == 900
    monkeypatch.setenv("AGENT3_RECURSION_LIMIT", "800")
    assert B.recursion_limit() == 800
    monkeypatch.setenv("AGENT3_RECURSION_LIMIT", "nonsense")
    assert B.recursion_limit() == 900
    monkeypatch.setenv("AGENT3_RECURSION_LIMIT", "-3")
    assert B.recursion_limit() == 900


# -- the counter --------------------------------------------------------------
def test_turn_budget_counts_model_calls() -> None:
    b = B.TurnBudget(2)
    assert [b.consume() for _ in range(3)] == [True, True, False]
    assert b.used == 3 and b.exhausted is True
    b.reset()
    assert b.used == 0 and b.exhausted is False and b.snapshot() == {"used": 0, "max_turns": 2}


def test_turn_budget_token_accounting() -> None:
    b = B.TurnBudget(5)
    b.add_usage(100, 20)
    b.add_usage(0, 0)
    b.add_usage(-5, -5)  # negative usage never lowers the bill
    assert b.usage() == {
        "prompt_tokens": 100,
        "completion_tokens": 20,
        "cache_read_tokens": 0,
        "total_tokens": 120,
    }
    b.reset()
    assert b.usage()["total_tokens"] == 0


def test_turn_budget_tracks_cache_read_tokens() -> None:
    b = B.TurnBudget(5)
    b.add_usage(1000, 20, 900)
    u = b.usage()
    assert u["prompt_tokens"] == 1000 and u["cache_read_tokens"] == 900
    assert u["total_tokens"] == 1020
    b.reset()
    assert b.usage()["cache_read_tokens"] == 0


class _CachedResponse:
    def __init__(self, pt: int, ct: int, cr: int) -> None:
        self.result = [
            AIMessage(
                content="",
                usage_metadata={
                    "input_tokens": pt,
                    "output_tokens": ct,
                    "total_tokens": pt + ct,
                    "input_token_details": {"cache_read": cr},
                },
            )
        ]


def test_middleware_picks_up_cache_read_tokens() -> None:
    budget = B.TurnBudget(3)
    mw = B.make_budget_middleware(budget)
    mw.wrap_model_call(_Request(_CountModel()), lambda request: _CachedResponse(400, 10, 350))
    u = budget.usage()
    assert u["prompt_tokens"] == 400 and u["cache_read_tokens"] == 350


# -- the middleware -----------------------------------------------------------
class _FakeResponse:
    def __init__(self, pt: int = 0, ct: int = 0) -> None:
        self.result = [
            AIMessage(
                content="",
                usage_metadata={"input_tokens": pt, "output_tokens": ct, "total_tokens": pt + ct},
            )
        ]


class _CountModel:
    """Unbound model stand-in: records the wrap-up call and answers with a summary."""

    def __init__(self, text: str = "SUMMARY OF WORK", boom: Exception | None = None) -> None:
        self.text, self.boom, self.calls = text, boom, []

    def invoke(self, messages):
        self.calls.append(messages)
        if self.boom is not None:
            raise self.boom
        return AIMessage(
            content=self.text,
            usage_metadata={"input_tokens": 7, "output_tokens": 3, "total_tokens": 10},
        )


class _Request:
    def __init__(self, model: Any, messages: list[Any] | None = None, system: Any = None) -> None:
        self.model = model
        self.messages = messages or []
        self.system_message = system


def test_middleware_counts_usage_and_wraps_up_at_the_budget() -> None:
    budget = B.TurnBudget(2)
    mw = B.make_budget_middleware(budget)
    handled = {"n": 0}

    def handler(request):
        handled["n"] += 1
        return _FakeResponse(pt=11, ct=4)

    req = _Request(_CountModel())
    for _ in range(2):
        mw.wrap_model_call(req, handler)
    assert handled["n"] == 2 and budget.usage() == {
        "prompt_tokens": 22,
        "completion_tokens": 8,
        "cache_read_tokens": 0,
        "total_tokens": 30,
    }

    wrapped = mw.wrap_model_call(req, handler)  # 3rd model call → budget spent
    assert handled["n"] == 2  # the model handler is NOT called again
    assert isinstance(wrapped, AIMessage) and not wrapped.tool_calls
    assert wrapped.content == "SUMMARY OF WORK"
    # the wrap-up call itself is billed too
    assert budget.usage() == {
        "prompt_tokens": 29,
        "completion_tokens": 11,
        "cache_read_tokens": 0,
        "total_tokens": 40,
    }


def test_wrapup_sees_the_conversation_plus_a_nudge() -> None:
    budget = B.TurnBudget(1)
    model = _CountModel()
    request = _Request(model, messages=[AIMessage(content="did stuff")], system=object())
    msg = B.wrapup_message(request, budget)
    assert msg.content == "SUMMARY OF WORK"
    sent = model.calls[0]
    assert len(sent) == 3 and sent[-1].content == B.WRAPUP_NUDGE


def test_wrapup_falls_back_when_the_model_fails() -> None:
    budget = B.TurnBudget(1)
    budget.consume()
    msg = B.wrapup_message(_Request(_CountModel(boom=RuntimeError("api down"))), budget)
    assert msg.content == B.WRAPUP_FALLBACK.format(used=1, max=1)
    assert not msg.tool_calls


def test_wrapup_without_a_model_uses_the_canned_text() -> None:
    budget = B.TurnBudget(1)
    assert B.wrapup_message(_Request(None), budget).content.startswith("⚠️ 本回合达到步数上限")


# -- the real deepagents graph -------------------------------------------------
_LOOP: dict = {}


class _LoopModel(BaseChatModel):
    """Always asks for another tool call until the wrap-up nudge shows up."""

    @property
    def _llm_type(self) -> str:
        return "loop"

    def bind_tools(self, tools, **kwargs):
        return self

    def _generate(self, messages, stop=None, run_manager=None, **kwargs):
        _LOOP["calls"] = _LOOP.get("calls", 0) + 1
        if any(B.WRAPUP_NUDGE in str(getattr(m, "content", "")) for m in messages):
            _LOOP["wrapups"] = _LOOP.get("wrapups", 0) + 1
            return ChatResult(
                generations=[ChatGeneration(message=AIMessage(content="WRAP SUMMARY"))]
            )
        call_id = f"c{_LOOP['calls']}"
        return ChatResult(
            generations=[
                ChatGeneration(
                    message=AIMessage(
                        content="",
                        tool_calls=[
                            {
                                "name": "write_file",
                                "args": {"file_path": "/x.txt", "content": "hi"},
                                "id": call_id,
                            }
                        ],
                    )
                )
            ]
        )


def test_deepagents_turn_ends_with_a_summary_instead_of_recursion_error() -> None:
    from agent3.core.substrate import build_agent_with_prompt

    budget = B.TurnBudget(3)
    _LOOP.clear()
    ws = Path(tempfile.mkdtemp())
    agent = build_agent_with_prompt(
        ws, "test prompt", model=_LoopModel(), middleware=[B.make_budget_middleware(budget)]
    )
    out = agent.invoke({"messages": [{"role": "user", "content": "go"}]}, {"recursion_limit": 600})
    last = out["messages"][-1]
    assert last.content == "WRAP SUMMARY" and not last.tool_calls
    assert _LOOP == {"calls": 4, "wrapups": 1}  # 3 budgeted calls + 1 wrap-up
    assert budget.exhausted is True


# -- turn engine integration ---------------------------------------------------
class _BoomAgent:
    def __init__(self, exc: BaseException, budget: Any = None) -> None:
        self.exc, self.budget = exc, budget

    def invoke(self, payload, cfg=None):
        if self.budget is not None:  # what the budget middleware would have counted
            self.budget.consume()
            self.budget.add_usage(500, 60)
        raise self.exc


class _OkAgent:
    def __init__(self, budget: Any = None, answer: str = "ok") -> None:
        self.budget, self.answer = budget, answer
        self.seen: list[int] = []

    def invoke(self, payload, cfg=None):
        if self.budget is not None:
            self.budget.consume()  # pretend the middleware counted one model call
            self.seen.append(self.budget.used)
        return {"messages": [*list(payload["messages"]), AIMessage(content=self.answer)]}


class _Sub:
    def __init__(self, agent: Any, budget: Any = None) -> None:
        self.agent, self.last_budget = agent, budget

    def build(self, ws, memory_context=None, extra_tools=None):
        return self.agent


class _SummaryModel:
    def __init__(self, text: str = "已做完 A、B，还差 C") -> None:
        self.text, self.calls = text, 0

    def invoke(self, messages):
        self.calls += 1
        return AIMessage(
            content=self.text,
            usage_metadata={"input_tokens": 40, "output_tokens": 6, "total_tokens": 46},
        )


def test_recursion_error_wraps_up_with_a_summary_and_bills_it(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.delenv("AGENT3_FALLBACK_MODEL", raising=False)
    p = Agent3Processor(model="any-model", output_dir=tmp_path)
    p._substrate_for = lambda key: _Sub(_BoomAgent(_RecursionError()))  # type: ignore[method-assign]
    model = _SummaryModel()
    p.engine._bare_model = lambda: model  # type: ignore[attr-defined]

    answer = p._run_turn("s:lim", "do the big thing")
    assert answer == "已做完 A、B，还差 C" and model.calls == 1
    row = ledger.read_ledger(tmp_path)[-1]
    assert (
        "error" not in row
        and row["prompt_tokens"] == 40
        and row["completion_tokens"] == 6
        and row["cost_cny"] > 0
    )
    events = (p.session_dir("s:lim") / "events.jsonl").read_text(encoding="utf-8")
    assert '"kind": "budget_exhausted"' in events and "GraphRecursionError" in events
    # the summary is the turn's answer: history keeps user + summary, no ⚠️ failure notice
    hist = p.engine.histories["s:lim"]
    assert hist[-1].content == "已做完 A、B，还差 C" and len(hist) == 2


class _RecursionError(Exception):
    """Stand-in for langgraph's GraphRecursionError (matched by class name)."""


_RecursionError.__name__ = "GraphRecursionError"


def test_failed_turn_bills_the_tokens_the_budget_saw(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.delenv("AGENT3_FALLBACK_MODEL", raising=False)
    monkeypatch.setenv("AGENT3_HERMES_CONFIG", str(tmp_path / "no-such-config.yaml"))
    budget = B.TurnBudget(90)
    p = Agent3Processor(model="any-model", output_dir=tmp_path)
    p._substrate_for = lambda key: _Sub(_BoomAgent(RuntimeError("boom"), budget), budget=budget)  # type: ignore[method-assign]

    answer = p._run_turn("s:killed", "hello")
    assert answer.startswith("⚠️ 本回合失败：")
    row = ledger.read_ledger(tmp_path)[-1]
    assert "boom" in row["error"] and row["prompt_tokens"] == 500 and row["completion_tokens"] == 60
    assert row["cost_cny"] > 0
    meta = json.loads((p.session_dir("s:killed") / "session.json").read_text(encoding="utf-8"))
    assert meta["usage"]["prompt_tokens"] == 500 and meta["usage"]["total_tokens"] == 560


def test_budget_is_reset_for_every_turn(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.delenv("AGENT3_FALLBACK_MODEL", raising=False)
    budget = B.TurnBudget(90)
    agent = _OkAgent(budget)
    p = Agent3Processor(model="any-model", output_dir=tmp_path)
    p._substrate_for = lambda key: _Sub(agent, budget=budget)  # type: ignore[method-assign]

    assert p._run_turn("s:reset", "first") == "ok"
    assert p._run_turn("s:reset", "second") == "ok"
    assert agent.seen == [1, 1]  # each turn starts from zero, not 1 then 2


def test_turn_engine_reads_the_recursion_limit_from_env(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("AGENT3_RECURSION_LIMIT", "777")
    p = Agent3Processor(model="any-model", output_dir=tmp_path)
    assert p.engine.recursion_limit == 777  # type: ignore[attr-defined]
    # and the value reaches langgraph's config
    seen: dict = {}

    class _SpyAgent:
        def invoke(self, payload, cfg=None):
            seen.update(cfg or {})
            return {"messages": [*list(payload["messages"]), AIMessage(content="ok")]}

    p._substrate_for = lambda key: _Sub(_SpyAgent())  # type: ignore[method-assign]
    p._run_turn("s:cfg", "hi")
    assert seen["recursion_limit"] == 777


@pytest.mark.parametrize("exc_type", [RuntimeError, ValueError])
def test_non_recursion_errors_are_not_treated_as_a_limit(
    tmp_path: Path, monkeypatch, exc_type
) -> None:
    monkeypatch.delenv("AGENT3_FALLBACK_MODEL", raising=False)
    p = Agent3Processor(model="any-model", output_dir=tmp_path)
    p._substrate_for = lambda key: _Sub(_BoomAgent(exc_type("nope")))  # type: ignore[method-assign]
    assert p._run_turn("s:other", "hi").startswith("⚠️ 本回合失败：")
