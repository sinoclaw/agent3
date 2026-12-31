"""LLM-backed proposer (stage 1): drives a deepagents agent with a real chat model.

It is harness2's ``Proposer`` on the ``openai`` channel: the shared ``call()`` keeps the
cache, retries, audit trail and workspace harvesting, and this class only supplies the
in-process session runner (``inprocess_runner``) that actually runs the agent.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from harness2.core.proposer import Proposer

from ..core.llm import cost_cny, make_chat_model, sum_usage
from ..core.substrate import _stream_messages, build_agent_with_prompt

_PROPOSER_SYSTEM = """\
You are the harness editor for agent³. Follow the mission in the user message exactly.

Your workspace root is your current directory; the mission's `context/` directory sits inside
it. Use your file tools (read_file / write_file / edit_file / execute / glob / grep) to inspect
the evidence and edit files in place under `context/harness/`. When you finish, reply with the
requested block (e.g. <notes>...</notes>) as your final message and nothing else.
"""


@dataclass
class LlmProposer(Proposer):
    """Real-model proposer. ``self.spec.model`` is the chat model id."""

    temperature: float = 0.2
    recursion_limit: int = 80
    prompt_tokens: int = 0
    completion_tokens: int = 0
    cost_cny: float = 0.0

    def __post_init__(self) -> None:
        super().__post_init__()
        self.inprocess_runner = self._run_agent

    def _run_agent(
        self,
        cwd: Path,
        mission: str,
        system: str,
        wall: int,
    ) -> tuple[str, float, str]:
        """Run one proposer session inside ``cwd`` (harness2 already staged ``context/``)."""
        model_id = self.spec.model
        chat = make_chat_model(model_id, temperature=self.temperature)
        sys_prompt = _PROPOSER_SYSTEM + (f"\n\n{system}" if system else "")
        agent = build_agent_with_prompt(Path(cwd), sys_prompt, chat)
        # Streaming keeps the messages produced before a graph error (usually the step budget),
        # so a long editing session still returns its final text and its token usage.
        msgs, err = _stream_messages(
            agent,
            {"messages": [{"role": "user", "content": mission}]},
            {"recursion_limit": self.recursion_limit},
        )
        text = str(msgs[-1].content or "") if msgs else ""
        usage = sum_usage(msgs)
        cost = cost_cny(model_id, usage["prompt_tokens"], usage["completion_tokens"])
        self.prompt_tokens += usage["prompt_tokens"]
        self.completion_tokens += usage["completion_tokens"]
        self.cost_cny = round(self.cost_cny + cost, 4)
        usd = round(cost / 7.3, 4)
        if not text.strip():
            return "", usd, err or "empty reply"
        return text, usd, ""
