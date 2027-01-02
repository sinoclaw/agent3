"""DeepAgentsSubstrate build / run / execute paths with a fake build_agent."""

from __future__ import annotations

from pathlib import Path

from langchain_core.messages import AIMessage, HumanMessage
from langchain_core.tools import tool

from agent3.core import substrate as S


@tool
def extra_tool(x: str) -> str:
    """extra tool"""
    return x


class _FakeAgent:
    def __init__(self, answer: str = "ans") -> None:
        self.answer = answer
        self.invokes: list[dict] = []

    def invoke(self, payload, cfg=None):
        self.invokes.append(payload)
        return {
            "messages": [
                *list(payload["messages"]),
                AIMessage(
                    content=self.answer,
                    usage_metadata={"input_tokens": 4, "output_tokens": 2, "total_tokens": 6},
                ),
            ]
        }


def _patch_build(monkeypatch, captured: dict | None = None, agent: object | None = None):
    fake = agent or _FakeAgent()

    def fake_build_agent(**kw):
        if captured is not None:
            captured.update(kw)
        return fake

    monkeypatch.setattr(S, "build_agent", fake_build_agent)
    return fake


def test_build_tool_groups_middleware_and_policies(tmp_path: Path, monkeypatch) -> None:
    cap: dict = {}
    _patch_build(monkeypatch, cap)
    ws = tmp_path / "ws"
    sub = S.DeepAgentsSubstrate(
        model=object(),
        security="standard",
        allow_paths=[tmp_path],
        approver=lambda *a: True,
    )
    assert sub.build(ws, memory_context="MEM", extra_tools=[extra_tool]) is not None
    names = {getattr(t, "name", "") for t in cap["tools"]}
    assert {
        "web_search",
        "web_extract",
        "browser_navigate",
        "vision_analyze",
        "text_to_speech",
        "generate_image",
        "transcribe_audio",
        "generate_video",
        "a2a_peers",
        "a2a_call",
        "cognition_plan_tasks",
        "cognition_graph_search",
        "extra_tool",
    } <= names
    assert cap["memory_context"] == "MEM" and cap["workspace"] == ws
    assert cap["checkpointer"] is None  # no checkpoint path configured
    # trace (outermost) + security + turn budget + loop guard + workspace hooks + tool search
    assert len(cap["middleware"]) == 9 and sub.last_policy.mode == "standard"
    assert type(cap["middleware"][0]).__name__ == "TraceMiddleware"
    assert type(cap["middleware"][-2]).__name__ == "PathAliasMiddleware"  # innermost before search
    assert cap["middleware"][-1].name == "ToolSearchMiddleware"  # deferred tool loading
    assert sub.last_budget is not None and sub.last_budget.max_turns >= 1
    assert sub.last_guard is not None and sub.last_guard.max_repeat >= 0
    # local mode now uses a cancellable LocalShellBackend (killable on gateway shutdown)
    assert cap["backend"] is not None

    cap2: dict = {}
    _patch_build(monkeypatch, cap2)
    strict = S.DeepAgentsSubstrate(
        model=object(),
        security="strict",
        web=False,
        browser=False,
        vision=False,
        tts=False,
        imagegen=False,
        stt=False,
        video=False,
        a2a_client=False,
        mcp_servers=False,
        cognition=False,
        worldgraph=False,
        workflow=False,
    )
    strict.build(ws)
    assert strict.last_policy.mode == "strict" and cap2["backend"] is not None
    # no optional feature enabled → only always-on workspace/context tools
    # (workspace families now arrive via builtin plugins, so order is plugin order)
    names2 = [getattr(t, "name", "") for t in cap2["tools"]]
    expected2 = {
        "todo_write",
        "todo_read",
        "process_start",
        "process_list",
        "process_output",
        "process_send",
        "process_wait",
        "process_kill",
        "clarify",
        "kanban_add",
        "kanban_list",
        "kanban_show",
        "kanban_update",
        "kanban_comment",
        "patch",
        "delegate_task",
        "read_document",
        "youtube_transcript",
        "lsp_definition",
        "lsp_references",
        "lsp_symbols",
        "lsp_diagnostics",
        "repo_map",
    }
    assert set(names2) == expected2 and len(names2) == len(expected2)

    cap3: dict = {}
    _patch_build(monkeypatch, cap3)
    off = S.DeepAgentsSubstrate(
        model=object(),
        security="off",
        web=False,
        browser=False,
        vision=False,
        tts=False,
        imagegen=False,
        stt=False,
        video=False,
        a2a_client=False,
        mcp_servers=False,
        cognition=False,
        worldgraph=False,
        workflow=False,
    )
    off.build(ws)
    # security off → no security middleware, but trace + turn budget + hooks are always there
    # (+ the tool search middleware, since process_* is a deferred family)
    assert off.last_policy is None and len(cap3["middleware"]) == 8 and off.last_budget is not None


def test_build_memory_bank_and_bad_mcp_config(tmp_path: Path, monkeypatch, caplog) -> None:
    import agent3.tools.memory as mem

    cap: dict = {}
    _patch_build(monkeypatch, cap)
    monkeypatch.setattr(
        mem, "ensure_bank", lambda bank_id: (_ for _ in ()).throw(RuntimeError("no hindsight"))
    )
    monkeypatch.setattr(mem, "make_memory_tools", lambda bank_id=None, **kw: [extra_tool])
    bad = tmp_path / "bad_mcp.json"
    bad.write_text("{oops", encoding="utf-8")
    monkeypatch.setenv("AGENT3_MCP_CONFIG", str(bad))
    sub = S.DeepAgentsSubstrate(
        model=object(),
        memory_bank="bank1",
        security="off",
        web=False,
        browser=False,
        vision=False,
        tts=False,
        imagegen=False,
        stt=False,
        video=False,
        a2a_client=False,
        mcp_servers=True,
        cognition=False,
        worldgraph=False,
        workflow=False,
    )
    with caplog.at_level("WARNING"):
        sub.build(tmp_path / "ws")
    names = [getattr(t, "name", "") for t in cap["tools"]]
    expected = {
        "extra_tool",
        "todo_write",
        "todo_read",
        "process_start",
        "process_list",
        "process_output",
        "process_send",
        "process_wait",
        "process_kill",
        "clarify",
        "kanban_add",
        "kanban_list",
        "kanban_show",
        "kanban_update",
        "kanban_comment",
        "execute_code",
        "patch",
        "delegate_task",
        "read_document",
        "youtube_transcript",
        "lsp_definition",
        "lsp_references",
        "lsp_symbols",
        "lsp_diagnostics",
        "repo_map",
    }
    assert set(names) == expected and len(names) == len(expected)
    assert "mcp tools unavailable" in caplog.text


def test_run_agent_usage_memory_prefetch_and_autosave(tmp_path: Path, monkeypatch) -> None:
    import agent3.tools.memory as mem

    _patch_build(monkeypatch)
    calls: dict = {}
    monkeypatch.setattr(
        mem,
        "recall_text",
        lambda q, bank_id=None, max_tokens=768: calls.setdefault("recall", q) and "ctx for " + q,
    )
    monkeypatch.setattr(
        mem, "retain_text", lambda text, bank_id=None: calls.setdefault("retain", text)
    )
    sub = S.DeepAgentsSubstrate(
        model=object(),
        memory_bank="bank1",
        memory_autosave=True,
        security="off",
        web=False,
        browser=False,
        vision=False,
        tts=False,
        imagegen=False,
        stt=False,
        video=False,
        a2a_client=False,
        mcp_servers=False,
    )
    msgs = sub.run_agent(tmp_path / "ws", "hello world")
    assert msgs[-1].content == "ans"
    assert sub.last_usage == {
        "prompt_tokens": 4,
        "completion_tokens": 2,
        "cache_read_tokens": 0,
        "total_tokens": 6,
    }
    assert calls["recall"] == "hello world" and "Answer: ans" in calls["retain"]

    # failing recall / retain are swallowed
    monkeypatch.setattr(
        mem, "recall_text", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("x"))
    )
    monkeypatch.setattr(
        mem, "retain_text", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("y"))
    )
    assert sub.run_agent(tmp_path / "ws2", "again")[-1].content == "ans"


def test_run_messages_passes_history(tmp_path: Path, monkeypatch) -> None:
    cap: dict = {}
    fake = _patch_build(monkeypatch, cap)
    sub = S.DeepAgentsSubstrate(
        model=object(),
        security="off",
        web=False,
        browser=False,
        vision=False,
        tts=False,
        imagegen=False,
        stt=False,
        video=False,
        a2a_client=False,
        mcp_servers=False,
    )
    history = [
        {"role": "user", "content": "q1"},
        {"role": "assistant", "content": "a1"},
        {"role": "user", "content": "q2"},
    ]
    out = sub.run_messages(tmp_path / "ws", history, memory_context="MC")
    assert cap["memory_context"] == "MC" and fake.invokes[-1]["messages"] == history
    assert out[-1].content == "ans" and sub.last_usage["total_tokens"] == 6


def test_execute_and_read_trajectory(tmp_path: Path, monkeypatch) -> None:
    from harness2.substrate.base import Install

    sub = S.DeepAgentsSubstrate(
        model=object(),
        security="off",
        web=False,
        browser=False,
        vision=False,
        tts=False,
        imagegen=False,
        stt=False,
        video=False,
        a2a_client=False,
        mcp_servers=False,
    )
    monkeypatch.setattr(sub, "run_agent", lambda ws, prompt, timeout=600: [AIMessage(content="42")])
    staging = tmp_path / "staging"
    (staging / "scripts").mkdir(parents=True)
    (staging / "scripts" / "summarize.py").write_text("print(1)", encoding="utf-8")
    task_dir = tmp_path / "taskfiles"
    task_dir.mkdir()
    (task_dir / "ledger.csv").write_text("amount\n1\n", encoding="utf-8")
    install = Install(
        staging_dir=staging,
        fingerprint="fp",
        extras={"runs_root": str(tmp_path / "runs"), "task_dir": str(task_dir), "prompt": "do it"},
    )
    outs = sub.execute("task-ref", install, ["r1", "r2"])
    assert [p.name for p in outs] == ["r1", "r2"]
    r1 = outs[0]
    assert (r1 / "answer.txt").read_text(encoding="utf-8") == "42"
    assert (r1 / "workspace" / "scripts" / "summarize.py").is_file()
    assert (r1 / "workspace" / "ledger.csv").is_file()
    assert "task" in (r1 / "meta.json").read_text(encoding="utf-8") and "r1" in (
        r1 / "meta.json"
    ).read_text(encoding="utf-8")
    assert (r1 / "trajectory.md").is_file()

    # no task_dir
    install2 = Install(
        staging_dir=staging,
        fingerprint="fp",
        extras={"runs_root": str(tmp_path / "runs2"), "prompt": "p"},
    )
    out2 = sub.execute("t", install2, ["x1"])
    assert (out2[0] / "answer.txt").read_text(encoding="utf-8") == "42"

    # read_trajectory accepts file or dir
    tr = tmp_path / "tr.md"
    tr.write_text("abcdef", encoding="utf-8")
    assert sub.read_trajectory(tr, max_chars=3) == "abc"
    d = tmp_path / "d"
    d.mkdir()
    (d / "trajectory.md").write_text("hello", encoding="utf-8")
    assert sub.read_trajectory(d) == "hello"


class _BudgetAgent:
    """Streams two states, then dies like a recursion-limit hit."""

    def __init__(self) -> None:
        self.configs: list[dict] = []

    def stream(self, payload, cfg=None, stream_mode=None):
        self.configs.append({"cfg": cfg, "stream_mode": stream_mode})
        user = HumanMessage(content="go")
        yield {"messages": [user]}
        yield {
            "messages": [
                user,
                AIMessage(
                    content="step1",
                    usage_metadata={"input_tokens": 6, "output_tokens": 1, "total_tokens": 7},
                ),
            ]
        }
        from langgraph.errors import GraphRecursionError

        raise GraphRecursionError("Recursion limit of 64 reached")


def test_run_agent_keeps_partial_messages_when_step_budget_runs_out(
    tmp_path: Path, monkeypatch
) -> None:
    agent = _BudgetAgent()
    _patch_build(monkeypatch, agent=agent)
    sub = S.DeepAgentsSubstrate(model=object())
    msgs = sub.run_agent(tmp_path, "go", recursion_limit=8)
    # the partial state is kept instead of an empty list
    assert [m.content for m in msgs][-1] == "step1"
    assert sub.last_error.startswith("GraphRecursionError")
    assert sub.last_usage == {
        "prompt_tokens": 6,
        "completion_tokens": 1,
        "cache_read_tokens": 0,
        "total_tokens": 7,
    }
    assert agent.configs[0]["cfg"] == {"recursion_limit": 8}
    assert agent.configs[0]["stream_mode"] == "values"

    # a clean run leaves no error behind (and reuses the same code path)
    class _Clean(_BudgetAgent):
        def stream(self, payload, cfg=None, stream_mode=None):
            yield {"messages": [HumanMessage(content="go"), AIMessage(content="done")]}

    _patch_build(monkeypatch, agent=_Clean())
    assert [m.content for m in sub.run_agent(tmp_path, "go")] == ["go", "done"]
    assert sub.last_error == ""


def test_stream_messages_falls_back_to_invoke() -> None:
    class _OnlyInvoke:
        def invoke(self, payload, cfg=None):
            return {"messages": [AIMessage(content="plain")]}

    msgs, err = S._stream_messages(_OnlyInvoke(), {"messages": []}, {"recursion_limit": 4})
    assert [m.content for m in msgs] == ["plain"] and err == ""
