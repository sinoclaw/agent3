"""Workspace sub_agents/<name>/AGENT.md → deepagents subagents= (and middleware inheritance)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from agent3.core import subagents as SA


def _write_agent(ws: Path, dirname: str, text: str) -> None:
    d = ws / "sub_agents" / dirname
    d.mkdir(parents=True, exist_ok=True)
    (d / "AGENT.md").write_text(text, encoding="utf-8")


def test_load_subagents_parses_and_skips_bad_entries(tmp_path: Path) -> None:
    assert SA.load_subagents(tmp_path) == []
    _write_agent(
        tmp_path,
        "researcher",
        "---\ndescription: Finds facts in the repo\n---\nYou are a careful researcher.\n",
    )
    _write_agent(
        tmp_path, "named_dir", "---\nname: writer\ndescription: Writes reports\n---\nWrite well.\n"
    )
    _write_agent(tmp_path, "no_desc", "---\nname: nodesc\n---\nBody\n")
    _write_agent(tmp_path, "bad name", "---\ndescription: bad name\n---\nBody\n")
    _write_agent(tmp_path, "zdup", "---\nname: writer\ndescription: duplicate writer\n---\nBody\n")
    _write_agent(tmp_path, "bad_yaml", "---\ndescription: [unterminated\n---\nBody\n")
    (tmp_path / "sub_agents" / "nested").mkdir()  # dir without AGENT.md
    (tmp_path / "sub_agents" / "README.md").write_text("readme", encoding="utf-8")

    specs = SA.load_subagents(tmp_path)
    assert [s["name"] for s in specs] == ["writer", "researcher"]
    assert (
        specs[0]["description"] == "Writes reports" and specs[0]["system_prompt"] == "Write well."
    )
    assert specs[1]["description"] == "Finds facts in the repo"
    assert specs[1]["system_prompt"] == "You are a careful researcher."


def test_load_subagents_caps_and_fallbacks(tmp_path: Path) -> None:
    # no frontmatter → skipped (description required); body empty → description used as prompt
    _write_agent(tmp_path, "plain", "just a body, no frontmatter")
    _write_agent(tmp_path, "nodesc_body", "---\ndescription: Uses desc as prompt\n---\n")
    specs = SA.load_subagents(tmp_path)
    assert [s["name"] for s in specs] == ["nodesc_body"]
    assert specs[0]["system_prompt"] == "Uses desc as prompt"
    # limits: truncation + max count
    _write_agent(
        tmp_path,
        "long",
        "---\ndescription: " + "d" * 1000 + "\n---\n" + "p" * 20000,
    )
    long_spec = [s for s in SA.load_subagents(tmp_path) if s["name"] == "long"][0]
    assert len(long_spec["description"]) == SA.MAX_DESC_CHARS
    assert len(long_spec["system_prompt"]) == SA.MAX_PROMPT_CHARS
    for i in range(SA.MAX_SUBAGENTS + 2):
        _write_agent(tmp_path, f"s{i}", f"---\ndescription: agent {i}\n---\nbody {i}\n")
    assert len(SA.load_subagents(tmp_path)) == SA.MAX_SUBAGENTS


def test_build_subagent_specs_adds_general_purpose_and_inherits_middleware(tmp_path: Path) -> None:
    _write_agent(tmp_path, "researcher", "---\ndescription: Research\n---\nPROMPT")
    mw = [object()]
    specs = SA.build_subagent_specs(tmp_path, middleware=mw, skills=["/skills"])
    assert [s["name"] for s in specs] == ["general-purpose", "researcher"]
    assert specs[0]["description"] and specs[0]["system_prompt"]
    assert all(s["middleware"] == mw for s in specs)
    assert all(s["skills"] == ["/skills"] for s in specs)
    # a user-defined general-purpose replaces the default one (no duplicate)
    _write_agent(tmp_path, "general-purpose", "---\ndescription: Custom gp\n---\nGP PROMPT")
    specs2 = SA.build_subagent_specs(tmp_path, middleware=mw)
    gp = [s for s in specs2 if s["name"] == "general-purpose"]
    assert len(gp) == 1 and gp[0]["description"] == "Custom gp"


def test_substrate_wires_subagents_and_can_disable(tmp_path: Path, monkeypatch) -> None:
    from agent3.core import substrate as S

    ws = tmp_path / "ws"
    (ws / "systemprompt.md").parent.mkdir(parents=True)
    (ws / "systemprompt.md").write_text("p", encoding="utf-8")
    _write_agent(ws, "researcher", "---\ndescription: Research\n---\nPROMPT")
    cap: dict[str, Any] = {}
    monkeypatch.setattr(S, "build_agent", lambda **kw: cap.update(kw) or "A")  # noqa: ARG005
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
        cognition=False,
        worldgraph=False,
        workflow=False,
    )
    S.DeepAgentsSubstrate(**base).build(ws)
    specs = cap["subagents"]
    assert [s["name"] for s in specs] == ["general-purpose", "researcher"]
    # security-off still has budget/loopguard/hooks middleware, all inherited by subagents
    mw = cap["middleware"]
    assert mw and all(s["middleware"] == mw for s in specs)
    S.DeepAgentsSubstrate(**base, subagents=False).build(ws)
    assert cap["subagents"] == []


def test_real_deepagents_graph_invokes_custom_subagent_with_inherited_middleware(
    tmp_path: Path,
) -> None:
    from langchain.agents.middleware.types import AgentMiddleware
    from langchain_core.language_models.chat_models import BaseChatModel
    from langchain_core.messages import AIMessage
    from langchain_core.outputs import ChatGeneration, ChatResult

    from agent3.core.substrate import build_agent_with_prompt

    (tmp_path / "systemprompt.md").write_text("MAIN PROMPT", encoding="utf-8")
    _write_agent(
        tmp_path,
        "researcher",
        "---\ndescription: Research specialist\n---\nSUBAGENT_INSTRUCTIONS: you are researcher",
    )

    class Recorder(AgentMiddleware):  # type: ignore[misc,valid-type]
        def __init__(self) -> None:
            super().__init__()
            self.tools: list[Any] = []
            self.model_calls = 0

        def wrap_model_call(self, request, handler):  # noqa: ANN001, ANN202
            self.model_calls += 1
            return handler(request)

    rec = Recorder()

    class Model(BaseChatModel):
        @property
        def _llm_type(self) -> str:
            return "subagent-test"

        def bind_tools(self, tools, **kwargs):  # noqa: ANN001, ANN003, ARG002
            return self

        def _generate(self, messages, stop=None, run_manager=None, **kwargs):  # noqa: ANN001, ANN003, ARG002
            sysmsg = " ".join(
                str(getattr(m, "content", ""))
                for m in messages
                if getattr(m, "type", "") == "system"
            )
            if "SUBAGENT_INSTRUCTIONS" in sysmsg:
                return ChatResult(
                    generations=[ChatGeneration(message=AIMessage(content="RESEARCH RESULT 42"))]
                )
            tool_msgs = [m for m in messages if getattr(m, "type", "") == "tool"]
            if not tool_msgs:
                return ChatResult(
                    generations=[
                        ChatGeneration(
                            message=AIMessage(
                                content="",
                                tool_calls=[
                                    {
                                        "name": "task",
                                        "args": {
                                            "description": "find 42",
                                            "subagent_type": "researcher",
                                        },
                                        "id": "t1",
                                    }
                                ],
                            )
                        )
                    ]
                )
            return ChatResult(
                generations=[
                    ChatGeneration(message=AIMessage(content="DONE: " + str(tool_msgs[-1].content)))
                ]
            )

    specs = SA.build_subagent_specs(tmp_path, middleware=[rec])
    agent = build_agent_with_prompt(
        tmp_path, "MAIN PROMPT", model=Model(), middleware=[rec], subagents=specs
    )
    out = agent.invoke({"messages": [{"role": "user", "content": "go"}]}, {"recursion_limit": 100})
    assert "RESEARCH RESULT 42" in str(out["messages"][-1].content)
    assert rec.model_calls == 3  # main → subagent → main (subagent inherited the middleware)
