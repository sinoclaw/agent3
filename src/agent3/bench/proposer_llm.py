"""LLM-backed proposer (stage 1): drives a deepagents agent with a real chat model.

Mirrors Harness²'s ``Proposer`` contract: the mission is sent to an agentic
session with file tools in a copy of ``context_dir`` (laid out as ``context/``),
and edits under ``context/harness`` are harvested back via ``Reply.workspace``.
"""

from __future__ import annotations

import re
import shutil
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path

from harness2.core.proposer import Proposer, ProposerError, Reply

from ..core.llm import cost_cny, make_chat_model, sum_usage
from ..core.substrate import build_agent_with_prompt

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
    prompt_tokens: int = 0
    completion_tokens: int = 0
    cost_cny: float = 0.0

    def call(  # noqa: ANN001, PLR0913
        self,
        mission: str,
        context_dir: Path | str | None,
        label: str,
        *,
        system: str = "",
        timeout: int | None = None,
        max_attempts: int | None = None,  # noqa: ARG002
        harvest: str | None = None,
    ) -> Reply:
        t0 = time.time()
        tmp = Path(tempfile.mkdtemp(prefix="agent3-prop-"))
        try:
            if context_dir and Path(context_dir).is_dir():
                shutil.copytree(context_dir, tmp / "context", dirs_exist_ok=True)

            model_id = self.spec.model
            chat = make_chat_model(model_id, temperature=self.temperature)
            sys_prompt = _PROPOSER_SYSTEM + (f"\n\n{system}" if system else "")
            agent = build_agent_with_prompt(tmp, sys_prompt, chat)
            res = agent.invoke(
                {"messages": [{"role": "user", "content": mission}]},
                {"recursion_limit": 80},
            )
            msgs = list(res.get("messages", []))
            text = str(msgs[-1].content or "") if msgs else ""
            usage = sum_usage(msgs)
            cost = cost_cny(model_id, usage["prompt_tokens"], usage["completion_tokens"])
            self.prompt_tokens += usage["prompt_tokens"]
            self.completion_tokens += usage["completion_tokens"]
            self.cost_cny = round(self.cost_cny + cost, 4)
            if not text.strip():
                raise ProposerError(f"[{label}] empty reply", attempts=1, cost_usd=0.0)

            reply = Reply(
                label=label,
                text=text,
                ok=True,
                cost_usd=round(cost / 7.3, 4),
                wall_s=round(time.time() - t0, 1),
                attempts=1,
                channel="deepagents",
            )
            if harvest:
                src = tmp / harvest
                if src.is_dir():
                    base = (
                        Path(self.audit_dir)
                        if self.audit_dir
                        else Path(tempfile.mkdtemp(prefix="agent3-harvest-"))
                    )
                    dest = base / (re.sub(r"[^A-Za-z0-9_.-]+", "_", label) + ".workspace")
                    shutil.rmtree(dest, ignore_errors=True)
                    shutil.copytree(src, dest)
                    reply.workspace = dest
            self._calls.append(reply)
            return reply
        finally:
            shutil.rmtree(tmp, ignore_errors=True)
