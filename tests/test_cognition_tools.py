"""Deterministic cognition tools: dependency planner + graph search, error paths, wiring."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

from agent3.tools import cognition as C

pytest.importorskip("cognition")


def test_plan_tasks_orders_and_cycle() -> None:
    out = C.plan_tasks(
        [{"id": "A", "deps": []}, {"id": "B", "deps": ["A"]}, {"id": "C", "deps": ["A", "B"]}]
    )
    assert out["found"] is True and out["cost"] == 3 and set(out["plan"]) == {"A", "B", "C"}
    assert out["plan"].index("A") < out["plan"].index("B") < out["plan"].index("C")
    cyc = C.plan_tasks([{"id": "A", "deps": ["B"]}, {"id": "B", "deps": ["A"]}])
    assert cyc["found"] is False and "cycle" in cyc["reason"]
    # string JSON + single-dep string are accepted
    assert C.plan_tasks('[{"id":"A"},{"id":"B","deps":"A"}]')["plan"] == ["A", "B"]


def test_plan_tasks_validation_and_budget() -> None:
    for bad in (
        [{"id": "A", "deps": ["B"]}],
        [{"id": "A", "deps": ["A"]}],
        [{"id": "A"}, {"id": "A"}],
        [{"deps": []}],
        "nope",
    ):
        with pytest.raises(ValueError):
            C.plan_tasks(bad)
    chain = [{"id": f"T{i}", "deps": [f"T{i - 1}"] if i else []} for i in range(6)]
    out = C.plan_tasks(chain, max_steps=1)
    assert out["found"] is False and "budget" in out["reason"]


def test_graph_search_strategies_and_errors() -> None:
    edges = [["S", "A", 1], ["A", "G", 4], ["S", "B", 2], ["B", "G", 2]]
    ucs = C.graph_search(edges, "S", "G")
    assert ucs == {"found": True, "cost": 4.0, "plan": ["B", "G"]}
    astar = C.graph_search(
        edges, "S", "G", strategy="astar", heuristic={"S": 3, "A": 4, "B": 2, "G": 0}
    )
    assert astar["plan"] == ["B", "G"] and astar["cost"] == 4.0
    bfs = C.graph_search(edges, "S", "G", strategy="bfs")
    assert bfs["found"] is True and bfs["plan"] == ["A", "G"]  # BFS takes the first-discovered path
    dfs = C.graph_search(edges, "S", "G", strategy="dfs")
    assert dfs["found"] is True
    assert C.graph_search(edges, "S", "S")["plan"] == []
    unreachable = C.graph_search([["A", "B", 1]], "A", "Z")
    assert unreachable["found"] is False and "unreachable" in unreachable["reason"]
    for bad_call in (
        lambda: C.graph_search(edges, "nope", "G"),
        lambda: C.graph_search(edges, "S", "G", strategy="astar"),
        lambda: C.graph_search(edges, "S", "G", strategy="weird"),
        lambda: C.graph_search([["only-one"]], "S", "G"),
        lambda: C.graph_search("not-list", "S", "G"),
    ):
        with pytest.raises(ValueError):
            bad_call()
    assert C.graph_search(edges, "S", "G", max_steps=1)["found"] is False


def test_graph_search_json_strings() -> None:
    out = C.graph_search(json.dumps([["a", "b", 0.5]]), "a", "b")
    assert out["found"] is True and out["cost"] == 0.5


def test_make_cognition_tools_and_invoke() -> None:
    tools = C.make_cognition_tools()
    assert [t.name for t in tools] == [
        "cognition_plan_tasks",
        "cognition_graph_search",
        "cognition_classify",
        "cognition_extract",
    ]
    plan_tool, graph_tool = tools[0], tools[1]
    res = json.loads(plan_tool.invoke({"tasks": [{"id": "A"}, {"id": "B", "deps": ["A"]}]}))
    assert res == {"found": True, "cost": 2, "plan": ["A", "B"]}
    err = json.loads(plan_tool.invoke({"tasks": [{"id": "A", "deps": ["Z"]}]}))
    assert err["found"] is False and "unknown" in err["error"]
    g = json.loads(graph_tool.invoke({"edges": [["a", "b", 1]], "start": "a", "goal": "b"}))
    assert g["found"] is True
    bad = json.loads(graph_tool.invoke({"edges": [], "start": "a", "goal": "b"}))
    assert bad["found"] is False and "unknown start" in bad["error"]


def test_make_cognition_tools_missing_dependency(monkeypatch) -> None:
    monkeypatch.setitem(sys.modules, "cognition", None)
    assert C.make_cognition_tools() == []


def test_substrate_includes_and_can_disable_cognition(tmp_path: Path, monkeypatch) -> None:
    from agent3.core import substrate as S

    cap: dict = {}
    monkeypatch.setattr(S, "build_agent", lambda **kw: cap.update(kw) or "A")  # noqa: ANN003, ANN202
    base = dict(
        model="x",
        security="off",
        web=False,
        browser=False,
        vision=False,
        tts=False,
        imagegen=False,
        a2a_client=False,
        mcp_servers=False,
    )
    S.DeepAgentsSubstrate(**base).build(tmp_path / "ws")
    names = [getattr(t, "name", "") for t in cap["tools"]]
    assert "cognition_plan_tasks" in names and "cognition_graph_search" in names
    S.DeepAgentsSubstrate(**base, cognition=False).build(tmp_path / "ws2")
    names2 = [getattr(t, "name", "") for t in cap["tools"]]
    assert "cognition_plan_tasks" not in names2


def test_classify_and_extract_with_test_model() -> None:
    from pydantic_ai.models.test import TestModel

    out = C.classify(
        "please cancel it",
        ["book", "cancel"],
        "reservation desk",
        num_trials=2,
        llm=TestModel(custom_output_args={"value": "cancel"}),
    )
    assert out == {"label": "cancel", "confidence": 1.0}
    none_out = C.classify(
        "hmm", ["book"], "desk", num_trials=1, llm=TestModel(custom_output_args={"value": None})
    )
    assert none_out["label"] is None
    for bad in ([], ["a", "a"], ["", "  "]):
        with pytest.raises(ValueError):
            C.classify("x", bad)

    schema = {
        "type": "object",
        "properties": {
            "party_size": {"type": "integer", "description": "number of guests"},
            "time": {"type": "string"},
        },
        "required": ["party_size", "time"],
    }
    ext = C.extract(
        "table for 2 at 6:30pm",
        schema,
        "booking",
        llm=TestModel(custom_output_args={"party_size": 2, "time": "18:30"}),
    )
    assert ext == {"party_size": 2, "time": "18:30"}
    # schema as a JSON string is accepted too
    assert C.extract(
        "x", json.dumps(schema), llm=TestModel(custom_output_args={"party_size": 1, "time": "9"})
    )
    with pytest.raises(ValueError):
        C.extract("x", {"type": "string"})
    with pytest.raises(ValueError):
        C.extract("x", {"type": "object", "properties": {}})


def test_model_from_schema_nested_and_optional() -> None:
    nested = {
        "type": "object",
        "properties": {
            "who": {
                "type": "object",
                "properties": {"name": {"type": "string"}},
                "required": ["name"],
            },
            "ids": {
                "type": "array",
                "items": {"type": "object", "properties": {"id": {"type": "integer"}}},
            },
            "tags": {"type": "array"},
            "flag": {"type": "boolean"},
            "score": {"type": "number"},
            "weird": {},
        },
        "required": ["who"],
    }
    model = C._model_from_schema("T", nested)
    fields = model.model_fields
    assert set(fields) == {"who", "ids", "tags", "flag", "score", "weird"}
    assert fields["flag"].annotation is bool and fields["score"].annotation is float
    assert fields["weird"].annotation is str


def test_tool_error_paths_do_not_call_model() -> None:
    tools = {t.name: t for t in C.make_cognition_tools()}
    out = json.loads(tools["cognition_classify"].invoke({"text": "x", "labels": []}))
    assert out["label"] is None and "error" in out
    out2 = json.loads(
        tools["cognition_extract"].invoke({"text": "x", "json_schema": {"type": "string"}})
    )
    assert "error" in out2
