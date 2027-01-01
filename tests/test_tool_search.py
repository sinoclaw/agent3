"""Deferred tool loading: tool_search / call_tool (dispatch) and its substrate wiring."""

from __future__ import annotations

import json
from pathlib import Path

from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessage
from langchain_core.outputs import ChatGeneration, ChatResult
from langchain_core.tools import tool
from langchain_core.utils.function_calling import convert_to_openai_tool

from agent3.core import substrate as S
from agent3.core import tool_search as TS


@tool
def browser_open(x: str) -> str:
    """fake browser tool"""
    return x


@tool
def custom_thing(x: str) -> str:
    """an extra tool nobody classified"""
    return x


def test_deferred_names_classification() -> None:
    names = [
        "web_search",
        "clarify",
        "memory_recall",
        "todo_write",
        "session_search",
        "request_restart",
        "browser_navigate",
        "cognition_plan_tasks",
        "workflow_define",
        "world_read",
        "a2a_call",
        "mcp_docs_search",
        "kanban_add",
        "cron_list",
        "process_start",
        "text_to_speech",
        "generate_image",
        "computer_use",
        "custom_thing",
    ]
    tools = [type("T", (), {"name": n})() for n in names]
    deferred = TS.deferred_names(tools)
    assert "web_search" not in deferred and "clarify" not in deferred  # always-on stay bound
    assert "custom_thing" not in deferred  # unclassified tools are never hidden
    assert {"browser_navigate", "world_read", "mcp_docs_search", "kanban_add"} <= set(deferred)
    assert {"text_to_speech", "computer_use", "process_start", "cron_list"} <= set(deferred)
    assert deferred == sorted(deferred) and len(deferred) == len(set(deferred))


def test_enabled_flag_and_note(monkeypatch) -> None:
    monkeypatch.delenv(TS.ENV_FLAG, raising=False)
    assert TS.enabled() is True
    for raw, want in (("0", False), ("off", False), ("no", False), ("false", False), ("1", True)):
        monkeypatch.setenv(TS.ENV_FLAG, raw)
        assert TS.enabled() is want
    assert TS.tool_search_note([]) == ""
    note = TS.tool_search_note(["browser_navigate", "kanban_add"])
    assert "tool_search" in note and "call_tool" in note and "kanban_add" in note


def test_middleware_construction() -> None:
    assert TS.make_tool_search_middleware([]) is None
    mw = TS.make_tool_search_middleware(["browser_navigate", "browser_navigate", "kanban_add"])
    assert mw is not None and mw.name == "ToolSearchMiddleware"
    assert mw.loading == "dispatch" and mw._static_names == {"browser_navigate", "kanban_add"}


class _CaptureModel(BaseChatModel):
    """Records the schemas bound for the last model call, then answers immediately."""

    seen: list = []

    @property
    def _llm_type(self) -> str:
        return "capture"

    def bind_tools(self, tools, **kwargs):
        self.seen = [convert_to_openai_tool(t) if not isinstance(t, dict) else t for t in tools]
        return self

    def _generate(self, messages, stop=None, run_manager=None, **kwargs):
        return ChatResult(generations=[ChatGeneration(message=AIMessage(content="ok"))])


class _ScriptedSearchModel(BaseChatModel):
    """tool_search → call_tool(process_list) → final answer."""

    @property
    def _llm_type(self) -> str:
        return "scripted"

    def bind_tools(self, tools, **kwargs):
        return self

    def _generate(self, messages, stop=None, run_manager=None, **kwargs):
        tool_msgs = [m for m in messages if getattr(m, "type", "") == "tool"]
        if not tool_msgs:
            msg = AIMessage(
                content="",
                tool_calls=[
                    {"name": "tool_search", "args": {"query": "background processes"}, "id": "c1"}
                ],
            )
        elif len(tool_msgs) == 1:
            msg = AIMessage(
                content="",
                tool_calls=[
                    {
                        "name": "call_tool",
                        "args": {"name": "process_list", "arguments": {}},
                        "id": "c2",
                    }
                ],
            )
        else:
            msg = AIMessage(content="done: " + str(tool_msgs[-1].content)[:80])
        return ChatResult(generations=[ChatGeneration(message=msg)])


def _bound_tools(tmp_path: Path, monkeypatch, **kw) -> tuple[list[dict], object]:
    import shutil

    ws = tmp_path / "ws"
    (ws / "plugin").mkdir(parents=True, exist_ok=True)
    shutil.copy(
        Path(__file__).resolve().parents[1] / "self" / "plugin" / "browser.py",
        ws / "plugin" / "browser.py",
    )
    model = _CaptureModel()
    sub = S.DeepAgentsSubstrate(model=model, memory_bank=None, **kw)
    sub.build(ws).invoke({"messages": [{"role": "user", "content": "hi"}]}, {"recursion_limit": 20})
    return model.seen, sub


def test_deferred_tools_are_hidden_from_the_model(tmp_path: Path, monkeypatch) -> None:
    on, sub_on = _bound_tools(tmp_path, monkeypatch, tool_search=True)
    names_on = {(t.get("function") or {}).get("name") for t in on}
    assert {"tool_search", "call_tool", "web_search", "clarify", "read_file"} <= names_on
    assert not (
        {"browser_navigate", "text_to_speech", "cognition_plan_tasks", "process_start"} & names_on
    )
    # the substrate remembers what it hid (diagnostics / doctor)
    assert "browser_navigate" in sub_on.last_deferred_tools
    assert "web_search" not in sub_on.last_deferred_tools

    off, _ = _bound_tools(tmp_path, monkeypatch, tool_search=False)
    names_off = {(t.get("function") or {}).get("name") for t in off}
    assert {"browser_navigate", "process_start", "cognition_plan_tasks"} <= names_off
    assert "tool_search" not in names_off
    # the point of the feature: fewer bound schemas
    assert len(json.dumps(on, ensure_ascii=False)) < len(json.dumps(off, ensure_ascii=False))


def test_system_prompt_advertises_hidden_tools(tmp_path: Path) -> None:
    prompt = S.build_system_prompt(tmp_path, tools=[browser_open], deferred_tools=["browser_open"])
    assert "On-demand tools" in prompt and "browser_open" in prompt and "call_tool" in prompt
    assert "On-demand tools" not in S.build_system_prompt(tmp_path, tools=[browser_open])


def test_dispatch_runs_the_real_tool_through_security(tmp_path: Path, monkeypatch) -> None:
    # isolate the process registry: a machine that has run agent3 has entries in
    # ~/.agent3/processes.json and process_list would not report "no processes"
    monkeypatch.setenv("AGENT3_PROCESS_FILE", str(tmp_path / "processes.json"))
    ws = tmp_path / "ws"
    sub = S.DeepAgentsSubstrate(model=_ScriptedSearchModel(), memory_bank=None, tool_search=True)
    result = sub.build(ws).invoke(
        {"messages": [{"role": "user", "content": "hi"}]}, {"recursion_limit": 20}
    )
    contents = [str(getattr(m, "content", "")) for m in result["messages"]]
    assert any("Found tools" in c and "process_list" in c for c in contents)  # search result
    assert any("no processes started yet" in c for c in contents)  # dispatched tool ran
    assert str(result["messages"][-1].content).startswith("done: ")  # back to the model
    # the security policy saw the real tool name, never `call_tool`
    seen = [e["tool"] for e in sub.last_policy.events]
    assert "process_list" in seen and "call_tool" not in seen
