"""The editable harness surface for agent³ on the deepagents substrate.

Harness² treats a harness as a file tree with a frozen set of editable paths
("c1..c8").  This module declares that surface for ``deepagents``:
always-on prompt files, on-demand skills, subagents, and scripts.
"""

from __future__ import annotations

from harness2.core.tree import SurfaceSpec

DEEPAGENTS_SURFACE = SurfaceSpec(
    name="deepagents",
    always_on=(
        "systemprompt.md",
        "guardrails.md",
        "LongTermMEMORY.md",
        "tool_descriptions/tool_guidance.md",
    ),
    always_on_max=24_000,
    always_on_cap_reason="every token here competes with the agent's own output budget",
    skill_dir="skills",
    skill_name_rule="must_match",
    trigger_hint=(
        "Fix it by adding a trigger line naming `{name}` to systemprompt.md or "
        'guardrails.md, e.g. "When <the situation this skill handles>, load the '
        '`{name}` skill."'
    ),
    autotrigger_file="guardrails.md",
    trigger_line="- When {desc}, load the `{name}` skill.\n",
    subagent_requires_mode=False,
    plugin_dir=None,
    hooks_file=None,
    stubs=(
        (
            "scripts/README.md",
            "<!-- c7: deterministic helpers, run as `python3 scripts/<name>.py` through "
            "the `execute` tool. Add one by emitting scripts/<name>.py. -->\n",
        ),
        (
            "skills/README.md",
            "<!-- c6: reusable workflows loaded on demand via the skills middleware. "
            "Add one as skills/<name>/SKILL.md with frontmatter `name:` matching the "
            "directory and a `description:`. -->\n",
        ),
        (
            "sub_agents/README.md",
            "<!-- c5: delegated subagents, invoked with the `task` tool in their OWN "
            "context. Add one as sub_agents/<name>/AGENT.md with frontmatter "
            "`description:`. -->\n",
        ),
    ),
)
