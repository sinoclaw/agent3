"""LLM-backed proposer (stage 1): drives a deepagents agent with a real chat model.

It is harness2's ``Proposer`` on the ``openai`` channel: the shared ``call()`` keeps the
cache, retries, audit trail and workspace harvesting, and this class only supplies the
in-process session runner (``inprocess_runner``) that actually runs the agent.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from harness2.core.proposer import Proposer

from ..core.llm import cost_cny, make_chat_model, sum_usage
from ..core.substrate import _stream_messages, build_agent_with_prompt

_PROPOSER_SYSTEM = """\
You are the harness editor for agent³. Follow the mission in the user message exactly.

Your workspace root is your current directory; the mission's `context/` directory sits inside
it. Use your file tools (read_file / write_file / edit_file / execute / glob / grep) to inspect
the evidence and edit files in place under `context/harness/`. When you finish, reply with the
requested block (e.g. <notes>...</notes>) as your final message and nothing else.

Work inside a small step budget -- every extra turn re-sends the whole conversation, and the
proposer's own bill has been the largest part of an optimize run:
- Locate before you read: grep the evidence for the moments you need and read only those
  regions. Never read the same file twice and never open files the mission does not name.
- Batch tool calls: emit every independent read or edit of a turn together, not one per turn.
- The harness is text (markdown and small python scripts): nothing is built or linted. Do not
  run pytest / ruff / git, no test suite, and no `execute` call just to look around; at most one
  `execute` syntax check for a script you wrote.
- Write only files under `context/harness/` -- no scratch notes, reports or copies.
- A new skill needs a `description:` of at most 60 characters (it becomes one line of the
  skills table the agent reads every turn) and a body that states the procedure. `agent3
  prompt-check` is the gate the promoted harness must pass, and it rejects a longer one.
- Once the edits are in place, stop and emit the requested block.
"""


@dataclass
class LlmProposer(Proposer):
    """Real-model proposer. ``self.spec.model`` is the chat model id."""

    temperature: float = 0.2
    recursion_limit: int = 80
    prompt_tokens: int = 0
    completion_tokens: int = 0
    cache_read_tokens: int = 0
    cost_cny: float = 0.0
    session_log: list[dict[str, Any]] = field(default_factory=list)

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
        t0 = time.time()
        # Streaming keeps the messages produced before a graph error (usually the step budget),
        # so a long editing session still returns its final text and its token usage.
        msgs, err = _stream_messages(
            agent,
            {"messages": [{"role": "user", "content": mission}]},
            {"recursion_limit": self.recursion_limit},
        )
        text = str(msgs[-1].content or "") if msgs else ""
        usage = sum_usage(msgs)
        cost = cost_cny(
            model_id,
            usage["prompt_tokens"],
            usage["completion_tokens"],
            usage["cache_read_tokens"],
        )
        self.prompt_tokens += usage["prompt_tokens"]
        self.completion_tokens += usage["completion_tokens"]
        self.cache_read_tokens += usage["cache_read_tokens"]
        self.cost_cny = round(self.cost_cny + cost, 4)
        usd = round(cost / 7.3, 4)
        # Per-session accounting: one proposer session can be the bulk of an optimize run, and
        # the caller cannot see inside it any other way (the audit only records total cost).
        self.session_log.append(
            {
                "llm_calls": sum(1 for m in msgs if getattr(m, "usage_metadata", None)),
                "prompt_tokens": usage["prompt_tokens"],
                "completion_tokens": usage["completion_tokens"],
                "cache_read_tokens": usage["cache_read_tokens"],
                "cost_cny": round(cost, 4),
                "wall_s": round(time.time() - t0, 1),
                "error": err,
                "head": mission.strip().splitlines()[0][:120] if mission.strip() else "",
            }
        )
        if not text.strip():
            return "", usd, err or "empty reply"
        return text, usd, ""
