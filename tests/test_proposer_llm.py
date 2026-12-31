"""LlmProposer tests with the chat model + agent stubbed out."""

from __future__ import annotations

import pytest
from harness2.core.proposer import ProposerError
from harness2.core.spec import ChannelSpec
from langchain_core.messages import AIMessage, HumanMessage

from agent3.bench import proposer_llm


class _FakeAgent:
    def __init__(self, reply: str, usage: dict | None = None) -> None:
        self.reply = reply
        self.usage = usage or {"input_tokens": 100, "output_tokens": 20}

    def invoke(self, payload, cfg=None):
        return {
            "messages": [
                HumanMessage(content="mission"),
                AIMessage(
                    content=self.reply,
                    usage_metadata={
                        **self.usage,
                        "total_tokens": self.usage["input_tokens"] + self.usage["output_tokens"],
                    },
                ),
            ]
        }


def _proposer(monkeypatch: pytest.MonkeyPatch, reply: str, tmp_path) -> proposer_llm.LlmProposer:
    monkeypatch.setattr(proposer_llm, "make_chat_model", lambda model, **kw: object())
    monkeypatch.setattr(proposer_llm, "build_agent_with_prompt", lambda *a, **kw: _FakeAgent(reply))
    return proposer_llm.LlmProposer(ChannelSpec("openai", "deepseek-flash"), audit_dir=tmp_path)


def test_call_returns_reply_and_accumulates_cost(monkeypatch: pytest.MonkeyPatch, tmp_path) -> None:
    p = _proposer(monkeypatch, "<notes>done</notes>", tmp_path)
    reply = p.call("do the thing", None, label="t1")
    assert reply.ok and reply.text == "<notes>done</notes>" and reply.channel == "openai"
    assert p.prompt_tokens == 100 and p.completion_tokens == 20 and p.cost_cny >= 0
    assert repr(reply.label) == "'t1'"


def test_empty_reply_raises_proposer_error(monkeypatch: pytest.MonkeyPatch, tmp_path) -> None:
    p = _proposer(monkeypatch, "   ", tmp_path)
    p.attempts = 1  # no retry sleep in the test
    with pytest.raises(ProposerError):
        p.call("do the thing", None, label="t2")


def test_harvest_copies_workspace(monkeypatch: pytest.MonkeyPatch, tmp_path) -> None:
    ctx = tmp_path / "ctx"
    (ctx / "harness").mkdir(parents=True)
    (ctx / "harness" / "systemprompt.md").write_text("v1", encoding="utf-8")
    p = _proposer(monkeypatch, "<notes>ok</notes>", tmp_path)
    reply = p.call("mission", ctx, label="harvest run", harvest="context")
    assert reply.workspace is not None and reply.workspace.exists()


def test_shared_proposer_path_writes_audit_and_caches(
    monkeypatch: pytest.MonkeyPatch, tmp_path
) -> None:
    """LlmProposer only supplies the runner: cache/audit/harvest stay on harness2's path."""
    ctx = tmp_path / "ctx"
    (ctx / "harness" / "scripts").mkdir(parents=True)
    (ctx / "harness" / "scripts" / "summarize.py").write_text("v1", encoding="utf-8")

    built: list[int] = []
    monkeypatch.setattr(proposer_llm, "make_chat_model", lambda model, **kw: object())
    monkeypatch.setattr(
        proposer_llm,
        "build_agent_with_prompt",
        lambda *a, **kw: (built.append(1), _FakeAgent("<notes>ok</notes>"))[1],
    )
    p = proposer_llm.LlmProposer(ChannelSpec("openai", "deepseek-flash"), audit_dir=tmp_path)

    first = p.call("mission", ctx, label="cache run", harvest="context")
    assert first.workspace is not None and first.workspace.is_dir()
    assert any(tmp_path.glob("cache_run.*.response.md"))
    assert any(tmp_path.glob("cache_run.*.meta.json"))
    assert len(built) == 1

    second = p.call("mission", ctx, label="cache run", harvest="context")
    assert second.cached is True and second.workspace is not None
    assert len(built) == 1, "a cached proposal must not re-run the agent"


def test_proposer_system_prompt_keeps_the_session_lean(monkeypatch, tmp_path) -> None:
    """The proposer is told to locate-then-read, batch, and not run tests: its bill was 70%."""
    seen: list[str] = []
    monkeypatch.setattr(proposer_llm, "make_chat_model", lambda model, **kw: object())
    monkeypatch.setattr(
        proposer_llm,
        "build_agent_with_prompt",
        lambda cwd, sys_prompt, chat: (seen.append(sys_prompt), _FakeAgent("<notes>ok</notes>"))[1],
    )
    p = proposer_llm.LlmProposer(ChannelSpec("openai", "deepseek-flash"), audit_dir=tmp_path)
    p._run_agent(tmp_path, "mission", "", 60)
    assert "Never read the same file twice" in seen[0]
    assert "Batch tool calls" in seen[0]
    assert "Do not" in seen[0] and "pytest" in seen[0]


def test_cache_read_tokens_are_counted_and_billed_at_hit_price(
    monkeypatch: pytest.MonkeyPatch, tmp_path
) -> None:
    monkeypatch.setattr(proposer_llm, "make_chat_model", lambda model, **kw: object())
    monkeypatch.setattr(
        proposer_llm,
        "build_agent_with_prompt",
        lambda *a, **kw: _FakeAgent(
            "<notes>ok</notes>",
            {
                "input_tokens": 1_000_000,
                "output_tokens": 0,
                "input_token_details": {"cache_read": 1_000_000},
            },
        ),
    )
    p = proposer_llm.LlmProposer(ChannelSpec("openai", "deepseek-flash"), audit_dir=tmp_path)
    p.call("mission", None, label="cache")
    assert p.cache_read_tokens == 1_000_000
    assert p.cost_cny == 0.1  # ¥0.1/M instead of ¥1/M
    assert p.session_log[0]["cache_read_tokens"] == 1_000_000
