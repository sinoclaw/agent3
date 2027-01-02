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
import secrets
import time
from dataclasses import dataclass, field
from datetime import date, datetime
from difflib import SequenceMatcher
from pathlib import Path
from typing import Any

log = logging.getLogger("agent3.gateway")

MAX_ACTIONS = 3
MAX_SKILL_CHARS = 30_000
MAX_TRANSCRIPT_CHARS = 12_000
MAX_HISTORY_MESSAGES = 16
MAX_SKILL_LIST_CHARS = 20_000
DEFAULT_DAILY_CREATES = 3
SKILL_LEDGER_FILE = ".skill_ledger.jsonl"
SKILL_PENDING_FILE = ".skills_pending.json"
_LEDGER_LOCK = ".skill_ledger.lock"
_NEAR_DUP_NAME_RATIO = 0.82
_NEAR_DUP_DESC_RATIO = 0.60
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


def daily_create_quota(env: dict[str, str] | None = None) -> int:
    """Max new skills per day from automatic self-review (0 = patches only)."""
    raw = (env if env is not None else os.environ).get("AGENT3_SKILL_DAILY_CREATES", "")
    if str(raw).strip() == "":
        return DEFAULT_DAILY_CREATES
    try:
        value = int(str(raw).strip())
    except (TypeError, ValueError):
        return DEFAULT_DAILY_CREATES
    return max(0, min(value, 50))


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


def _all_skill_contents(workspace: Path, extra_roots: list[Path] | None = None) -> dict[str, str]:
    """All known skills (workspace first, then extra roots) name -> markdown text."""
    out = _existing_skills(workspace)
    for root in extra_roots or []:
        extra = _skills_base(Path(root), tree=False)
        if not extra.is_dir():
            continue
        for p in sorted(extra.glob("*/SKILL.md")):
            if p.is_symlink() or p.parent.name in out:
                continue
            try:
                out[p.parent.name] = p.read_text(encoding="utf-8")
            except OSError:
                continue
    return out


def _skill_description(content: str) -> str:
    fm = _frontmatter(content)
    return fm[1].strip() if fm else ""


def _name_tokens(name: str) -> list[str]:
    return [t for t in re.split(r"[-_]+", name.lower()) if t]


def find_similar_skill(
    name: str, description: str, existing: dict[str, str]
) -> tuple[str, str] | None:
    """Return (existing_name, reason) when a create looks like a near-duplicate."""
    norm = name.lower()
    desc = description.lower().strip()
    for other, content in sorted(existing.items()):
        if other == name:
            return other, "same name"
        other_desc = _skill_description(content).lower().strip()
        ratio = SequenceMatcher(None, norm, other.lower()).ratio()
        if ratio >= _NEAR_DUP_NAME_RATIO:
            return other, f"similar name ({ratio:.2f})"
        a, b = _name_tokens(name), _name_tokens(other)
        shared = bool(set(a) & set(b))
        same_prefix = bool(a and b and a[0] == b[0])
        desc_ratio = SequenceMatcher(None, desc, other_desc).ratio() if desc and other_desc else 0.0
        if same_prefix and shared and desc_ratio >= _NEAR_DUP_DESC_RATIO:
            return other, f"same prefix + similar description ({desc_ratio:.2f})"
        if shared and desc_ratio >= 0.85:
            return other, f"similar description ({desc_ratio:.2f})"
    return None


def _ledger_path(root: Path) -> Path:
    return Path(root) / SKILL_LEDGER_FILE


def _ledger_events(root: Path) -> list[dict[str, Any]]:
    path = _ledger_path(root)
    if not path.is_file():
        return []
    out: list[dict[str, Any]] = []
    try:
        for raw_line in path.read_text(encoding="utf-8").splitlines():
            line = raw_line.strip()
            if not line:
                continue
            try:
                doc = json.loads(line)
            except ValueError:
                continue
            if isinstance(doc, dict):
                out.append(doc)
    except OSError:
        return []
    return out


def creates_today(root: Path, day: str | None = None) -> int:
    today = day or date.today().isoformat()
    count = 0
    for event in _ledger_events(root):
        if event.get("op") != "create":
            continue
        ts = str(event.get("date") or "")
        if not ts and event.get("ts"):
            try:
                ts = datetime.fromtimestamp(float(event["ts"])).date().isoformat()
            except (TypeError, ValueError, OSError):
                ts = ""
        if ts == today:
            count += 1
    return count


def _append_ledger(root: Path, event: dict[str, Any]) -> None:
    root = Path(root)
    root.mkdir(parents=True, exist_ok=True)
    path = _ledger_path(root)
    payload = json.dumps(event, ensure_ascii=False, sort_keys=True) + "\n"
    lock_path = root / _LEDGER_LOCK
    try:
        with lock_path.open("a+", encoding="utf-8") as lock_fh:
            try:
                import fcntl

                fcntl.flock(lock_fh.fileno(), fcntl.LOCK_EX)
            except (ImportError, OSError):
                pass
            with path.open("a", encoding="utf-8") as fh:
                fh.write(payload)
            try:
                path.chmod(0o600)
                lock_path.chmod(0o600)
            except OSError:
                pass
            try:
                import fcntl

                fcntl.flock(lock_fh.fileno(), fcntl.LOCK_UN)
            except (ImportError, OSError):
                pass
    except OSError:
        pass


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


def _skill_catalog(contents: dict[str, str], *, budget: int) -> str:
    lines: list[str] = []
    used = 0
    for name, content in sorted(contents.items()):
        desc = _skill_description(content).replace("\n", " ")[:100]
        line = f"- {name}" + (f" — {desc}" if desc else "")
        if used + len(line) + 1 > budget:
            lines.append(f"- ... (+{len(contents) - len(lines)} more; catalog truncated)")
            break
        lines.append(line)
        used += len(line) + 1
    return "\n".join(lines) if lines else "(none)"


def build_review_prompt(
    workspace: Path,
    messages: list[Any],
    *,
    limit: int | None = None,
    extra_roots: list[Path] | None = None,
) -> tuple[str, str]:
    limit = max_transcript_chars() if limit is None else limit
    skills = _all_skill_contents(workspace, extra_roots)
    catalog = _skill_catalog(skills, budget=min(12_000, MAX_SKILL_LIST_CHARS))
    existing: list[str] = []
    budget = max(0, MAX_SKILL_LIST_CHARS - len(catalog) - 64)
    for name, content in sorted(skills.items()):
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
        "- Prefer patching an existing skill over creating a near-duplicate. "
        "Exact-name creates and near-duplicates are rejected; use patch.\n"
        "- Do NOT create skills for behavioral/style rules (tone, emoji, notification "
        "style); those belong in systemprompt/hooks.\n"
        "- Skill names: lowercase letters/digits/hyphens/underscores, <=64 chars. "
        "The frontmatter name must equal the directory name; description <=60 chars.\n"
        "- Patch old_string must occur exactly once in that skill's current SKILL.md.\n"
        f"- At most {MAX_ACTIONS} actions; never include credentials or private paths.\n"
        "- Only skills may be changed (not systemprompt.md).\n"
    )
    user = (
        "## Existing skill catalog (all skills; do not create near-duplicates)\n"
        + catalog
        + "\n\n## Existing skill excerpts\n"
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


def apply_actions(  # noqa: PLR0912, PLR0915
    actions: Any,
    workspace: Path,
    extra_roots: list[Path] | None = None,
    *,
    enforce_guardrails: bool = True,
) -> list[SkillChange]:
    """Validate + apply review actions; return the successfully applied changes.

    Guardrails (for automatic self-review): exact-name and near-duplicate creates are
    rejected (use patch), and new skills per day are capped by
    ``AGENT3_SKILL_DAILY_CREATES`` (default 3). All applied changes append a JSON line
    to ``.skill_ledger.jsonl`` in the user library (or workspace when no extra root).
    """
    if not isinstance(actions, list):
        return []
    roots: list[tuple[Path, bool]] = [(workspace, True)] + [
        (extra, False) for extra in (extra_roots or []) if extra != workspace
    ]
    existing = _all_skill_contents(workspace, extra_roots)
    ledger_root = Path(extra_roots[0]) if extra_roots else Path(workspace)
    quota = daily_create_quota()
    created_today = creates_today(ledger_root)
    revoked: set[str] = set()
    locked: set[str] = set()
    guard_created = False
    if enforce_guardrails:
        try:
            from ..infra import config
            from .skills import locked_skill_names, read_revoked

            revoked = set(read_revoked(ledger_root))
            locked = set(locked_skill_names(ledger_root))
            guard_created = config.guard_agent_created_skills()
        except Exception:
            revoked = set()
            locked = set()
            guard_created = False
    changes: list[SkillChange] = []

    def _log_change(op: str, name: str, reason: str) -> None:
        _append_ledger(
            ledger_root,
            {
                "ts": round(time.time(), 3),
                "date": date.today().isoformat(),
                "op": op,
                "name": name,
                "reason": reason,
            },
        )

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
            if guard_created:
                from . import skill_guard

                scan = skill_guard.scan_skill_content(name, content)
                new_findings = skill_guard.introduced_findings(None, scan, "", content)
                if any(f.get("severity") == "critical" for f in new_findings):
                    log.info("self-review skipped create %r: skills_guard dangerous", name)
                    continue
            if enforce_guardrails:
                if name in locked:
                    log.info("self-review skipped create %r: skill is locked", name)
                    continue
                if name in revoked:
                    log.info("self-review skipped create %r: skill is revoked", name)
                    continue
                if name in existing:
                    log.info(
                        "self-review skipped create %r: skill already exists (use patch)", name
                    )
                    continue
                duplicate = find_similar_skill(name, _skill_description(content), existing)
                if duplicate is not None:
                    other, why = duplicate
                    log.info(
                        "self-review skipped create %r: near-duplicate of %r (%s)",
                        name,
                        other,
                        why,
                    )
                    continue
                if created_today >= quota:
                    log.info(
                        "self-review skipped create %r: daily create quota (%d) reached",
                        name,
                        quota,
                    )
                    continue
            applied: list[str] = []
            for root, tree in roots:
                p = _apply_create(root, name, content, tree=tree)
                if p is not None:
                    applied.append(str(p))
            if applied:
                existing[name] = content
                if enforce_guardrails:
                    created_today += 1
                _log_change("create", name, reason)
                changes.append(SkillChange("created", name, reason, applied[0]))
        elif op == "patch":
            if enforce_guardrails and name in locked:
                log.info("self-review skipped patch %r: skill is locked", name)
                continue
            old = str(action.get("old_string") or "")
            new = str(action.get("new_string") or "")
            if not old or _SECRET_RE.search(new):
                continue
            applied = []
            updated_content = ""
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
                if guard_created:
                    from . import skill_guard

                    before_scan = skill_guard.scan_skill_content(name, before)
                    after_scan = skill_guard.scan_skill_content(name, after)
                    new_findings = skill_guard.introduced_findings(
                        before_scan, after_scan, before, after
                    )
                    if any(f.get("severity") == "critical" for f in new_findings):
                        log.info("self-review skipped patch %r: skills_guard dangerous", name)
                        continue
                path.write_text(after, encoding="utf-8")
                applied.append(str(path))
                updated_content = after
            if applied:
                if updated_content:
                    existing[name] = updated_content
                _log_change("patch", name, reason)
                changes.append(SkillChange("patched", name, reason, applied[0]))
    return changes


def _pending_path(root: Path) -> Path:
    return root / SKILL_PENDING_FILE


def _read_pending(root: Path) -> list[dict[str, Any]]:
    path = _pending_path(root)
    if not path.is_file():
        return []
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    return [item for item in doc if isinstance(item, dict)] if isinstance(doc, list) else []


def _write_pending(root: Path, entries: list[dict[str, Any]]) -> None:
    path = _pending_path(root)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(entries[-50:], ensure_ascii=False, indent=2), encoding="utf-8")
    try:
        tmp.chmod(0o600)
    except OSError:
        pass
    tmp.replace(path)


def stage_actions(
    actions: Any,
    workspace: Path,
    extra_roots: list[Path] | None = None,
    *,
    source: str = "self-review",
    enforce_guardrails: bool = True,
) -> dict[str, Any]:
    """Stage skill actions for explicit approval (skills.write_approval)."""
    clean = [a for a in actions if isinstance(a, dict)] if isinstance(actions, list) else []
    if not clean:
        return {"id": "", "staged": 0, "names": []}
    root = Path(extra_roots[0]) if extra_roots else Path(workspace)
    pending_id = f"pend-{int(time.time() * 1000)}-{secrets.token_hex(2)}"
    entries = _read_pending(root)
    names = [str(a.get("name") or "") for a in clean]
    entries.append(
        {
            "id": pending_id,
            "ts": round(time.time(), 3),
            "source": source,
            "workspace": str(Path(workspace)),
            "extra_roots": [str(p) for p in (extra_roots or [])],
            "actions": clean,
            "enforce_guardrails": bool(enforce_guardrails),
        }
    )
    _write_pending(root, entries)
    return {"id": pending_id, "staged": len(clean), "names": names}


def list_pending(root: Path | str) -> list[dict[str, Any]]:
    entries = _read_pending(Path(root).expanduser())
    out: list[dict[str, Any]] = []
    for item in entries:
        actions = item.get("actions") if isinstance(item.get("actions"), list) else []
        out.append(
            {
                "id": item.get("id", ""),
                "ts": item.get("ts"),
                "source": item.get("source", ""),
                "workspace": item.get("workspace", ""),
                "count": len(actions),
                "actions": [
                    {
                        "op": a.get("op", ""),
                        "name": a.get("name", ""),
                        "reason": a.get("reason", ""),
                    }
                    for a in actions
                    if isinstance(a, dict)
                ],
            }
        )
    return out


def get_pending(root: Path | str, pending_id: str) -> dict[str, Any] | None:
    for item in _read_pending(Path(root).expanduser()):
        if str(item.get("id")) == str(pending_id):
            return item
    return None


def approve_pending(root: Path | str, pending_id: str) -> dict[str, Any]:
    base = Path(root).expanduser()
    entries = _read_pending(base)
    item = next((e for e in entries if str(e.get("id")) == str(pending_id)), None)
    if item is None:
        raise ValueError(f"pending skill action not found: {pending_id!r}")
    workspace = Path(str(item.get("workspace") or base))
    extra_roots = [Path(str(p)) for p in item.get("extra_roots") or []]
    changes = apply_actions(
        item.get("actions"),
        workspace,
        extra_roots,
        enforce_guardrails=bool(item.get("enforce_guardrails", True)),
    )
    entries = [e for e in entries if str(e.get("id")) != str(pending_id)]
    _write_pending(base, entries)
    try:
        _append_ledger(
            base,
            {
                "ts": round(time.time(), 3),
                "date": date.today().isoformat(),
                "op": "approve_pending",
                "pending_id": str(pending_id),
                "actions": [{"op": c.op, "name": c.name, "reason": c.reason} for c in changes],
            },
        )
    except OSError:
        pass
    return {
        "id": str(pending_id),
        "changes": [
            {"op": c.op, "name": c.name, "reason": c.reason, "path": c.path} for c in changes
        ],
        "approved": len(changes),
    }


def reject_pending(root: Path | str, pending_id: str) -> dict[str, Any]:
    base = Path(root).expanduser()
    entries = _read_pending(base)
    kept = [e for e in entries if str(e.get("id")) != str(pending_id)]
    if len(kept) == len(entries):
        raise ValueError(f"pending skill action not found: {pending_id!r}")
    removed = next(e for e in entries if str(e.get("id")) == str(pending_id))
    _write_pending(base, kept)
    try:
        _append_ledger(
            base,
            {
                "ts": round(time.time(), 3),
                "date": date.today().isoformat(),
                "op": "reject_pending",
                "pending_id": str(pending_id),
                "actions": [
                    {"op": a.get("op", ""), "name": a.get("name", "")}
                    for a in removed.get("actions") or []
                    if isinstance(a, dict)
                ],
            },
        )
    except OSError:
        pass
    return {"id": str(pending_id), "rejected": 1}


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
        from ..infra import config as _cfg

        if _cfg.write_approval_skills():
            staged = stage_actions(
                actions,
                workspace,
                extra_roots,
                source="learn",
                enforce_guardrails=False,
            )
            if staged["staged"]:
                outcome.notice = (
                    f"⏳ Skill changes staged {staged['id']}: "
                    f"{', '.join(staged['names'])} — run "
                    f"`agent3 skills pending approve {staged['id']}`"
                )
        else:
            outcome.changes = apply_actions(
                actions, workspace, extra_roots, enforce_guardrails=False
            )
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
        system, user = build_review_prompt(workspace, messages, extra_roots=extra_roots)
        from langchain_core.messages import HumanMessage, SystemMessage

        reply = model.invoke([SystemMessage(content=system), HumanMessage(content=user)])
        usage = getattr(reply, "usage_metadata", None) or {}
        from .llm import cache_read_of

        outcome.prompt_tokens = int(usage.get("input_tokens") or 0)
        outcome.completion_tokens = int(usage.get("output_tokens") or 0)
        outcome.cache_read_tokens = cache_read_of(usage)
        payload = _extract_json(str(getattr(reply, "content", "") or ""))
        actions = payload.get("actions") if isinstance(payload, dict) else None
        from ..infra import config as _cfg

        if _cfg.write_approval_skills():
            staged = stage_actions(actions, workspace, extra_roots, source="self-review")
            if staged["staged"]:
                outcome.notice = (
                    f"⏳ Self-improvement review staged {staged['id']}: "
                    f"{', '.join(staged['names'])} — run "
                    f"`agent3 skills pending approve {staged['id']}`"
                )
        else:
            outcome.changes = apply_actions(actions, workspace, extra_roots)
            outcome.notice = notice_for(outcome.changes)
    except Exception as exc:
        outcome.error = f"{type(exc).__name__}: {exc}"[:300]
        log.warning("self-review failed: %s", outcome.error)
    return outcome
