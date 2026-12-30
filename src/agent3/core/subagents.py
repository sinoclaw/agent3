"""Workspace-declared subagents (``sub_agents/<name>/AGENT.md``) → deepagents ``subagents=``.

The harness surface advertises ``sub_agents/<name>/AGENT.md`` (frontmatter ``description:``,
body = the subagent's system prompt) but the substrate never passed them to
``create_deep_agent``.  This module loads them and — importantly — hands them the parent's
runtime middleware (security policy, hooks, budget, loop guard, path normalisation) so a
delegated subagent cannot bypass approvals or the tool policy.

Only ``name`` / ``description`` / ``system_prompt`` are read from the file; tools, model,
skills and middleware are inherited from the parent.  Broken files are skipped with a
warning (a bad AGENT.md must not break the turn).
"""

from __future__ import annotations

import logging
import re
from pathlib import Path
from typing import Any

log = logging.getLogger("agent3.subagents")

MAX_SUBAGENTS = 20
MAX_DESC_CHARS = 500
MAX_PROMPT_CHARS = 8000
_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,47}$")
_FRONT_RE = re.compile(r"\A---\s*\n(.*?)\n---\s*\n?(.*)\Z", re.S)


def _parse_frontmatter(text: str) -> tuple[dict[str, Any], str]:
    import yaml

    m = _FRONT_RE.match(text)
    if not m:
        return {}, text.strip()
    try:
        data = yaml.safe_load(m.group(1))
    except Exception:  # noqa: BLE001
        data = None
    if not isinstance(data, dict):
        return {}, m.group(2).strip()
    return data, m.group(2).strip()


def load_subagents(workspace: Path | str) -> list[dict[str, Any]]:
    """Load ``sub_agents/<dir>/AGENT.md`` specs (name/description/system_prompt)."""
    root = Path(workspace) / "sub_agents"
    if not root.is_dir():
        return []
    out: list[dict[str, Any]] = []
    seen: set[str] = set()
    try:
        entries = sorted(root.iterdir())
    except OSError:
        return []
    for entry in entries:
        if len(out) >= MAX_SUBAGENTS:
            log.warning("sub_agents: more than %d entries — ignoring the rest", MAX_SUBAGENTS)
            break
        if not entry.is_dir():
            continue
        p = entry / "AGENT.md"
        if not p.is_file():
            continue
        try:
            text = p.read_text(encoding="utf-8", errors="replace")
        except OSError:
            log.warning("sub_agents/%s/AGENT.md unreadable — skipped", entry.name)
            continue
        meta, body = _parse_frontmatter(text)
        name = str(meta.get("name") or entry.name).strip()
        desc = str(meta.get("description") or "").strip()
        if not desc:
            log.warning(
                "sub_agents/%s/AGENT.md skipped: missing frontmatter description", entry.name
            )
            continue
        if not _NAME_RE.match(name):
            log.warning("sub_agents/%s: bad subagent name %r — skipped", entry.name, name)
            continue
        if name in seen:
            log.warning("sub_agents: duplicate name %r — skipped (%s)", name, entry.name)
            continue
        seen.add(name)
        out.append(
            {
                "name": name,
                "description": desc[:MAX_DESC_CHARS],
                "system_prompt": (body or desc)[:MAX_PROMPT_CHARS],
            }
        )
    return out


def default_general_purpose_spec() -> dict[str, Any]:
    """An explicit general-purpose spec so its middleware stack is ours (not the bare default)."""
    from deepagents.middleware.subagents import (
        DEFAULT_GENERAL_PURPOSE_DESCRIPTION,
        DEFAULT_SUBAGENT_PROMPT,
    )

    return {
        "name": "general-purpose",
        "description": DEFAULT_GENERAL_PURPOSE_DESCRIPTION,
        "system_prompt": DEFAULT_SUBAGENT_PROMPT,
    }


def build_subagent_specs(
    workspace: Path | str,
    *,
    middleware: list[Any] | None = None,
    skills: list[str] | None = None,
) -> list[dict[str, Any]]:
    """Loaded workspace subagents + a default general-purpose spec, all inheriting parent middleware.

    deepagents' auto-added general-purpose subagent does NOT inherit custom middleware, which
    would let ``task`` bypass the agent³ SecurityPolicy / hooks.  Supplying our own
    ``general-purpose`` spec (same default prompt/description) closes that gap; every spec gets
    the parent's middleware list and skills.
    """
    specs = load_subagents(workspace)
    if not any(s.get("name") == "general-purpose" for s in specs):
        specs.insert(0, default_general_purpose_spec())
    mw = list(middleware or [])
    for spec in specs:
        spec["middleware"] = mw
        if skills and not spec.get("skills"):
            spec["skills"] = list(skills)
    return specs
