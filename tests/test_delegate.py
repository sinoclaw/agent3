from __future__ import annotations

import time

from pydantic import BaseModel

from agent3.core.delegate import (
    extract_json,
    make_delegate_tool,
    run_delegate_tasks,
    validate_output,
)


class _Task(BaseModel):
    goal: str
    context: str = ""
    role: str = ""
    output_schema: dict | None = None


def test_extract_json_and_validation() -> None:
    assert extract_json('```json\n{"a": 1}\n```') == {"a": 1}
    assert extract_json('here: {"a": 2} done') == {"a": 2}
    schema = {"type": "object", "required": ["a"], "properties": {"a": {"type": "integer"}}}
    ok, data, err = validate_output('{"a": 1}', schema)
    assert ok and data == {"a": 1} and err == ""
    bad, _, err2 = validate_output('{"a": "x"}', schema)
    assert not bad and ("expected integer" in err2 or "not of type" in err2)
    invalid, _, err3 = validate_output("no json here", schema)
    assert not invalid and "not valid JSON" in err3
    assert validate_output("anything", None)[0] is True


def test_delegate_tool_batch_parallel_and_schema() -> None:
    calls = []

    def runner(goal: str, context: str = "", role: str = "", output_schema: dict | None = None):
        calls.append(goal)
        time.sleep(0.15)
        if "bad" in goal:
            return {"text": "not json", "error": ""}
        if output_schema:
            return {"text": '```json\n{"a": 1}\n```', "error": ""}
        return {"text": f"done:{goal}", "error": ""}

    tool = make_delegate_tool(runner)
    assert tool is not None
    schema = {"type": "object", "required": ["a"], "properties": {"a": {"type": "integer"}}}
    t0 = time.time()
    out = tool.invoke(
        {
            "tasks": [
                {"goal": "task one", "context": "ctx", "role": "dev"},
                {"goal": "task two", "output_schema": schema},
                {"goal": "task bad", "output_schema": schema},
            ],
            "max_concurrent": 3,
        }
    )
    elapsed = time.time() - t0
    assert elapsed < 0.4, f"tasks ran sequentially ({elapsed:.2f}s)"
    assert "2/3 task(s) succeeded" in out
    assert "done:task one" in out
    assert '"a": 1' in out and "(failed) task bad" in out
    assert "output_schema validation failed" in out
    assert set(calls) == {"task one", "task two", "task bad"}

    # legacy single-goal form
    single = tool.invoke({"goal": "solo", "context": "c", "role": "r"})
    assert "1/1 task(s) succeeded" in single and "done:solo" in single
    assert "provide" in tool.invoke({})
    assert "too many" in tool.invoke({"tasks": [{"goal": str(i)} for i in range(6)]})
    assert "empty goal" in tool.invoke({"tasks": [{"goal": "  "}]})
    assert "JSON Schema object" in tool.invoke({"goal": "x", "output_schema": "nope"})


def test_delegate_tool_respects_max_depth_and_runner_errors() -> None:
    assert make_delegate_tool(lambda **k: {"text": "", "error": ""}, depth=2, max_depth=2) is None

    def boom(**kwargs):
        raise RuntimeError("kaboom")

    tool = make_delegate_tool(boom)
    out = tool.invoke({"tasks": [{"goal": "a"}, {"goal": "b"}]})
    assert "0/2 task(s) succeeded" in out and "RuntimeError: kaboom" in out


def test_run_delegate_tasks_preserves_order() -> None:
    def runner(goal: str, **kwargs):
        time.sleep(0.05 if goal == "first" else 0.01)
        return {"text": goal, "error": ""}

    out = run_delegate_tasks(
        runner, [{"goal": "first"}, {"goal": "second"}, {"goal": "third"}], max_concurrent=3
    )
    assert [r["text"] for r in out] == ["first", "second", "third"]


def test_delegate_child_usage_reaches_the_parent_turn(tmp_path, monkeypatch) -> None:
    """Child tokens are folded into the parent turn's usage (no more under-reporting)."""
    from langchain_core.messages import AIMessage

    from agent3.core.substrate import DeepAgentsSubstrate

    seen: list[dict] = []

    class _Child:
        def invoke(self, payload, cfg=None):
            assert cfg["recursion_limit"] == 200  # not the old hard-coded 32
            return {
                "messages": [
                    AIMessage(
                        content="child done",
                        usage_metadata={
                            "input_tokens": 120,
                            "output_tokens": 30,
                            "total_tokens": 150,
                        },
                    )
                ]
            }

    sub = DeepAgentsSubstrate(model=object(), usage_sink=seen.append)
    monkeypatch.setattr(DeepAgentsSubstrate, "build", lambda self, ws, **kw: _Child())
    tool = sub._delegate_tool(tmp_path)
    out = tool.invoke({"goal": "count files"})
    assert "child done" in out
    assert seen == [
        {
            "prompt_tokens": 120,
            "completion_tokens": 30,
            "cache_read_tokens": 0,
            "total_tokens": 150,
        }
    ]

    monkeypatch.setenv("AGENT3_DELEGATE_RECURSION_LIMIT", "64")
    calls: list[int] = []

    class _Child2:
        def invoke(self, payload, cfg=None):
            calls.append(cfg["recursion_limit"])
            return {"messages": [AIMessage(content="ok")]}

    monkeypatch.setattr(DeepAgentsSubstrate, "build", lambda self, ws, **kw: _Child2())
    sub._delegate_tool(tmp_path).invoke({"goal": "x"})
    assert calls == [64]


def test_engine_folds_child_usage_into_the_turn(tmp_path, monkeypatch) -> None:
    from agent3.channels.gateway import Agent3Processor

    p = Agent3Processor(model="deepseek-flash", output_dir=tmp_path)
    p.engine._add_child_usage("s:k", {"prompt_tokens": 70, "completion_tokens": 5})
    turn_usage, total = p.engine._account_usage("s:k", [], 0, _NoReview())
    assert turn_usage["prompt_tokens"] == 70 and turn_usage["completion_tokens"] == 5
    assert total["total_tokens"] == 75
    # drained: the next turn does not get billed twice
    again, _ = p.engine._account_usage("s:k", [], 0, _NoReview())
    assert again["total_tokens"] == 0


class _NoReview:
    prompt_tokens = 0
    completion_tokens = 0
