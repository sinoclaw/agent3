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
    plugin_dir="plugin",  # plugin/<name>.py — Python plugins that run inside the tool loop
    hooks_file="hooks.json",  # Claude-Code-shaped command hooks (PreToolUse/PostToolUse/UserPromptSubmit)
    hook_events=frozenset({"PreToolUse", "PostToolUse", "UserPromptSubmit"}),
    stubs=(
        (
            "scripts/README.md",
            "<!-- c7: deterministic helpers, run as `python3 scripts/<name>.py` through "
            "the `execute` tool. Add one by emitting scripts/<name>.py. -->\n",
        ),
        (
            "plugin/README.md",
            "<!-- c8: python plugins that act INSIDE the tool loop (cannot be skipped by the model). "
            "Add plugin/<name>.py defining register(api) with api.on('PreToolUse'|'PostToolUse'|'UserPromptSubmit', fn) "
            "or api.register_shell_backend(name, factory) to provide an alternative execute backend "
            "(select with AGENT3_SHELL_BACKEND=name), api.register_tool(fn) to add a LangChain tool "
            "(requires AGENT3_PLUGIN_TOOLS=1; cannot shadow built-in tool names like execute/read_file), "
            "or api.register_middleware(mw, default_on=True, anchor='after_security'|'after_budget'|'after_steering'|'innermost') "
            "to add a middleware that always sits inside SecurityMiddleware (anchor slots 'budget'/'hooks'/'paths'/'outermost' are builtin-only); "
            "fn(payload) may return {'decision':'block','reason':...} or {'tool_input':{...}} or {'systemMessage':...}. "
            'Command hooks live in hooks.json: {"hooks": {"PreToolUse": [{"matcher": "execute", '
            '"hooks": [{"type": "command", "command": "python3 scripts/guard.py"}]}]}}. -->\n',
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
