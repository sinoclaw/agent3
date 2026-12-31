"""Per-session world state (cognition.WorldGraph): read/upsert/relate/clear, persistence, errors, wiring."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from agent3.tools import worldgraph as W

pytest.importorskip("cognition")


def test_upsert_read_relate_roundtrip(tmp_path: Path) -> None:
    ws = tmp_path / "ws"
    out = W.upsert_entity(ws, "taskA", "task", {"order": 1, "note": "first"})
    assert out["ok"] is True and out["entity"] == {
        "name": "taskA",
        "kind": "task",
        "attrs": {"note": "first", "order": 1},
    }
    W.upsert_entity(ws, "taskB", "task", {"order": 2})
    rel = W.relate(ws, "taskA", "depends_on", "taskB")
    assert rel == {
        "ok": True,
        "relation": {"from": "taskA", "predicate": "depends_on", "to": "taskB"},
    }

    state = W.read_world(ws)
    assert state["counts"] == {"entities": 2, "relations": 1}
    assert {e["name"] for e in state["entities"]} == {"taskA", "taskB"}
    assert state["entities"][0]["attrs"] == {"note": "first", "order": 1}
    assert state["relations"] == [{"from": "taskA", "predicate": "depends_on", "to": "taskB"}]

    # filters
    assert [e["name"] for e in W.read_world(ws, kind="task")["entities"]] == ["taskA", "taskB"]
    assert W.read_world(ws, kind="nope")["entities"] == []
    one = W.read_world(ws, name="taskA")
    assert [e["name"] for e in one["entities"]] == ["taskA"] and len(one["relations"]) == 1
    assert W.read_world(ws, predicate="depends_on")["counts"]["relations"] == 1
    assert W.read_world(ws, predicate="other")["relations"] == []

    # persisted to the workspace file (survives rebuilds)
    raw = json.loads((ws / ".agent3" / "world.json").read_text(encoding="utf-8"))
    assert {e["name"] for e in raw["entities"]} == {"taskA", "taskB"}

    # replace keeps relations; attrs replaces the old object
    W.upsert_entity(ws, "taskA", "task", {"order": 9})
    after = W.read_world(ws)
    assert next(e for e in after["entities"] if e["name"] == "taskA")["attrs"] == {"order": 9}
    assert after["counts"]["relations"] == 1
    assert W.read_world(ws, name="taskB")["entities"][0]["attrs"] == {"order": 2}

    # second relation with a different predicate on the same pair
    W.relate(ws, "taskB", "blocks", "taskA")
    assert W.read_world(ws)["counts"]["relations"] == 2

    # clear
    assert W.clear_world(ws) == {"ok": True, "cleared": True}
    assert W.read_world(ws)["counts"] == {"entities": 0, "relations": 0}
    assert W.clear_world(ws)["ok"] is True


def test_validation_and_error_paths(tmp_path: Path) -> None:
    ws = tmp_path / "ws"
    W.upsert_entity(ws, "a")
    with pytest.raises(ValueError):
        W.upsert_entity(ws, "")
    with pytest.raises(ValueError):
        W.upsert_entity(ws, "x" * 121)
    with pytest.raises(ValueError):
        W.upsert_entity(ws, "b", attrs={"big": "x" * 3000})
    with pytest.raises(ValueError):
        W.upsert_entity(ws, "b", attrs=["not", "dict"])
    with pytest.raises(ValueError):
        W.relate(ws, "a", "depends_on", "missing")
    with pytest.raises(ValueError):
        W.relate(ws, "a", "has space", "a")
    with pytest.raises(ValueError):
        W.relate(ws, "a", "1bad", "a")
    # attrs JSON string input is accepted
    out = W.upsert_entity(ws, "b", attrs='{"k": "v"}')
    assert out["entity"]["attrs"] == {"k": "v"}
    # corrupt file raises (tools turn it into an error, never silently drop data)
    (ws / ".agent3" / "world.json").write_text("{bad", encoding="utf-8")
    with pytest.raises(ValueError):
        W.read_world(ws)
    with pytest.raises(ValueError):
        W.upsert_entity(ws, "c")


def test_limits(tmp_path: Path) -> None:
    ws = tmp_path / "ws"
    for i in range(W.MAX_ENTITIES):
        W.upsert_entity(ws, f"e{i}")
    with pytest.raises(ValueError):
        W.upsert_entity(ws, "overflow")
    # replacing an existing entity is still allowed at the limit
    assert W.upsert_entity(ws, "e0", attrs={"ok": True})["ok"] is True


def test_relation_limit(tmp_path: Path) -> None:
    ws = tmp_path / "ws"
    W.upsert_entity(ws, "a")
    W.upsert_entity(ws, "b")
    import agent3.tools.worldgraph as wg_mod

    old = wg_mod.MAX_RELATIONS
    wg_mod.MAX_RELATIONS = 1
    try:
        W.relate(ws, "a", "p", "b")
        with pytest.raises(ValueError):
            W.relate(ws, "a", "q", "b")
    finally:
        wg_mod.MAX_RELATIONS = old


def test_tools_and_missing_dependency(tmp_path: Path, monkeypatch) -> None:
    tools = {t.name: t for t in W.make_worldgraph_tools(tmp_path / "ws")}
    assert list(tools) == ["world_read", "world_upsert", "world_relate", "world_clear"]
    out = json.loads(tools["world_upsert"].invoke({"name": "x", "kind": "task", "attrs": {"a": 1}}))
    assert out["ok"] is True
    rel = json.loads(
        tools["world_relate"].invoke({"source": "x", "predicate": "rel", "target": "x"})
    )
    assert rel["ok"] is True
    assert json.loads(tools["world_read"].invoke({}))["counts"] == {"entities": 1, "relations": 1}
    bad = json.loads(
        tools["world_relate"].invoke({"source": "x", "predicate": "rel", "target": "nope"})
    )
    assert bad["ok"] is False and "unknown entity" in bad["error"]
    err = json.loads(tools["world_upsert"].invoke({"name": ""}))
    assert err["ok"] is False
    assert json.loads(tools["world_clear"].invoke({}))["ok"] is True

    monkeypatch.setitem(__import__("sys").modules, "cognition", None)
    assert W.make_worldgraph_tools(tmp_path / "ws2") == []


def test_substrate_includes_and_can_disable_worldgraph(tmp_path: Path, monkeypatch) -> None:
    from agent3.core import substrate as S

    cap: dict = {}
    monkeypatch.setattr(S, "build_agent", lambda **kw: cap.update(kw) or "A")
    base = {
        "model": "x",
        "security": "off",
        "web": False,
        "browser": False,
        "vision": False,
        "tts": False,
        "imagegen": False,
        "a2a_client": False,
        "mcp_servers": False,
        "cognition": False,
    }
    S.DeepAgentsSubstrate(**base).build(tmp_path / "ws")
    names = [getattr(t, "name", "") for t in cap["tools"]]
    assert {"world_read", "world_upsert", "world_relate", "world_clear"} <= set(names)
    S.DeepAgentsSubstrate(**base, worldgraph=False).build(tmp_path / "ws2")
    assert "world_read" not in [getattr(t, "name", "") for t in cap["tools"]]


def test_world_summary_and_prompt_injection(tmp_path: Path, monkeypatch) -> None:
    from agent3.core import substrate as S

    ws = tmp_path / "ws"
    assert W.world_summary(ws) == ""
    W.upsert_entity(ws, "A", "task", {"step": 1})
    W.upsert_entity(ws, "B", "task")
    W.relate(ws, "A", "depends_on", "B")
    summary = W.world_summary(ws)
    assert "entities:" in summary and "A(task)" in summary and '{"step": 1}' in summary
    assert "relations: A -depends_on-> B" in summary
    truncated = W.world_summary(ws, max_chars=20)
    assert "…(+2 entities, 1 relations)" in truncated
    # corrupt state never breaks the turn
    (ws / ".agent3" / "world.json").write_text("{bad", encoding="utf-8")
    assert W.world_summary(ws) == ""

    prompt = S.build_system_prompt(
        tmp_path, tools=None, memory_context="M", world_context="entities: X"
    )
    assert "## Recalled long-term memory (Hindsight)" in prompt
    assert "## Session working state (world graph)" in prompt and "entities: X" in prompt
    assert "## Session working state (world graph)" not in S.build_system_prompt(
        tmp_path, world_context=None
    )

    # substrate.build computes world_context from the workspace file and can be disabled
    ws2 = tmp_path / "ws2"
    W.upsert_entity(ws2, "Z", "constraint")
    cap: dict = {}
    monkeypatch.setattr(S, "build_agent", lambda **kw: cap.update(kw) or "A")
    base = {
        "model": "x",
        "security": "off",
        "web": False,
        "browser": False,
        "vision": False,
        "tts": False,
        "imagegen": False,
        "a2a_client": False,
        "mcp_servers": False,
        "cognition": False,
    }
    S.DeepAgentsSubstrate(**base).build(ws2)
    assert "Z(constraint)" in (cap.get("world_context") or "")
    monkeypatch.setenv("AGENT3_WORLD_CONTEXT", "0")
    S.DeepAgentsSubstrate(**base).build(ws2)
    assert cap.get("world_context") is None
    monkeypatch.delenv("AGENT3_WORLD_CONTEXT")
    S.DeepAgentsSubstrate(**base, worldgraph=False).build(ws2)
    assert cap.get("world_context") is None


def test_parallel_world_writes_are_serialized(tmp_path: Path) -> None:
    """Parallel tool calls in one model step run in threads: no lost updates / corrupt JSON."""
    from concurrent.futures import ThreadPoolExecutor

    ws = tmp_path / "ws"
    W.upsert_entity(ws, "hub", "hub")

    def add(i: int) -> dict:
        return W.upsert_entity(ws, f"n{i}", "task", {"i": i})

    with ThreadPoolExecutor(max_workers=8) as ex:
        results = list(ex.map(add, range(12)))
    assert all(r["ok"] for r in results)
    state = W.read_world(ws)
    assert state["counts"]["entities"] == 13
    assert len({e["name"] for e in state["entities"]}) == 13

    def link(i: int) -> dict:
        return W.relate(ws, f"n{i}", "depends_on", "hub")

    with ThreadPoolExecutor(max_workers=8) as ex:
        rels = list(ex.map(link, range(12)))
    assert all(r["ok"] for r in rels)
    assert W.read_world(ws)["counts"]["relations"] == 12


def test_atomic_write_json_is_safe_under_concurrency(tmp_path: Path) -> None:
    from concurrent.futures import ThreadPoolExecutor

    from agent3.infra import store

    target = tmp_path / "state.json"

    def write(i: int) -> None:
        store.atomic_write_json(target, {"writer": i, "pad": "x" * (i * 10)})

    with ThreadPoolExecutor(max_workers=12) as ex:
        list(ex.map(write, range(40)))
    doc = json.loads(target.read_text(encoding="utf-8"))
    assert 0 <= doc["writer"] < 40 and doc["pad"] == "x" * (doc["writer"] * 10)
    assert not [p.name for p in tmp_path.iterdir() if ".tmp" in p.name]
