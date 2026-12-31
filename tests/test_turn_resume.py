"""Cross-process turn resume: graph-state checkpoints survive a crashed turn.

A crash is simulated the honest way — the model raises inside the invoke and nothing
catches it, so the ``finally`` blocks that normally clean up never run (that is what
``kill -9`` looks like to the next boot).
"""

from __future__ import annotations

import asyncio
import time
from pathlib import Path
from typing import Any

from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessage
from langchain_core.outputs import ChatGeneration, ChatResult
from langchain_core.tools import tool

from agent3.core import turn_engine as te
from agent3.infra import checkpoint, obs, store


class _FakeModel(BaseChatModel):
    """Calls ``record`` once, then either raises (crash) or answers."""

    fail_after_tool: bool = False
    calls: list[str] = []  # type: ignore[assignment]  # pydantic v2 needs a default below

    model_config = {"arbitrary_types_allowed": True}

    @property
    def _llm_type(self) -> str:
        return "agent3-test-fake"

    def bind_tools(self, tools: Any, **kwargs: Any) -> Any:
        return self

    def _generate(self, messages: Any, stop: Any = None, run_manager: Any = None, **kwargs: Any):
        tool_msgs = [m for m in messages if getattr(m, "type", "") == "tool"]
        if not tool_msgs:
            msg = AIMessage(
                content="",
                tool_calls=[{"name": "record", "args": {"note": "step1"}, "id": "call_1"}],
            )
        elif self.fail_after_tool:
            raise RuntimeError("process died mid-turn")
        else:
            msg = AIMessage(content="final answer: done")
        return ChatResult(generations=[ChatGeneration(message=msg)])


def _make_substrate(engine: te.TurnEngine, key: str, *, fail: bool) -> Any:
    """Minimal substrate whose agent is a deep agent with the real checkpoint saver."""

    class StubSubstrate:
        checkpointer: Any = None

        def build(self, ws: Any, memory_context: Any = None, extra_tools: Any = None) -> Any:
            from deepagents import create_deep_agent

            path = engine.checkpoint_path_for(key)
            self.checkpointer = checkpoint.FileCheckpointSaver(path) if path else None
            return create_deep_agent(
                model=_FakeModel(fail_after_tool=fail),
                tools=[record],
                checkpointer=self.checkpointer,
            )

    return StubSubstrate()


SIDE: list[str] = []


@tool
def record(note: str) -> str:
    """Record a note (side effect: must happen exactly once across the crash)."""
    SIDE.append(note)
    return f"recorded {note}"


def _crash_mid_turn(engine: te.TurnEngine, key: str) -> None:
    """Drive one turn up to the point where the process would have been killed."""
    ws = engine.workspace_for(key)
    session_dir = engine.session_dir(key)
    store.write_inflight(
        session_dir,
        {"session": key, "turn": 1, "thread": f"{key}#1", "user": "go", "model": "m"},
    )
    engine._subs[key] = _make_substrate(engine, key, fail=True)
    agent = engine._agent_for(key, ws, engine._subs[key], "go")
    engine._turn_threads[key] = f"{key}#1"
    agent.invoke({"messages": [{"role": "user", "content": "go"}]}, engine._graph_config(key))


def test_crashed_turn_resumes_from_checkpoint(tmp_path: Path) -> None:
    SIDE.clear()
    eng = te.TurnEngine(model="m", output_dir=tmp_path, security="off")
    key = "s1"
    try:
        _crash_mid_turn(eng, key)
    except RuntimeError as exc:
        assert "process died" in str(exc)
    else:  # pragma: no cover - the crash must escape, like a real kill
        raise AssertionError("expected the simulated crash to propagate")
    assert SIDE == ["step1"]
    # the crash left the marker and the graph state behind
    session_dir = eng.session_dir(key)
    assert store.read_inflight(session_dir) is not None
    assert checkpoint.has_resume_state(session_dir, f"{key}#1")

    # a new process boots: fresh engine, same output dir
    boot = te.TurnEngine(model="m", output_dir=tmp_path, security="off")
    recovered = boot.recover_interrupted()
    assert len(recovered) == 1 and recovered[0]["resumable"] is True
    assert store.read_inflight(session_dir) is not None  # kept for the resume
    assert store.read_jsonl(session_dir / store.TRANSCRIPT_FILE) == []  # no "interrupted" row yet

    boot._subs[key] = _make_substrate(boot, key, fail=False)
    answer = boot.resume_turn(key, recovered[0])
    assert "final answer: done" in answer
    assert SIDE == ["step1"]  # the completed tool step was NOT re-executed
    rows = store.read_jsonl(session_dir / store.TRANSCRIPT_FILE)
    assert len(rows) == 1 and rows[0]["user"] == "go" and "done" in rows[0]["assistant"]
    assert boot._turns[key] == 1
    assert not checkpoint.has_resume_state(session_dir, f"{key}#1")  # state dropped
    assert [e for e in obs.read_events(session_dir) if e.get("kind") == "turn_resume"]


def test_no_checkpoint_falls_back_to_interrupted_notice(tmp_path: Path) -> None:
    eng = te.TurnEngine(model="m", output_dir=tmp_path, security="off")
    session_dir = eng.session_dir("s2")
    session_dir.mkdir(parents=True)
    store.write_inflight(session_dir, {"session": "s2", "turn": 1, "user": "hi"})
    recovered = eng.recover_interrupted()
    assert recovered and recovered[0]["resumable"] is False
    assert store.read_inflight(session_dir) is None
    rows = store.read_jsonl(session_dir / store.TRANSCRIPT_FILE)
    assert len(rows) == 1 and "中断" in rows[0]["assistant"]


def test_resume_is_capped_and_can_be_disabled(tmp_path: Path, monkeypatch: Any) -> None:
    eng = te.TurnEngine(model="m", output_dir=tmp_path, security="off")
    key = "s3"
    session_dir = eng.session_dir(key)
    session_dir.mkdir(parents=True)
    (session_dir / checkpoint.STATE_FILE).write_bytes(b"")
    # a checkpoint for that thread + a marker that already resumed twice → give up
    saver = checkpoint.FileCheckpointSaver(checkpoint.state_path(session_dir))
    saver.storage[f"{key}#1"][""]["cp1"] = ("", b"", None)
    saver._flush()
    store.write_inflight(
        session_dir, {"session": key, "turn": 1, "user": "x", "resumed": te.MAX_RESUME_ATTEMPTS}
    )
    rec = eng.recover_interrupted()
    assert rec[0]["resumable"] is False
    assert store.read_inflight(session_dir) is None

    # env switch off: never resumable, even with a state file
    monkeypatch.setenv("AGENT3_TURN_CHECKPOINT", "0")
    off = te.TurnEngine(model="m", output_dir=tmp_path, security="off")
    assert off.checkpoint_enabled is False
    assert off.checkpoint_path_for(key) is None


def test_gateway_resume_pushes_notice_and_answer(tmp_path: Path) -> None:
    from agent3.channels import gateway, notices

    notices.record_chat(
        tmp_path,
        "qq-main",
        {"subject_id": "u1", "chat_type": "direct"},
        "k1",
        now=time.time(),
    )

    class FakeChannel:
        def __init__(self) -> None:
            self.sent: list[tuple[str, str]] = []

        async def push_text(self, subject: Any, text: str) -> None:
            self.sent.append((subject.subject_id, text))

    class FakeManager:
        def __init__(self) -> None:
            self.channel = FakeChannel()

        def get_channel(self, cid: str) -> FakeChannel:
            return self.channel

    class FakeProcessor:
        output_dir = tmp_path

        def __init__(self) -> None:
            self.resumed: list[str] = []

        def resume_turn(self, key: str, rec: dict[str, Any]) -> str:
            self.resumed.append(key)
            return "resumed answer"

    proc = FakeProcessor()
    mgr = FakeManager()
    n = asyncio.run(
        gateway._resume_interrupted_turns(
            proc,
            mgr,
            [
                {"session": "k1", "turn": 1, "user": "go", "resumable": True},
                {"session": "k2", "turn": 1, "user": "x", "resumable": False},
            ],
        )
    )
    assert n == 1 and proc.resumed == ["k1"]
    assert mgr.channel.sent[0] == ("u1", gateway.RESUMED_TEXT)
    assert mgr.channel.sent[-1] == ("u1", "resumed answer")


def test_real_turn_binds_thread_and_drops_checkpoint(tmp_path: Path) -> None:
    """A normal turn runs on the checkpoint thread and cleans the state up afterwards."""
    SIDE.clear()
    eng = te.TurnEngine(model="m", output_dir=tmp_path, security="off", self_review=False)
    key = "s4"
    eng._subs[key] = _make_substrate(eng, key, fail=False)
    eng._substrate_factory = lambda k: eng._subs[k]
    out = eng.run_turn(key, "hello", inline_notices=True)
    assert "final answer: done" in out
    assert SIDE == ["step1"]
    session_dir = eng.session_dir(key)
    assert store.read_inflight(session_dir) is None
    assert not checkpoint.has_resume_state(session_dir)  # state dropped after the turn
    assert len(store.read_jsonl(session_dir / store.TRANSCRIPT_FILE)) == 1


_HARD_KILL_CHILD = """\
import os, sys
from pathlib import Path
from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessage
from langchain_core.outputs import ChatGeneration, ChatResult
from langchain_core.tools import tool
from deepagents import create_deep_agent
from agent3.infra.checkpoint import FileCheckpointSaver

SIDE = Path(sys.argv[1])
STATE = Path(sys.argv[2])


@tool
def record(note: str) -> str:
    \"\"\"Record a note (side effect: must happen exactly once across a hard kill).\"\"\"
    with SIDE.open("a") as fh:
        fh.write(note + "\\n")
    return f"recorded {note}"


class KilledModel(BaseChatModel):
    @property
    def _llm_type(self):
        return "agent3-test-killed"

    def bind_tools(self, tools, **kw):
        return self

    def _generate(self, messages, stop=None, run_manager=None, **kw):
        tool_msgs = [m for m in messages if getattr(m, "type", "") == "tool"]
        if not tool_msgs:
            msg = AIMessage(content="", tool_calls=[
                {"name": "record", "args": {"note": "step1"}, "id": "call_1"}
            ])
        else:
            os._exit(9)  # kill -9: no finally blocks, no atexit, no flush
        return ChatResult(generations=[ChatGeneration(message=msg)])


saver = FileCheckpointSaver(STATE)
agent = create_deep_agent(model=KilledModel(), tools=[record], checkpointer=saver)
agent.invoke(
    {"messages": [{"role": "user", "content": "go"}]},
    {"configurable": {"thread_id": "t-hard"}, "recursion_limit": 40},
    durability="sync",
)
"""


def test_hard_kill_after_tool_does_not_rerun_side_effect(tmp_path: Path) -> None:
    """kill -9 after a tool step: the resumed turn must not repeat that side effect.

    ``durability="sync"`` makes each super-step durable before the next model call, so the
    checkpoint that is on disk is one where the tool already ran.  With the default
    ``"async"`` durability the write is still in a background thread when the process dies
    and the resume re-executes the tool (and its real-world side effect).
    """
    import subprocess
    import sys

    side = tmp_path / "side.txt"
    state = tmp_path / "graph_state.pkl"
    script = tmp_path / "child.py"
    script.write_text(_HARD_KILL_CHILD)
    env = {**__import__("os").environ, "PYTHONPATH": str(Path(__file__).parents[1] / "src")}
    proc = subprocess.run(
        [sys.executable, str(script), str(side), str(state)],
        check=False,
        env=env,
        capture_output=True,
        text=True,
        timeout=180,
    )
    assert proc.returncode == 9, proc.stderr
    assert side.read_text().splitlines() == ["step1"]  # the tool did run before the kill
    assert checkpoint.has_resume_state(tmp_path, "t-hard")

    # a new process resumes: same state file, the tool is NOT called again
    SIDE.clear()
    saver = checkpoint.FileCheckpointSaver(state)
    agent = __import__("deepagents").create_deep_agent(
        model=_FakeModel(fail_after_tool=False), tools=[record], checkpointer=saver
    )
    out = agent.invoke(
        None,
        {"configurable": {"thread_id": "t-hard"}, "recursion_limit": 40},
        **{"durability": "sync"},
    )
    assert "final answer: done" in out["messages"][-1].content
    assert side.read_text().splitlines() == ["step1"]  # exactly once
    assert SIDE == []  # and the in-process tool never ran


def test_invoke_uses_sync_durability_only_with_a_checkpointer(tmp_path: Path) -> None:
    eng = te.TurnEngine(model="m", output_dir=tmp_path, security="off")
    assert eng._invoke_kwargs(object()) == {}  # no checkpointer → no durability kwarg

    class WithSaver:
        checkpointer = object()

    assert eng._invoke_kwargs(WithSaver()) == {"durability": "sync"}


_E2E_CHILD = """\
import os
import sys
from pathlib import Path

import agent3.core.turn_engine as te
from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessage
from langchain_core.outputs import ChatGeneration, ChatResult

SIDE = Path(sys.argv[1])
OUT = Path(sys.argv[2])
MODE = sys.argv[3]


class Fake(BaseChatModel):
    die: bool = False

    @property
    def _llm_type(self):
        return "agent3-e2e-fake"

    def bind_tools(self, tools, **kw):
        return self

    def _generate(self, messages, stop=None, run_manager=None, **kw):
        tool_msgs = [m for m in messages if getattr(m, "type", "") == "tool"]
        if not tool_msgs:
            msg = AIMessage(content="", tool_calls=[
                {"name": "execute", "args": {"command": f"echo step1 >> {SIDE}"}, "id": "c1"}
            ])
        elif self.die:
            os._exit(9)  # hard kill while the model call after the tool is in flight
        else:
            msg = AIMessage(content="final answer: done")
        return ChatResult(generations=[ChatGeneration(message=msg)])


te.make_chat_model = lambda *a, **kw: Fake(die=(MODE == "run"))

eng = te.TurnEngine(model="deepseek-chat", output_dir=OUT, security="off", self_review=False)
key = "e2e"
if MODE == "run":
    eng.run_turn(key, "go", inline_notices=True)
    raise SystemExit("SURVIVED?!")
rec = eng.recover_interrupted()
assert rec and rec[0]["resumable"] is True, rec
print("answer:", eng.resume_turn(key, rec[0]))
"""


def test_default_substrate_resumes_after_hard_kill(tmp_path: Path) -> None:
    """Whole production wiring, no fakes in the substrate: TurnEngine builds the deep agent
    itself (``substrate_for``), the agent calls the real ``execute`` tool, the process is
    killed with ``os._exit(9)``, and a fresh process resumes the turn via ``recover_interrupted``
    + ``resume_turn``.  The side effect must happen exactly once.
    """
    import os
    import subprocess
    import sys

    side = tmp_path / "side.txt"
    out = tmp_path / "runs"
    script = tmp_path / "e2e_child.py"
    script.write_text(_E2E_CHILD)
    env = {**os.environ, "PYTHONPATH": str(Path(__file__).parents[1] / "src")}

    def child(mode: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [sys.executable, str(script), str(side), str(out), mode],
            check=False,
            env=env,
            capture_output=True,
            text=True,
            timeout=600,
        )

    first = child("run")
    assert first.returncode == 9, first.stderr
    assert side.read_text().splitlines() == ["step1"]

    second = child("resume")
    assert second.returncode == 0, second.stderr
    assert "final answer: done" in second.stdout
    assert side.read_text().splitlines() == ["step1"]  # not re-executed
    session_dir = next((out / "sessions").iterdir())
    assert store.read_inflight(session_dir) is None  # marker cleared by the resume
    assert not checkpoint.has_resume_state(session_dir)
    rows = store.read_jsonl(session_dir / store.TRANSCRIPT_FILE)
    assert len(rows) == 1 and "done" in rows[0]["assistant"]
