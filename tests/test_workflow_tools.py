"""Deterministic staged workflows (cognition.DecisionProcess): transitions, persistence, wiring."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

from agent3.tools import workflow as W

pytest.importorskip("cognition")


def test_linear_workflow_advance_and_done(tmp_path: Path) -> None:
    ws = tmp_path / "ws"
    st = W.define_workflow(
        ws, "deploy", [{"id": "precheck", "desc": "checks"}, {"id": "apply"}, {"id": "verify"}]
    )
    assert (
        st["defined"]
        and st["current"] == "precheck"
        and st["next"] == [{"id": "apply", "desc": ""}]
    )
    st = W.advance_workflow(ws, "apply", note="checks passed")
    assert (
        st["current"] == "apply"
        and [x["id"] for x in st["next"]] == ["verify"]
        and st["done"] is False
    )
    assert st["history"][-1]["from"] == "precheck" and st["history"][-1]["to"] == "apply"
    st = W.advance_workflow(ws, "verify")
    assert st["done"] is True and st["next"] == []
    with pytest.raises(ValueError, match="already finished"):
        W.advance_workflow(ws, "verify")


def test_branching_and_illegal_skip(tmp_path: Path) -> None:
    ws = tmp_path / "ws"
    W.define_workflow(
        ws,
        "release",
        [
            {"id": "check", "next": ["ship"]},
            {"id": "ship", "next": ["verify", "rollback"]},
            {"id": "verify", "next": []},
            {"id": "rollback", "next": ["ship"]},
        ],
        start="check",
    )
    with pytest.raises(
        ValueError, match=r"illegal transition check -> verify; allowed next: \['ship'\]"
    ):
        W.advance_workflow(ws, "verify")
    assert W.status(ws)["current"] == "check"  # unchanged after a rejected transition
    W.advance_workflow(ws, "ship")
    W.advance_workflow(ws, "rollback")
    st = W.advance_workflow(ws, "ship")
    assert st["current"] == "ship" and {x["id"] for x in st["next"]} == {"verify", "rollback"}
    assert [h["to"] for h in st["history"]] == ["ship", "rollback", "ship"]


def test_define_validation_and_errors(tmp_path: Path) -> None:
    ws = tmp_path / "ws"
    assert W.status(ws) == {"defined": False}
    with pytest.raises(ValueError, match="no workflow defined"):
        W.advance_workflow(ws, "x")
    bad_cases = [
        [],
        [{"id": "a"}, {"id": "a"}],
        [{"id": "1bad"}],
        [{"desc": "no id"}],
        [{"id": "a", "next": ["zzz"]}],
        [{"id": "a", "next": ["a"]}],
        [{"id": "a", "next": "b"}],
    ]
    for stages in bad_cases:
        with pytest.raises(ValueError):
            W.define_workflow(ws, "x", stages)
    with pytest.raises(ValueError, match="start stage"):
        W.define_workflow(ws, "x", [{"id": "a"}], start="nope")
    W.define_workflow(ws, "x", [{"id": "a"}, {"id": "b"}], start="b")
    with pytest.raises(ValueError):
        W.advance_workflow(ws, "")
    # starts at b → terminal (last stage) → already finished
    with pytest.raises(ValueError, match="already finished"):
        W.advance_workflow(ws, "a")
    # redefining replaces and resets
    st = W.define_workflow(ws, "y", [{"id": "s1"}, {"id": "s2"}])
    assert st["name"] == "y" and st["current"] == "s1" and st["history"] == []


def test_workflow_summary_and_corrupt_file(tmp_path: Path) -> None:
    ws = tmp_path / "ws"
    assert W.workflow_summary(ws) == ""
    W.define_workflow(ws, "deploy", [{"id": "precheck"}, {"id": "apply"}])
    assert W.workflow_summary(ws) == "workflow 'deploy': stage precheck (next: apply)"
    W.advance_workflow(ws, "apply")
    assert "done at apply" in W.workflow_summary(ws)
    (ws / ".agent3" / "workflow.json").write_text("{bad", encoding="utf-8")
    assert W.workflow_summary(ws) == ""  # never breaks the turn
    with pytest.raises(ValueError, match="corrupt workflow file"):
        W.status(ws)


def test_tools_and_missing_dependency(tmp_path: Path) -> None:
    ws = tmp_path / "ws"
    tools = {t.name: t for t in W.make_workflow_tools(ws)}
    assert list(tools) == ["workflow_define", "workflow_advance", "workflow_status"]
    out = json.loads(
        tools["workflow_define"].invoke({"name": "d", "stages": [{"id": "a"}, {"id": "b"}]})
    )
    assert out["defined"] and out["current"] == "a"
    assert json.loads(tools["workflow_advance"].invoke({"to": "b"}))["done"] is True
    bad = json.loads(tools["workflow_advance"].invoke({"to": "a"}))
    assert "error" in bad
    assert json.loads(tools["workflow_status"].invoke({}))["current"] == "b"
    bad_def = json.loads(tools["workflow_define"].invoke({"name": "d", "stages": []}))
    assert bad_def["defined"] is False and "error" in bad_def
    monkeypatch = pytest.MonkeyPatch()
    monkeypatch.setitem(sys.modules, "cognition", None)
    try:
        assert W.make_workflow_tools(ws) == []
    finally:
        monkeypatch.undo()


def test_substrate_wires_tools_and_prompt_summary(tmp_path: Path, monkeypatch) -> None:
    from agent3.core import substrate as S

    ws = tmp_path / "ws"
    W.define_workflow(ws, "deploy", [{"id": "precheck"}, {"id": "apply"}])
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
        "worldgraph": False,
    }
    S.DeepAgentsSubstrate(**base).build(ws)
    names = [getattr(t, "name", "") for t in cap["tools"]]
    assert {"workflow_define", "workflow_advance", "workflow_status"} <= set(names)
    assert "workflow 'deploy': stage precheck" in (cap.get("world_context") or "")
    S.DeepAgentsSubstrate(**base, workflow=False).build(ws)
    assert "workflow_define" not in [getattr(t, "name", "") for t in cap["tools"]]
    assert cap.get("world_context") is None
