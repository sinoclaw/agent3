"""Loop guard: identical consecutive tool calls are cut off instead of re-run."""

from __future__ import annotations

from agent3.core import loopguard as L


def test_max_repeat_env(monkeypatch) -> None:
    monkeypatch.delenv("AGENT3_LOOP_GUARD", raising=False)
    assert L.max_repeat() == 3 == L.DEFAULT_MAX_REPEAT
    monkeypatch.setenv("AGENT3_LOOP_GUARD", "5")
    assert L.max_repeat() == 5
    monkeypatch.setenv("AGENT3_LOOP_GUARD", "0")
    assert L.max_repeat() == 0
    monkeypatch.setenv("AGENT3_LOOP_GUARD", "nonsense")
    assert L.max_repeat() == 3
    monkeypatch.setenv("AGENT3_LOOP_GUARD", "-2")
    assert L.max_repeat() == 0


def test_guard_counts_only_consecutive_identical_calls() -> None:
    g = L.LoopGuard(3)
    assert [g.check("execute", {"command": "ls"}) for _ in range(3)] == [False, False, True]
    assert g.streak == 3 and g.blocked == 1
    # a different call resets the streak
    assert g.check("read_file", {"file_path": "/x"}) is False
    assert g.streak == 1
    # same tool, different args → not a repeat
    assert g.check("execute", {"command": "ls -la"}) is False
    assert g.streak == 1
    # argument key order must not defeat the guard
    assert g.check("execute", {"b": 1, "a": 2}) is False
    assert g.check("execute", {"a": 2, "b": 1}) is False
    assert g.check("execute", {"a": 2, "b": 1}) is True


def test_guard_can_be_disabled_and_reset() -> None:
    off = L.LoopGuard(0)
    assert [off.check("execute", {"command": "ls"}) for _ in range(5)] == [False] * 5
    g = L.LoopGuard(2)
    g.check("execute", {"command": "ls"})
    g.check("execute", {"command": "ls"})
    assert g.blocked == 1
    g.reset()
    assert g.streak == 0 and g.blocked == 0
    assert g.check("execute", {"command": "ls"}) is False  # the new turn starts clean


class _Req:
    def __init__(self, name: str, args: dict, call_id: str = "c1") -> None:
        self.tool_call = {"name": name, "args": args, "id": call_id}


def test_middleware_blocks_the_third_identical_call(monkeypatch) -> None:
    monkeypatch.delenv("AGENT3_LOOP_GUARD", raising=False)
    from langchain_core.messages import ToolMessage

    guard = L.LoopGuard(3)
    mw = L.make_loop_guard_middleware(guard)
    calls = {"n": 0}

    def handler(request):  # noqa: ANN001, ANN202, ARG001
        calls["n"] += 1
        return ToolMessage(content=f"output {calls['n']}", tool_call_id="c1", name="execute")

    req = _Req("execute", {"command": "pytest -q"})
    first = mw.wrap_tool_call(req, handler)
    second = mw.wrap_tool_call(req, handler)
    third = mw.wrap_tool_call(req, handler)
    assert calls["n"] == 2  # the blocked call never reaches the tool
    assert str(first.content).startswith("output")
    assert str(second.content).startswith("output 2")
    assert "Loop guard" in str(third.content) and "3 times in a row" in str(third.content)
    # a different command runs normally again
    fourth = mw.wrap_tool_call(_Req("execute", {"command": "pytest -q tests/test_x.py"}), handler)
    assert calls["n"] == 3 and str(fourth.content).startswith("output 3")


def test_repeated_calls_with_intervening_different_call_run(monkeypatch) -> None:
    """pytest after each edit is legitimate: the streak resets on any other call."""
    monkeypatch.delenv("AGENT3_LOOP_GUARD", raising=False)
    from langchain_core.messages import ToolMessage

    guard = L.LoopGuard(3)
    mw = L.make_loop_guard_middleware(guard)
    ran = {"n": 0}

    def handler(request):  # noqa: ANN001, ANN202, ARG001
        ran["n"] += 1
        return ToolMessage(content="ok", tool_call_id="c1", name="execute")

    test_call = _Req("execute", {"command": "pytest -q"})
    edit_call = _Req("edit_file", {"file_path": "/a.py", "old_string": "a", "new_string": "b"})
    for _ in range(4):
        mw.wrap_tool_call(test_call, handler)
        mw.wrap_tool_call(edit_call, handler)
    assert ran["n"] == 8  # nothing was blocked


class _StuckModel:
    """Always repeats the same tool call; stops when the loop guard's message arrives."""

    def __init__(self) -> None:
        self.calls = 0

    # deepagents wraps the model via bind_tools when it is a Runnable-ish object;
    # a plain callable object is enough for create_deep_agent only if it is a
    # langchain model — so build one here.
    @property
    def _llm_type(self) -> str:  # pragma: no cover - attribute used by BaseChatModel
        return "stuck"


def test_real_deepagents_graph_gets_cut_off_by_the_guard(tmp_path) -> None:
    from langchain_core.language_models.chat_models import BaseChatModel
    from langchain_core.messages import AIMessage
    from langchain_core.outputs import ChatGeneration, ChatResult

    from agent3.core.substrate import build_agent_with_prompt

    state = {"calls": 0}

    class Model(BaseChatModel):
        @property
        def _llm_type(self) -> str:
            return "stuck"

        def bind_tools(self, tools, **kwargs):  # noqa: ANN001, ANN003, ARG002
            return self

        def _generate(self, messages, stop=None, run_manager=None, **kwargs):  # noqa: ANN001, ANN003, ARG002
            if any("Loop guard" in str(getattr(m, "content", "")) for m in messages):
                return ChatResult(
                    generations=[ChatGeneration(message=AIMessage(content="STUCK: giving up"))]
                )
            state["calls"] += 1
            return ChatResult(
                generations=[
                    ChatGeneration(
                        message=AIMessage(
                            content="",
                            tool_calls=[
                                {
                                    "name": "write_file",
                                    "args": {"file_path": "/x.txt", "content": "hi"},
                                    "id": f"c{state['calls']}",
                                }
                            ],
                        )
                    )
                ]
            )

    guard = L.LoopGuard(3)
    agent = build_agent_with_prompt(
        tmp_path, "test prompt", model=Model(), middleware=[L.make_loop_guard_middleware(guard)]
    )
    out = agent.invoke({"messages": [{"role": "user", "content": "go"}]}, {"recursion_limit": 200})
    assert out["messages"][-1].content == "STUCK: giving up"
    assert guard.blocked == 1 and state["calls"] == 3  # 3 model calls, the 3rd was cut off
