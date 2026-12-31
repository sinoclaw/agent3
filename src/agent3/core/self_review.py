"""Post-turn self-improvement review (opt-in).

After a successful turn the engine can ask the model to reflect on the exchange and
propose skill changes (create a new skill or patch an existing one).  Changes are
validated, written into the session workspace (effective next turn) and the global
user skill library (new skills visible to all sessions), and reported to the user
as a short notice.

Disabled by default (``AGENT3_SELF_REVIEW=1`` / ``--self-review``); failures are
logged and never affect the turn reply.
"""

from __future__ import annotations

import json
import logging
import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

log = logging.getLogger("agent3.gateway")

MAX_ACTIONS = 3
MAX_SKILL_CHARS = 30_000
MAX_TRANSCRIPT_CHARS = 12_000
MAX_HISTORY_MESSAGES = 16
MAX_SKILL_LIST_CHARS = 16_000
_NAME_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")
_SECRET_RE = re.compile(
    r"(sk-[A-Za-z0-9]{20,}|ghp_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,}"
    r"|AKIA[0-9A-Z]{16}|-----BEGIN (?:RSA |OPENSSH |EC )?PRIVATE KEY-----)"
)
_FRONTMATTER_RE = re.compile(r"\A---\s*\n(.*?)\n---\s*\n", re.S)


def enabled(env: dict[str, str] | None = None) -> bool:
    """Whether post-turn self-improvement review is switched on."""
    raw = (env if env is not None else os.environ).get("AGENT3_SELF_REVIEW", "")
    return str(raw).strip().lower() in ("1", "true", "yes", "on")


def max_transcript_chars(env: dict[str, str] | None = None) -> int:
    raw = (env if env is not None else os.environ).get("AGENT3_SELF_REVIEW_MAX_CHARS", "")
    try:
        value = int(str(raw).strip())
    except (TypeError, ValueError):
        return MAX_TRANSCRIPT_CHARS
    return max(2_000, min(value, 60_000))


@dataclass
class SkillChange:
    op: str
    name: str
    reason: str = ""
    path: str = ""


@dataclass
class ReviewOutcome:
    changes: list[SkillChange] = field(default_factory=list)
    notice: str = ""
    prompt_tokens: int = 0
    completion_tokens: int = 0
    cache_read_tokens: int = 0
    error: str = ""


def _redact(text: str) -> str:
    return _SECRET_RE.sub("[REDACTED]", str(text or ""))


def _frontmatter(content: str) -> tuple[str, str] | None:
    """Return ``(name, description)`` from SKILL.md YAML-ish frontmatter, else None."""
    m = _FRONTMATTER_RE.match(content)
    if not m:
        return None
    fields: dict[str, str] = {}
    for line in m.group(1).splitlines():
        if ":" not in line or line.lstrip().startswith("#"):
            continue
        key, _, value = line.partition(":")
        key = key.strip()
        value = value.strip().strip('"').strip("'")
        if key in ("name", "description"):
            fields[key] = value
    if not fields.get("name") or not fields.get("description"):
        return None
    return fields["name"], fields["description"]


def validate_skill_content(name: str, content: str) -> str | None:
    """Return an error string when the skill content is unacceptable, else None."""
    if not _NAME_RE.match(name or ""):
        return f"invalid skill name: {name!r}"
    if len(content) > MAX_SKILL_CHARS:
        return f"skill content too large ({len(content)} chars)"
    if _SECRET_RE.search(content):
        return "skill content looks like it contains a credential"
    fm = _frontmatter(content)
    if fm is None:
        return "missing frontmatter with name/description"
    fm_name, description = fm
    if fm_name != name:
        return f"frontmatter name {fm_name!r} does not match skill name {name!r}"
    if not description:
        return "description is empty"
    if len(description) > 60:
        return f"description must be <= 60 chars (got {len(description)})"
    return None


def _skills_base(root: Path, *, tree: bool) -> Path:
    """Directory that holds ``<name>/SKILL.md`` for ``root``.

    The session workspace is always a harness tree (``skills/`` next to ``systemprompt.md``).
    An extra root is either another tree or a skills *container* — the user library
    ``~/.agent3/skills`` is handed to self-review as one, and blindly joining ``skills/``
    under it wrote shadow copies to ``~/.agent3/skills/skills/<name>/SKILL.md`` which the
    per-session overlay then copied into every workspace (duplicate, stale skills in the
    skills table that the prompt advertises).
    """
    if tree or (root / "systemprompt.md").is_file():
        return root / "skills"
    return root


def _skill_path(root: Path, name: str, *, tree: bool = False) -> Path | None:
    if not _NAME_RE.match(name or ""):
        return None
    base = _skills_base(root, tree=tree)
    if base.name == "skills" and base.parent.name == "skills":
        return None  # shadow library (skills/skills) — refuse to write into it
    path = base / name / "SKILL.md"
    try:
        resolved = path.resolve()
        resolved_base = base.resolve()
    except OSError:
        return None
    if resolved_base != resolved and resolved_base not in resolved.parents:
        return None
    return path


def _existing_skills(workspace: Path) -> dict[str, str]:
    root = workspace / "skills"
    if not root.is_dir():
        return {}
    out: dict[str, str] = {}
    for p in sorted(root.glob("*/SKILL.md")):
        if p.is_symlink():
            continue
        try:
            out[p.parent.name] = p.read_text(encoding="utf-8")
        except OSError:
            continue
    return out


def _transcript(messages: list[Any], limit: int) -> str:
    """Render the recent conversation (already truncated) for the review prompt."""

    def role_of(m: Any) -> str:
        if isinstance(m, dict):
            return str(m.get("role") or "user")
        cls = type(m).__name__.lower()
        if "human" in cls:
            return "user"
        if "ai" in cls:
            return "assistant"
        if "system" in cls:
            return "system"
        if "tool" in cls:
            return "tool"
        return "assistant"

    def text_of(m: Any) -> str:
        return str(m.get("content") if isinstance(m, dict) else getattr(m, "content", "") or "")

    chunks: list[str] = []
    for m in list(messages)[-MAX_HISTORY_MESSAGES:]:
        text = _redact(text_of(m)).strip()
        if not text:
            continue
        if len(text) > 1_600:
            text = text[:1_600] + "…"
        chunks.append(f"[{role_of(m)}] {text}")
    joined = "\n\n".join(chunks)
    if len(joined) > limit:
        joined = "…" + joined[-limit:]
    return joined


def build_review_prompt(
    workspace: Path, messages: list[Any], *, limit: int | None = None
) -> tuple[str, str]:
    limit = max_transcript_chars() if limit is None else limit
    skills = _existing_skills(workspace)
    existing: list[str] = []
    budget = MAX_SKILL_LIST_CHARS
    for name, content in skills.items():
        block = f"### {name}\n{content[:4_000]}"
        if len(block) > budget:
            break
        existing.append(block)
        budget -= len(block)
    system = (
        "You are reviewing a just-finished assistant turn to capture reusable lessons as "
        "skills for future sessions. Return STRICT JSON only (no markdown fences): "
        '{"actions": [...]}. Each action is either '
        '{"op":"create","name":"kebab-name","content":"---\\nname: kebab-name\\n'
        'description: <=60 chars\\n---\\n# ...","reason":"..."} '
        'or {"op":"patch","name":"existing-name","old_string":"unique existing text",'
        '"new_string":"replacement","reason":"..."}.\n'
        "Rules:\n"
        '- Return {"actions": []} when there is no durable, demonstrated lesson. '
        "Do not invent procedures from a single trivial exchange.\n"
        "- Prefer patching an existing skill over creating a near-duplicate.\n"
        "- Skill names: lowercase letters/digits/hyphens/underscores, <=64 chars. "
        "The frontmatter name must equal the directory name; description <=60 chars.\n"
        "- Patch old_string must occur exactly once in that skill's current SKILL.md.\n"
        f"- At most {MAX_ACTIONS} actions; never include credentials or private paths.\n"
        "- Only skills may be changed (not systemprompt.md).\n"
    )
    user = (
        "## Existing skills in this workspace\n"
        + ("\n\n".join(existing) if existing else "(none)")
        + "\n\n## Recent conversation\n"
        + _transcript(messages, limit)
        + "\n\nReturn the JSON object now."
    )
    return system, user


def _extract_json(raw: str) -> Any:
    text = str(raw or "").strip()
    if text.startswith("```"):
        text = re.sub(r"\A```(?:json)?\s*", "", text)
        text = re.sub(r"\s*```\Z", "", text).strip()
    try:
        return json.loads(text)
    except ValueError:
        start = text.find("{")
        end = text.rfind("}")
        if start < 0 or end <= start:
            raise
        return json.loads(text[start : end + 1])


def _apply_create(root: Path, name: str, content: str, *, tree: bool = False) -> Path | None:
    path = _skill_path(root, name, tree=tree)
    if path is None:
        return None
    if path.is_symlink():
        return None
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")
    return path


def apply_actions(
    actions: Any, workspace: Path, extra_roots: list[Path] | None = None
) -> list[SkillChange]:
    """Validate + apply review actions; return the successfully applied changes."""
    if not isinstance(actions, list):
        return []
    roots: list[tuple[Path, bool]] = [(workspace, True)] + [
        (extra, False) for extra in (extra_roots or []) if extra != workspace
    ]
    changes: list[SkillChange] = []
    for action in actions[:MAX_ACTIONS]:
        if not isinstance(action, dict):
            continue
        op = str(action.get("op") or "").strip().lower()
        name = str(action.get("name") or "").strip()
        reason = _redact(str(action.get("reason") or ""))[:300]
        if not _NAME_RE.match(name):
            continue
        if op == "create":
            content = str(action.get("content") or "")
            if validate_skill_content(name, content):
                continue
            applied: list[str] = []
            for root, tree in roots:
                p = _apply_create(root, name, content, tree=tree)
                if p is not None:
                    applied.append(str(p))
            if applied:
                changes.append(SkillChange("created", name, reason, applied[0]))
        elif op == "patch":
            old = str(action.get("old_string") or "")
            new = str(action.get("new_string") or "")
            if not old or _SECRET_RE.search(new):
                continue
            applied = []
            for root, tree in roots:
                # validate the resulting full content before writing each target
                path = _skill_path(root, name, tree=tree)
                if path is None or not path.is_file() or path.is_symlink():
                    continue
                before = path.read_text(encoding="utf-8")
                if before.count(old) != 1:
                    continue
                after = before.replace(old, new, 1)
                if validate_skill_content(name, after):
                    continue
                path.write_text(after, encoding="utf-8")
                applied.append(str(path))
            if applied:
                changes.append(SkillChange("patched", name, reason, applied[0]))
    return changes


def notice_for(changes: list[SkillChange]) -> str:
    if not changes:
        return ""
    parts = [f"Skill '{c.name}' {c.op}" for c in changes]
    return "💾 Self-improvement review: " + " · ".join(parts)


def learn_from_text(
    *, model: Any, workspace: Path, description: str, extra_roots: list[Path] | None = None
) -> ReviewOutcome:
    """Create/patch a skill from a user description (``/learn``).  Never raises."""
    outcome = ReviewOutcome()
    try:
        text = str(description or "").strip()
        if not text:
            raise ValueError("missing description")
        skills = _existing_skills(workspace)
        existing: list[str] = []
        budget = MAX_SKILL_LIST_CHARS
        for name, content in skills.items():
            block = f"### {name}\n{content[:2_000]}"
            if len(block) > budget:
                break
            existing.append(block)
            budget -= len(block)
        system = (
            "You turn a user's description into a reusable SKILL.md or patch an existing one. "
            'Return STRICT JSON only (no markdown fences): {"actions": [...]}. Each action is '
            'either {"op":"create","name":"kebab-name","content":"---\\nname: kebab-name\\n'
            'description: <=60 chars\\n---\\n# ...","reason":"..."} '
            'or {"op":"patch","name":"existing-name","old_string":"unique existing text",'
            '"new_string":"replacement","reason":"..."}.\n'
            "Rules: skill names lowercase letters/digits/hyphens/underscores <=64 chars; frontmatter "
            "name must equal the skill dir; description <=60 chars; patch old_string must occur "
            f"exactly once; at most {MAX_ACTIONS} actions; never include credentials or private paths.\n"
        )
        user = (
            "## Existing skills in this workspace\n"
            + ("\n\n".join(existing) if existing else "(none)")
            + "\n\n## User description to learn from\n"
            + _redact(text)
            + "\n\nReturn the JSON object now."
        )
        from langchain_core.messages import HumanMessage, SystemMessage

        reply = model.invoke([SystemMessage(content=system), HumanMessage(content=user)])
        usage = getattr(reply, "usage_metadata", None) or {}
        from .llm import cache_read_of

        outcome.prompt_tokens = int(usage.get("input_tokens") or 0)
        outcome.completion_tokens = int(usage.get("output_tokens") or 0)
        outcome.cache_read_tokens = cache_read_of(usage)
        payload = _extract_json(str(getattr(reply, "content", "") or ""))
        actions = payload.get("actions") if isinstance(payload, dict) else None
        outcome.changes = apply_actions(actions, workspace, extra_roots)
        outcome.notice = notice_for(outcome.changes)
    except Exception as exc:
        outcome.error = f"{type(exc).__name__}: {exc}"[:300]
        log.warning("learn failed: %s", outcome.error)
    return outcome


def run_review(
    *, model: Any, workspace: Path, messages: list[Any], extra_roots: list[Path] | None = None
) -> ReviewOutcome:
    """Ask ``model`` for skill updates and apply them.  Never raises."""
    outcome = ReviewOutcome()
    try:
        system, user = build_review_prompt(workspace, messages)
        from langchain_core.messages import HumanMessage, SystemMessage

        reply = model.invoke([SystemMessage(content=system), HumanMessage(content=user)])
        usage = getattr(reply, "usage_metadata", None) or {}
        from .llm import cache_read_of

        outcome.prompt_tokens = int(usage.get("input_tokens") or 0)
        outcome.completion_tokens = int(usage.get("output_tokens") or 0)
        outcome.cache_read_tokens = cache_read_of(usage)
        payload = _extract_json(str(getattr(reply, "content", "") or ""))
        actions = payload.get("actions") if isinstance(payload, dict) else None
        outcome.changes = apply_actions(actions, workspace, extra_roots)
        outcome.notice = notice_for(outcome.changes)
    except Exception as exc:
        outcome.error = f"{type(exc).__name__}: {exc}"[:300]
        log.warning("self-review failed: %s", outcome.error)
    return outcome
