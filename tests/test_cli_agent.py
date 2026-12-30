"""`agent3 ask` / `agent3 chat` / CLI approver tests (fake substrate, no network)."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from agent3 import cli
from agent3.cli import common


class _FakeSubAsk:
    last_usage: dict = {}

    def __init__(self, **kw) -> None:  # noqa: ANN003
        self.kw = kw
        self.last_usage = {"prompt_tokens": 10, "completion_tokens": 4, "total_tokens": 14}
        self.last_policy = SimpleNamespace(
            events=[
                {"decision": "allow", "tool": "execute", "args": {"command": "ls"}, "reason": ""}
            ]
        )

    def run_agent(self, ws, prompt):  # noqa: ANN001, ANN201, ARG002
        return [
            SimpleNamespace(type="human", content=prompt),
            SimpleNamespace(type="ai", content="fake ask answer", tool_calls=None),
        ]


class _FakeAgent:
    def __init__(self, fail_first: bool = False) -> None:
        self.calls = 0
        self.fail_first = fail_first

    def invoke(self, payload, cfg=None):  # noqa: ANN001, ANN003, ARG002
        from langchain_core.messages import AIMessage

        self.calls += 1
        if self.fail_first and self.calls == 1:
            raise RuntimeError("boom on first")
        msgs = list(payload["messages"]) + [
            AIMessage(
                content="chat reply",
                usage_metadata={"input_tokens": 3, "output_tokens": 2, "total_tokens": 5},
            )
        ]
        return {"messages": msgs}


class _FakeSubChat:
    instances: list[_FakeSubChat] = []
    fail_first = False

    def __init__(self, **kw) -> None:  # noqa: ANN003
        self.kw = kw
        self.last_usage: dict = {}
        self.last_policy = SimpleNamespace(
            events=[{"decision": "allow", "tool": "t", "args": {}, "reason": ""}]
        )
        self.agent = _FakeAgent(fail_first=self.fail_first)
        _FakeSubChat.instances.append(self)

    def build(self, ws, memory_context=None, extra_tools=None):  # noqa: ANN001, ANN201, ARG002
        return self.agent


class _FakeSub:
    """Shared fake for cmd_ask / cmd_chat (substrate constructor kwargs captured)."""

    def __init__(self, **kw) -> None:  # noqa: ANN003
        self.kw = kw
        self.last_usage = {"prompt_tokens": 10, "completion_tokens": 4, "total_tokens": 14}
        self.last_policy = SimpleNamespace(events=[])

    def run_agent(self, ws, prompt):  # noqa: ANN001, ANN201, ARG002
        return [
            SimpleNamespace(type="human", content=prompt),
            SimpleNamespace(type="ai", content="fake ask answer", tool_calls=None),
        ]

    def build(self, ws, memory_context=None, extra_tools=None):  # noqa: ANN001, ANN201, ARG002
        return _FakeAgent()


def test_make_approver_auto_yes_tty_and_non_tty(monkeypatch) -> None:
    assert common.make_approver(True)("execute", {}, "x") is True

    monkeypatch.setattr(sys, "stdin", SimpleNamespace(isatty=lambda: False))
    assert common.make_approver(False)("execute", {}, "x") is False

    monkeypatch.setattr(sys, "stdin", SimpleNamespace(isatty=lambda: True))
    monkeypatch.setattr("builtins.input", lambda prompt="": "y")
    assert common.make_approver(False)("execute", {"a": 1}, "why") is True
    monkeypatch.setattr("builtins.input", lambda prompt="": "n")
    assert common.make_approver(False)("execute", {}, "why") is False

    def _eof(prompt=""):  # noqa: ARG001
        raise EOFError

    monkeypatch.setattr("builtins.input", _eof)
    assert common.make_approver(False)("execute", {}, "why") is False


def test_cmd_ask_writes_run_artifacts(tmp_path: Path, monkeypatch, capsys) -> None:
    import agent3.core.llm as llm
    import agent3.core.substrate as sub_mod

    monkeypatch.setattr(llm, "make_chat_model", lambda *a, **k: object())
    monkeypatch.setattr(sub_mod, "DeepAgentsSubstrate", _FakeSub)

    harness = tmp_path / "harness"
    harness.mkdir()
    (harness / "systemprompt.md").write_text("seed", encoding="utf-8")
    out = tmp_path / "runs"
    assert (
        cli.main(
            [
                "ask",
                "do something",
                "--output",
                str(out),
                "--harness",
                str(harness),
                "--yes",
                "--security",
                "off",
                "--model",
                "m1",
            ]
        )
        == 0
    )
    printed = capsys.readouterr().out
    assert "fake ask answer" in printed and "model=m1" in printed
    run_dir = next(out.iterdir())
    assert (run_dir / "answer.txt").read_text(encoding="utf-8") == "fake ask answer"
    assert (run_dir / "trajectory.md").is_file()
    meta = json.loads((run_dir / "meta.json").read_text(encoding="utf-8"))
    assert meta["model"] == "m1" and meta["prompt"] == "do something" and meta["security"] == "off"
    assert meta["usage"]["total_tokens"] == 14 and meta["memory_bank"] is None
    assert (run_dir / "workspace" / "systemprompt.md").read_text(encoding="utf-8") == "seed"

    # second run autogenerates a workspace prompt when no harness is given
    names = iter(["run-two"])
    monkeypatch.setattr("agent3.cli.agent.time.strftime", lambda fmt: next(names))
    cli.main(["ask", "another", "--output", str(out), "--security", "off", "--model", "m1"])
    gen_ws = out / "run-two" / "workspace"
    assert (gen_ws / "systemprompt.md").is_file()


def test_cmd_chat_commands_and_transcript(tmp_path: Path, monkeypatch, capsys) -> None:
    import agent3.core.llm as llm
    import agent3.core.substrate as sub_mod
    import agent3.tools.memory as memory_mod

    monkeypatch.setattr(llm, "make_chat_model", lambda *a, **k: object())
    monkeypatch.setattr(sub_mod, "DeepAgentsSubstrate", _FakeSub)
    monkeypatch.setattr(memory_mod, "recall_text", lambda q, **kw: "recalled:" + q)
    _FakeSubChat.instances.clear()

    lines = iter(["/help", "/cost", "hello", "/security", "/memory foo", "/new", "again", "/exit"])
    monkeypatch.setattr("builtins.input", lambda prompt="": next(lines))

    out = tmp_path / "chat"
    assert (
        cli.main(
            [
                "chat",
                "--output",
                str(out),
                "--session",
                "s1",
                "--security",
                "off",
                "--model",
                "m2",
                "--memory-bank",
                "bank",
            ]
        )
        == 0
    )
    text = capsys.readouterr().out
    assert (
        "chat reply" in text
        and "/cost" in text
        and "recalled:foo" in text
        and "(history cleared)" in text
    )
    sdir = out / "s1"
    tr = [
        json.loads(x) for x in (sdir / "transcript.jsonl").read_text(encoding="utf-8").splitlines()
    ]
    assert [r["user"] for r in tr] == ["hello", "again"] and tr[0]["assistant"] == "chat reply"
    meta = json.loads((sdir / "session.json").read_text(encoding="utf-8"))
    assert meta["turns"] == 2 and meta["model"] == "m2" and meta["memory_bank"] == "bank"
    assert meta["usage"]["total_tokens"] == 5  # /new cleared history → only the last turn counts
    assert (sdir / "trajectory.md").is_file()


def test_cmd_chat_recovers_from_invoke_error(tmp_path: Path, monkeypatch, capsys) -> None:
    import agent3.core.llm as llm
    import agent3.core.substrate as sub_mod

    class _FailSub(_FakeSub):
        def build(self, ws, memory_context=None, extra_tools=None):  # noqa: ANN001, ANN201, ARG002
            return _FakeAgent(fail_first=True)

    monkeypatch.setattr(llm, "make_chat_model", lambda *a, **k: object())
    monkeypatch.setattr(sub_mod, "DeepAgentsSubstrate", _FailSub)
    lines = iter(["first fails", "second works", "exit"])
    monkeypatch.setattr("builtins.input", lambda prompt="": next(lines))
    out = tmp_path / "chat"
    assert (
        cli.main(
            ["chat", "--output", str(out), "--session", "s2", "--security", "off", "--model", "m"]
        )
        == 0
    )
    text = capsys.readouterr().out
    assert "[error] boom on first" in text and "chat reply" in text
    tr = [
        json.loads(x)
        for x in (out / "s2" / "transcript.jsonl").read_text(encoding="utf-8").splitlines()
    ]
    assert len(tr) == 1 and tr[0]["user"] == "second works"


def test_cmd_chat_eof_exits(tmp_path: Path, monkeypatch, capsys) -> None:
    import agent3.core.llm as llm
    import agent3.core.substrate as sub_mod

    monkeypatch.setattr(llm, "make_chat_model", lambda *a, **k: object())
    monkeypatch.setattr(sub_mod, "DeepAgentsSubstrate", _FakeSub)

    def _eof(prompt=""):  # noqa: ARG001
        raise EOFError

    monkeypatch.setattr("builtins.input", _eof)
    out = tmp_path / "chat"
    assert cli.main(["chat", "--output", str(out), "--session", "s3", "--security", "off"]) == 0
    meta = json.loads((out / "s3" / "session.json").read_text(encoding="utf-8"))
    assert meta["turns"] == 0 and not (out / "s3" / "transcript.jsonl").exists()


@pytest.mark.parametrize("bad", [["--security", "bogus"]])
def test_ask_rejects_bad_security_choice(bad, tmp_path: Path) -> None:
    with pytest.raises(SystemExit):
        cli.main(["ask", "x", "--output", str(tmp_path), *bad])
