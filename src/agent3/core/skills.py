"""Hermes-compatible skills: discovery, search, validation and local install.

A skill is a directory with ``SKILL.md`` (YAML frontmatter + markdown body) and optional
supporting files (``references/``, ``scripts/``, ``templates/``, ``assets/``).  The same
format Hermes uses, including Hermes' habit of a frontmatter ``name`` that differs from the
directory name — installs land under the frontmatter name so the skills middleware sees a
consistent directory.

Installed skills go to the user library (``~/.agent3/skills``) by default; every session
workspace is overlaid with that library (missing files only — agent edits are never
overwritten), so an installed skill becomes visible to new AND existing sessions without
restarting the gateway.
"""

from __future__ import annotations

import ast
import hashlib
import json
import logging
import os
import re
import secrets
import shutil
import subprocess
import tarfile
import tempfile
import time
import urllib.parse
import urllib.request
from collections import deque
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import datetime
from difflib import SequenceMatcher, unified_diff
from pathlib import Path
from typing import Any

_LOG = logging.getLogger(__name__)

FRONT_RE = re.compile(r"\A---\s*\n(.*?)\n---\s*\n?(.*)\Z", re.S)
NAME_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")
MAX_FILES = 200
MAX_BYTES = 5_000_000
SKIP_PARTS = frozenset({".git", "__pycache__", ".DS_Store", "node_modules", ".pytest_cache"})
MANIFEST_FILE = ".manifest.json"
SKILL_AUDIT_FILE = "skills-audit.jsonl"
DISABLED_FILE = ".disabled.json"
REVOKED_FILE = ".revoked.json"
USAGE_FILE = ".usage.json"
CURATOR_LEDGER = ".curator.jsonl"
CURATOR_STATE_FILE = ".curator_state.json"
_OVERLAY_EDITED = "<edited>"
MAX_DOWNLOAD_BYTES = 2_000_000
_REMOTE_TIMEOUT_SECONDS = 20
SECRET_RE = re.compile(
    r"(sk-[A-Za-z0-9]{20,}|ghp_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,}"
    r"|AKIA[0-9A-Z]{16}|-----BEGIN (?:RSA |OPENSSH |EC )?PRIVATE KEY-----)"
)


def skill_trust_level(origin: str = "", source: str = "") -> str:
    """Classify a library skill with the Hermes trust tiers.

    ``builtin`` (shipped with the runtime) is never scanned; ``user-created``
    (no install provenance) and ``agent-created`` are not audit-gated either.
    Only installed ``community`` / ``trusted`` skills are scanned by
    ``skills audit``; this matches Hermes' hub-install audit scope.
    """
    o = str(origin or "").strip().lower()
    s = str(source or "").strip().lower()
    if o in {"builtin", "bundled", "hermes-bundled", "official"}:
        return "builtin"
    if o in {"agent-created", "agent", "curator", "self-review"} or o.startswith("agent-created:"):
        return "agent-created"
    try:
        from ..vendor.hermes_guard import TRUSTED_REPOS
    except Exception:
        TRUSTED_REPOS = set()
    candidate = f"{o} {s}"
    for repo in TRUSTED_REPOS:
        pattern = r"(?:^|[:/\s])" + re.escape(repo.lower()) + r"(?:$|[:/\s])"
        if re.search(pattern, candidate):
            return "trusted"
    if (
        o.startswith("hub:")
        or o in {"remote", "community", "external", "installed"}
        or s.startswith(("http://", "https://", "git@"))
        or s.endswith(".git")
    ):
        return "community"
    return "user-created"


@dataclass
class SkillInfo:
    name: str
    description: str
    path: Path  # SKILL.md
    root: Path  # skill directory
    tags: tuple[str, ...] = ()
    body: str = ""
    source: str = ""


@dataclass
class InstallResult:
    name: str
    source: Path
    destination: Path
    files: list[str] = field(default_factory=list)
    bytes: int = 0
    source_ref: str = ""


def _audit_source(source: str) -> str:
    """Sanitize an install source for the audit log (drop URL query/userinfo)."""
    text = str(source or "")
    if "://" not in text:
        return text[:500]
    try:
        parts = urllib.parse.urlsplit(text)
        host = parts.hostname or ""
        if parts.port:
            host = f"{host}:{parts.port}"
        return urllib.parse.urlunsplit((parts.scheme, host, parts.path, "", ""))[:500]
    except ValueError:
        return text.split("?", 1)[0][:500]


def append_skill_audit(
    home: Path | str,
    action: str,
    skill_name: str,
    *,
    source: str = "",
    trust_level: str = "",
    verdict: str = "",
    detail: str = "",
) -> None:
    """Append one JSONL security-audit row for an install/publish outcome (best-effort)."""
    path = Path(home).expanduser() / SKILL_AUDIT_FILE
    record = {
        "ts": datetime.now().astimezone().isoformat(timespec="seconds"),
        "action": action,
        "skill": skill_name,
        "source": _audit_source(source),
        "trust_level": trust_level,
        "verdict": verdict,
        "detail": str(detail or "")[:500],
    }
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        fd = os.open(path, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600)
        with os.fdopen(fd, "a", encoding="utf-8") as handle:
            handle.write(json.dumps(record, ensure_ascii=False) + "\n")
        path.chmod(0o600)
    except OSError as exc:
        _LOG.warning("skill audit write failed (%s): %s", path, exc)


def _parse_audit_cutoff(value: str, flag: str) -> datetime:
    """Parse an ISO date/time cutoff; naive values use the local timezone."""
    try:
        cutoff = datetime.fromisoformat(str(value))
    except ValueError as exc:
        raise ValueError(f"invalid {flag} ISO date/time: {value!r}") from exc
    if cutoff.tzinfo is None:
        cutoff = cutoff.replace(tzinfo=datetime.now().astimezone().tzinfo)
    return cutoff


def _audit_cutoffs(since: str | None, until: str | None) -> tuple[datetime | None, datetime | None]:
    """Parse the since/until pair and reject a reversed time window."""
    since_cutoff = _parse_audit_cutoff(since, "--since") if since else None
    until_cutoff = _parse_audit_cutoff(until, "--until") if until else None
    if since_cutoff and until_cutoff and until_cutoff < since_cutoff:
        raise ValueError("--until must be >= --since")
    return since_cutoff, until_cutoff


def _audit_row_matches(
    row: dict[str, Any],
    *,
    action: str | None,
    skill_name: str | None,
    verdict: str | None,
    since_cutoff: datetime | None,
    until_cutoff: datetime | None,
) -> bool:
    """Single filter predicate shared by audit reads and stats."""
    if action and str(row.get("action") or "").upper() != str(action).upper():
        return False
    if skill_name and str(row.get("skill") or "") != str(skill_name):
        return False
    if verdict and str(row.get("verdict") or "").upper() != str(verdict).upper():
        return False
    if since_cutoff is None and until_cutoff is None:
        return True
    try:
        row_ts = datetime.fromisoformat(str(row.get("ts") or ""))
    except ValueError:
        return False
    if row_ts.tzinfo is None:
        row_ts = row_ts.replace(tzinfo=datetime.now().astimezone().tzinfo)
    if since_cutoff is not None and row_ts < since_cutoff:
        return False
    return not (until_cutoff is not None and row_ts > until_cutoff)


def skill_audit_stats(
    home: Path | str,
    *,
    action: str | None = None,
    skill_name: str | None = None,
    verdict: str | None = None,
    since: str | None = None,
    until: str | None = None,
) -> dict[str, Any]:
    """Count valid audit rows (and BLOCKED rows) without loading the whole file."""
    path = Path(home).expanduser() / SKILL_AUDIT_FILE
    total = 0
    blocked = 0
    invalid = 0
    actions: dict[str, int] = {}
    verdicts: dict[str, int] = {}
    since_cutoff, until_cutoff = _audit_cutoffs(since, until)
    if not path.is_file():
        return {"rows": 0, "blocked": 0, "invalid": 0, "actions": {}, "verdicts": {}}
    try:
        with path.open(encoding="utf-8", errors="replace") as handle:
            for line in handle:
                try:
                    row = json.loads(line)
                except ValueError:
                    invalid += 1
                    continue
                if not isinstance(row, dict):
                    invalid += 1
                    continue
                if not _audit_row_matches(
                    row,
                    action=action,
                    skill_name=skill_name,
                    verdict=verdict,
                    since_cutoff=since_cutoff,
                    until_cutoff=until_cutoff,
                ):
                    continue
                total += 1
                action_name = str(row.get("action") or "")
                if action_name:
                    actions[action_name] = actions.get(action_name, 0) + 1
                if action_name == "BLOCKED":
                    blocked += 1
                verdict_name = str(row.get("verdict") or "")
                if verdict_name:
                    verdicts[verdict_name] = verdicts.get(verdict_name, 0) + 1
    except OSError as exc:
        _LOG.warning("skill audit stats read failed (%s): %s", path, exc)
        return {"rows": 0, "blocked": 0, "invalid": 0, "actions": {}, "verdicts": {}}
    return {
        "rows": total,
        "blocked": blocked,
        "invalid": invalid,
        "actions": actions,
        "verdicts": verdicts,
    }


def read_skill_audit(
    home: Path | str,
    *,
    limit: int = 20,
    action: str | None = None,
    skill_name: str | None = None,
    verdict: str | None = None,
    since: str | None = None,
    until: str | None = None,
) -> list[dict[str, Any]]:
    """Return up to ``limit`` most recent skills-audit rows (newest first).

    Optional action / skill / verdict / since / until filters apply before the limit.
    """
    path = Path(home).expanduser() / SKILL_AUDIT_FILE
    since_cutoff, until_cutoff = _audit_cutoffs(since, until)
    if not path.is_file():
        return []
    limit = max(1, int(limit))
    rows: deque[dict[str, Any]] = deque(maxlen=limit)
    try:
        with path.open(encoding="utf-8", errors="replace") as handle:
            for line in handle:
                try:
                    row = json.loads(line)
                except ValueError:
                    continue
                if not isinstance(row, dict):
                    continue
                if not _audit_row_matches(
                    row,
                    action=action,
                    skill_name=skill_name,
                    verdict=verdict,
                    since_cutoff=since_cutoff,
                    until_cutoff=until_cutoff,
                ):
                    continue
                rows.append(row)
    except OSError as exc:
        _LOG.warning("skill audit read failed (%s): %s", path, exc)
        return []
    return list(reversed(rows))


def _parse_meta(skill_md: Path) -> tuple[dict[str, Any], str]:
    text = skill_md.read_text(encoding="utf-8", errors="replace")
    m = FRONT_RE.match(text)
    if not m:
        raise ValueError(f"{skill_md}: missing YAML frontmatter (--- ... ---)")
    import yaml

    try:
        meta = yaml.safe_load(m.group(1))
    except Exception as exc:
        raise ValueError(f"{skill_md}: invalid YAML frontmatter: {exc}") from exc
    if not isinstance(meta, dict):
        raise ValueError(f"{skill_md}: frontmatter must be a mapping")
    return meta, m.group(2)


def _tags(meta: dict[str, Any]) -> tuple[str, ...]:
    out: list[str] = []
    raw = meta.get("tags")
    if isinstance(raw, list):
        out.extend(str(x) for x in raw)
    meta_block = meta.get("metadata")
    if isinstance(meta_block, dict):
        inner = meta_block.get("hermes")
        if isinstance(inner, dict) and isinstance(inner.get("tags"), list):
            out.extend(str(x) for x in inner["tags"])
    seen: list[str] = []
    for t in out:
        if t and t not in seen:
            seen.append(t)
    return tuple(seen)


_SKILL_TEMPLATE_RE = re.compile(
    r"\$\{(?P<var>AGENT3_SKILL_DIR|HERMES_SKILL_DIR|AGENT3_SESSION_ID|HERMES_SESSION_ID)\}"
)


def render_skill_templates(text: str, skill_dir: Path | str, session_id: str | None = None) -> str:
    """Expand supported skill template variables in ``text``."""
    base = str(Path(skill_dir).expanduser())

    def _repl(match: re.Match[str]) -> str:
        var = match.group("var")
        if var in {"AGENT3_SKILL_DIR", "HERMES_SKILL_DIR"}:
            return base
        if session_id is None:
            return match.group(0)
        return str(session_id)

    return _SKILL_TEMPLATE_RE.sub(_repl, text)


def load_skill(skill_dir_or_md: Path | str) -> SkillInfo:
    """Parse and validate one skill directory (or its SKILL.md)."""
    p = Path(skill_dir_or_md).expanduser()
    skill_md = p if p.is_file() and p.name == "SKILL.md" else p / "SKILL.md"
    if not skill_md.is_file():
        raise ValueError(f"{p}: no SKILL.md")
    meta, body = _parse_meta(skill_md)
    name = str(meta.get("name") or "").strip()
    description = str(meta.get("description") or "").strip()
    if not name:
        raise ValueError(f"{skill_md}: frontmatter missing required 'name'")
    if not NAME_RE.match(name):
        raise ValueError(f"{skill_md}: invalid skill name {name!r} (lowercase letters/digits/-/_)")
    if not description:
        raise ValueError(f"{skill_md}: frontmatter missing required 'description'")
    if len(description) > 2000:
        raise ValueError(f"{skill_md}: description too long ({len(description)} chars; max 2000)")
    return SkillInfo(
        name=name,
        description=description,
        path=skill_md,
        root=skill_md.parent,
        tags=_tags(meta),
        body=body,
        source=str(skill_md.parent),
    )


def find_skill_source(value: Path | str) -> Path:
    """Resolve ``value`` (skill dir, SKILL.md, or a tree containing exactly one skill) to a dir."""
    p = Path(value).expanduser()
    if p.is_file():
        if p.name == "SKILL.md":
            return p.parent
        raise ValueError(f"{p}: not a SKILL.md")
    if not p.is_dir():
        raise ValueError(f"{p}: no such directory")
    if (p / "SKILL.md").is_file():
        return p
    found: list[Path] = []
    for skill_md in sorted(p.rglob("SKILL.md")):
        if any(part in SKIP_PARTS for part in skill_md.relative_to(p).parts):
            continue
        found.append(skill_md.parent)
    if not found:
        raise ValueError(f"{p}: no SKILL.md found")
    if len(found) > 1:
        rel = ", ".join(str(x.relative_to(p)) for x in found[:8])
        more = f" (+{len(found) - 8} more)" if len(found) > 8 else ""
        raise ValueError(
            f"{p}: found {len(found)} skills — pass one skill directory instead: {rel}{more}"
        )
    return found[0]


def iter_skills(root: Path | str, *, max_depth: int = 6) -> list[SkillInfo]:
    """All parseable skills under ``root`` (invalid SKILL.md files are skipped)."""
    base = Path(root).expanduser()
    if not base.is_dir():
        return []
    out: list[SkillInfo] = []
    for skill_md in sorted(base.rglob("SKILL.md")):
        rel_parts = skill_md.relative_to(base).parts
        if any(part in SKIP_PARTS or part.startswith(".") for part in rel_parts):
            continue
        if len(rel_parts) > max_depth:
            continue
        try:
            info = load_skill(skill_md.parent)
        except ValueError:
            continue
        info.source = str(base)
        out.append(info)
    return out


def search_skills(
    query: str,
    sources: Sequence[Path | str],
    *,
    limit: int = 50,
) -> list[SkillInfo]:
    """Case-insensitive AND search over name/description/tags/body across local sources."""
    tokens = [t for t in str(query or "").lower().split() if t]
    hits: list[SkillInfo] = []
    seen: set[tuple[str, str]] = set()
    for src in sources:
        for info in iter_skills(src):
            key = (info.name, str(info.root))
            if key in seen:
                continue
            seen.add(key)
            if tokens:
                hay = " ".join(
                    [info.name, info.description, " ".join(info.tags), info.body]
                ).lower()
                if not all(tok in hay for tok in tokens):
                    continue
            hits.append(info)
    hits.sort(key=lambda s: (s.name.lower(), s.source, str(s.root)))
    return hits[: max(0, int(limit))]


def _check_tree(skill_dir: Path) -> None:
    files = 0
    total = 0
    for path in sorted(skill_dir.rglob("*")):
        rel = path.relative_to(skill_dir)
        if any(part in SKIP_PARTS for part in rel.parts):
            continue
        if path.is_symlink():
            raise ValueError(f"{path}: symlinks are not allowed in a skill")
        if path.is_file():
            files += 1
            total += path.stat().st_size
            if files > MAX_FILES:
                raise ValueError(f"{skill_dir}: too many files (max {MAX_FILES})")
            if total > MAX_BYTES:
                raise ValueError(f"{skill_dir}: too large ({total} bytes; max {MAX_BYTES})")


def _file_digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _overlay_payload(
    src: Path, skill_dir: Path, *, template_vars: bool, session_id: str | None
) -> tuple[str, bytes | None]:
    """Return (content hash, expanded bytes) for a skill file about to be copied."""
    if template_vars and src.name == "SKILL.md":
        try:
            text = src.read_text(encoding="utf-8", errors="replace")
        except OSError:
            return _file_digest(src), None
        payload = render_skill_templates(text, skill_dir, session_id).encode("utf-8")
        return hashlib.sha256(payload).hexdigest(), payload
    return _file_digest(src), None


def _write_overlay_payload(src: Path, dst: Path, payload: bytes | None) -> None:
    dst.parent.mkdir(parents=True, exist_ok=True)
    if payload is None:
        shutil.copy2(src, dst)
        return
    dst.write_bytes(payload)
    try:
        shutil.copystat(src, dst)
    except OSError:
        pass


def skill_digest(skill_dir: Path | str) -> str:
    """Content hash of a skill directory (relative paths + file bytes; hidden/cache files skipped)."""
    root = Path(skill_dir)
    h = hashlib.sha256()
    for path in sorted(root.rglob("*")):
        rel = path.relative_to(root)
        if any(part in SKIP_PARTS or part.startswith(".") for part in rel.parts):
            continue
        if path.is_symlink() or not path.is_file():
            continue
        h.update(rel.as_posix().encode("utf-8"))
        h.update(b"\0")
        h.update(path.read_bytes())
        h.update(b"\0")
    return h.hexdigest()


def manifest_path(root: Path | str) -> Path:
    return Path(root).expanduser() / MANIFEST_FILE


def read_manifest(root: Path | str) -> dict[str, dict[str, str]]:
    """``{skill_name: {hash, source, origin}}`` for a skill library; missing/broken = {}."""
    path = manifest_path(root)
    if not path.is_file():
        return {}
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    raw = doc.get("skills") if isinstance(doc, dict) else doc
    if not isinstance(raw, dict):
        return {}
    out: dict[str, dict[str, str]] = {}
    for name, entry in raw.items():
        if isinstance(entry, str):
            out[str(name)] = {"hash": entry, "source": "", "origin": ""}
        elif isinstance(entry, dict):
            out[str(name)] = {
                "hash": str(entry.get("hash") or ""),
                "source": str(entry.get("source") or ""),
                "origin": str(entry.get("origin") or ""),
            }
    return out


def write_manifest(root: Path | str, entries: dict[str, dict[str, str]]) -> None:
    path = manifest_path(root)
    path.parent.mkdir(parents=True, exist_ok=True)
    data = {
        "version": 1,
        "skills": {name: entries[name] for name in sorted(entries)},
    }
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    try:
        tmp.chmod(0o600)
    except OSError:
        pass
    tmp.replace(path)


def record_skill_manifest(
    root: Path | str,
    name: str,
    skill_dir: Path | str,
    *,
    source: str = "",
    origin: str = "",
) -> None:
    entries = read_manifest(root)
    entries[name] = {
        "hash": skill_digest(skill_dir),
        "source": str(source),
        "origin": str(origin),
    }
    write_manifest(root, entries)


def list_modified_skills(root: Path | str) -> list[dict[str, str]]:
    """Manifest-tracked skills whose on-disk content differs from (or is missing vs) the record."""
    base = Path(root).expanduser()
    out: list[dict[str, str]] = []
    for name, entry in sorted(read_manifest(base).items()):
        skill_dir = base / name
        current = skill_digest(skill_dir) if skill_dir.is_dir() else ""
        status = (
            "missing"
            if not skill_dir.is_dir()
            else ("clean" if current == entry.get("hash") else "modified")
        )
        out.append(
            {
                "name": name,
                "status": status,
                "origin": entry.get("origin", ""),
                "source": entry.get("source", ""),
                "hash": current,
            }
        )
    return out


def reset_skill_manifest(root: Path | str, name: str) -> bool:
    """Drop one manifest entry (future syncs re-baseline this skill); True if it existed."""
    entries = read_manifest(root)
    if name not in entries:
        return False
    del entries[name]
    write_manifest(root, entries)
    return True


def _load_overlay_seed(path: Path) -> dict[str, str]:
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    files = doc.get("files") if isinstance(doc, dict) else None
    return {str(k): str(v) for k, v in files.items()} if isinstance(files, dict) else {}


def _save_overlay_seed(path: Path, files: dict[str, str]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(
        json.dumps({"files": files}, ensure_ascii=False, indent=2, sort_keys=True),
        encoding="utf-8",
    )
    tmp.replace(path)


def sync_skill_overlay(
    ws_skills: Path | str,
    source: Path | str,
    seed_path: Path | str,
    *,
    disabled: set[str] | None = None,
    template_vars: bool = False,
    session_id: str | None = None,
) -> dict[str, int]:
    """Overlay the user skill library into a session workspace, upgrade-safe per file.

    New files are copied; an existing workspace file that still matches the hash we last
    copied is refreshed when the library changes; agent-edited files are preserved; a
    pre-existing workspace file with no seed (e.g. a builtin skill seeded from ``self/``)
    is never overwritten. Disabled skills are skipped, and a pristine workspace copy of a
    disabled skill is removed (agent-edited copies are preserved).
    """
    ws_root = Path(ws_skills)
    src_root = Path(source).expanduser()
    seed_file = Path(seed_path)
    disabled_set = read_disabled(src_root) if disabled is None else disabled
    revoked_set = set(read_revoked(src_root))
    blocked = disabled_set | revoked_set
    stats = {
        "copied": 0,
        "updated": 0,
        "skipped": 0,
        "edited": 0,
        "disabled": 0,
        "revoked": 0,
    }
    if not src_root.is_dir():
        return stats
    seed = _load_overlay_seed(seed_file)
    for info in iter_skills(src_root):
        rel_skill = info.root.relative_to(src_root)
        if info.name in blocked:
            removed = False
            for src in sorted(info.root.rglob("*")):
                rel = src.relative_to(info.root)
                if any(part in SKIP_PARTS or part.startswith(".") for part in rel.parts):
                    continue
                if src.is_symlink() or not src.is_file():
                    continue
                key = (rel_skill / rel).as_posix()
                dst = ws_root / key
                if not dst.exists() or dst.is_symlink():
                    continue
                dst_hash = _file_digest(dst)
                src_hash, _ = _overlay_payload(
                    src,
                    ws_root / rel_skill,
                    template_vars=template_vars,
                    session_id=session_id,
                )
                if dst_hash == src_hash or seed.get(key) == dst_hash:
                    dst.unlink()
                    seed.pop(key, None)
                    removed = True
                else:
                    seed[key] = _OVERLAY_EDITED
                    stats["edited"] += 1
            if removed:
                stats["revoked" if info.name in revoked_set else "disabled"] += 1
                skill_ws = ws_root / rel_skill
                if skill_ws.is_dir():
                    dirs = [p for p in skill_ws.rglob("*") if p.is_dir()]
                    for directory in [*sorted(dirs, reverse=True), skill_ws]:
                        try:
                            directory.rmdir()
                        except OSError:
                            pass
            continue
        for src in sorted(info.root.rglob("*")):
            rel = src.relative_to(info.root)
            if any(part in SKIP_PARTS or part.startswith(".") for part in rel.parts):
                continue
            if src.is_symlink() or not src.is_file():
                continue
            key = (rel_skill / rel).as_posix()
            dst = ws_root / key
            src_hash, payload = _overlay_payload(
                src,
                ws_root / rel_skill,
                template_vars=template_vars,
                session_id=session_id,
            )
            if not dst.exists():
                _write_overlay_payload(src, dst, payload)
                seed[key] = src_hash
                stats["copied"] += 1
                continue
            dst_hash = _file_digest(dst)
            if dst_hash == src_hash:
                seed[key] = src_hash
                stats["skipped"] += 1
            elif seed.get(key) == dst_hash:
                _write_overlay_payload(src, dst, payload)
                seed[key] = src_hash
                stats["updated"] += 1
            elif key not in seed:
                # legacy/builtin/agent-created workspace file: user library never clobbers it
                stats["skipped"] += 1
            else:
                if seed.get(key) != _OVERLAY_EDITED:
                    stats["edited"] += 1
                seed[key] = _OVERLAY_EDITED
                stats["skipped"] += 1
    _save_overlay_seed(seed_file, seed)
    return stats


def _is_remote_skill_url(source: str) -> bool:
    if not source.startswith(("http://", "https://")):
        return False
    path = urllib.parse.urlparse(source).path.lower()
    return path.endswith((".md", ".markdown"))


def _is_git_source(source: str) -> bool:
    if _is_remote_skill_url(source):
        return False
    return source.startswith(
        ("git@", "ssh://", "http://", "https://", "git://", "file://")
    ) or source.endswith(".git")


def _split_source_subdir(source: str) -> tuple[str, str | None]:
    marker = "#subdir="
    if marker not in source:
        return source, None
    base, sub = source.split(marker, 1)
    sub = sub.strip().strip("/")
    if not sub:
        raise ValueError("empty #subdir= in skill source")
    p = Path(sub)
    if p.is_absolute() or ".." in p.parts:
        raise ValueError("skill source #subdir= must be a relative path")
    return base, sub


def _materialize_skill_source(source: str, tmp: Path) -> Path:
    """Resolve a local dir / SKILL.md URL / git URL (+ optional #subdir=) to a local dir."""
    base, subdir = _split_source_subdir(source)
    if _is_remote_skill_url(base):
        url_path = urllib.parse.urlparse(base).path.lower()
        if not url_path.endswith((".md", ".markdown")):
            raise ValueError("URL skill source must point to a SKILL.md file")
        dest = tmp / "download"
        dest.mkdir(parents=True, exist_ok=True)
        try:
            with urllib.request.urlopen(base, timeout=_REMOTE_TIMEOUT_SECONDS) as resp:  # noqa: S310
                data = resp.read(MAX_DOWNLOAD_BYTES + 1)
        except Exception as exc:
            raise ValueError(f"skill download failed: {str(exc)[:200]}") from exc
        if len(data) > MAX_DOWNLOAD_BYTES:
            raise ValueError(f"skill download too large (max {MAX_DOWNLOAD_BYTES} bytes)")
        (dest / "SKILL.md").write_bytes(data)
        if subdir:
            raise ValueError("#subdir= is not supported for a direct SKILL.md URL")
        return dest
    if _is_git_source(base):
        repo = tmp / "repo"
        proc = subprocess.run(
            ["git", "clone", "--depth", "1", "--no-tags", "--single-branch", base, str(repo)],
            capture_output=True,
            check=False,
            text=True,
            timeout=120,
        )
        if proc.returncode != 0:
            raise ValueError(f"git clone failed: {(proc.stderr or proc.stdout).strip()[:300]}")
        work = repo
        if subdir:
            target = (work / subdir).resolve()
            try:
                target.relative_to(work.resolve())
            except ValueError:
                raise ValueError("skill source #subdir= escapes the repository") from None
            if not target.is_dir():
                raise ValueError(f"skill source #subdir= not found: {subdir}")
            work = target
        return find_skill_source(work)
    p = Path(base).expanduser()
    if subdir:
        target = (p / subdir).resolve()
        try:
            target.relative_to(p.resolve())
        except ValueError:
            raise ValueError("skill source #subdir= escapes the source directory") from None
        p = target
    return p


def install_skill(
    source: Path | str,
    dest_root: Path | str,
    *,
    force: bool = False,
    manifest: bool = True,
    origin: str = "",
    scan_force: bool | None = None,
) -> InstallResult:
    """Install a local dir/archive, SKILL.md URL, or git URL into the skill library.

    ``force`` replaces an existing install and (unless ``scan_force`` is
    explicitly set) overrides a caution verdict, matching Hermes'
    ``skills install --force``. Internal callers that only need to overwrite
    (update/snapshot replay) pass ``scan_force=False``.
    """
    text = str(source)
    override_caution = force if scan_force is None else scan_force
    if text.startswith(("http://", "https://", "git@", "ssh://", "git://", "file://")):
        with tempfile.TemporaryDirectory(prefix="agent3-skill-src-") as td:
            local = _materialize_skill_source(text, Path(td))
            return _install_local_skill(
                local,
                dest_root,
                force=force,
                scan_force=override_caution,
                manifest=manifest,
                origin=origin,
                source_label=text,
            )
    return _install_local_skill(
        source,
        dest_root,
        force=force,
        scan_force=override_caution,
        manifest=manifest,
        origin=origin,
    )


def _install_local_skill(
    source: Path | str,
    dest_root: Path | str,
    *,
    force: bool = False,
    scan_force: bool = False,
    manifest: bool = True,
    origin: str = "",
    source_label: str | None = None,
) -> InstallResult:
    """Copy one local skill into ``dest_root/<frontmatter name>/`` (atomic staging, no symlinks)."""
    src_dir = find_skill_source(source)
    info = load_skill(src_dir)
    _check_tree(src_dir)
    from . import skill_guard

    # Local/hub installs are treated as community unless the recorded remote
    # source matches Hermes' trusted-repository allowlist.
    trust = "trusted" if skill_trust_level("", source_label or "") == "trusted" else "community"
    scan = skill_guard.scan_skill(src_dir, source="community", trust_level=trust)
    allowed, reason = skill_guard.install_allowed(scan, trust_level=trust, force=scan_force)
    if not allowed:
        ids = ", ".join(
            str(f.get("pattern_id") or "")
            for f in scan.get("findings", [])
            if f.get("severity") in {"critical", "high"}
        )
        append_skill_audit(
            Path(dest_root).expanduser().parent,
            "BLOCKED",
            info.name,
            source=source_label or str(src_dir),
            trust_level=trust,
            verdict=str(scan.get("verdict") or ""),
            detail=reason,
        )
        raise ValueError(
            f"skill '{info.name}' blocked by security scan: {reason}"
            f" ({ids or scan.get('verdict', 'dangerous')})"
        )
    dest_root = Path(dest_root).expanduser()
    if is_skill_locked(dest_root, info.name):
        append_skill_audit(
            dest_root.parent,
            "BLOCKED",
            info.name,
            source=source_label or str(src_dir),
            trust_level=trust,
            verdict="locked",
            detail="skill is locked",
        )
        raise ValueError(f"skill '{info.name}' is locked; unlock it before reinstalling")
    if info.name in read_revoked(dest_root):
        append_skill_audit(
            dest_root.parent,
            "BLOCKED",
            info.name,
            source=source_label or str(src_dir),
            trust_level=trust,
            verdict="revoked",
            detail="skill is revoked",
        )
        raise ValueError(f"skill '{info.name}' is revoked; unrevoke it before installing")
    dest_root.mkdir(parents=True, exist_ok=True)
    dest = dest_root / info.name
    if dest.exists() and not force:
        raise FileExistsError(
            f"skill '{info.name}' already exists at {dest} (use --force to replace)"
        )
    stage = Path(tempfile.mkdtemp(prefix=f".{info.name}.tmp-", dir=str(dest_root)))
    copied: list[str] = []
    total = 0
    try:
        for path in sorted(src_dir.rglob("*")):
            rel = path.relative_to(src_dir)
            if any(part in SKIP_PARTS for part in rel.parts) or path.is_symlink():
                continue
            dst = stage / rel
            if path.is_dir():
                dst.mkdir(parents=True, exist_ok=True)
                continue
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(path, dst)
            try:
                os.chmod(dst, 0o644)
            except OSError:
                pass
            copied.append(str(rel))
            total += path.stat().st_size
        if dest.exists():
            shutil.rmtree(dest)
        os.replace(stage, dest)
        stage = None  # type: ignore[assignment]
    finally:
        if stage is not None and stage.exists():
            shutil.rmtree(stage, ignore_errors=True)
    ref = source_label or str(src_dir)
    if manifest:
        try:
            record_skill_manifest(dest_root, info.name, dest, source=ref, origin=origin)
        except OSError:
            pass
    record_skill_use(dest_root, info.name)
    append_skill_audit(
        dest_root.parent,
        "INSTALL",
        info.name,
        source=ref,
        trust_level=trust,
        verdict=str(scan.get("verdict") or ""),
        detail=f"{len(copied)} files",
    )
    return InstallResult(
        name=info.name,
        source=src_dir,
        destination=dest,
        files=copied,
        bytes=total,
        source_ref=ref,
    )


def read_disabled(root: Path | str) -> set[str]:
    path = Path(root).expanduser() / DISABLED_FILE
    if not path.is_file():
        return set()
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return set()
    raw = doc.get("skills") if isinstance(doc, dict) else doc
    if not isinstance(raw, list):
        return set()
    return {str(name) for name in raw if NAME_RE.match(str(name))}


def write_disabled(root: Path | str, names: set[str]) -> None:
    base = Path(root).expanduser()
    base.mkdir(parents=True, exist_ok=True)
    path = base / DISABLED_FILE
    tmp = path.with_suffix(".tmp")
    tmp.write_text(
        json.dumps({"version": 1, "skills": sorted(names)}, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    try:
        tmp.chmod(0o600)
    except OSError:
        pass
    tmp.replace(path)


def read_revoked(root: Path | str) -> dict[str, dict[str, Any]]:
    """Revoked skill names with metadata (install/overlay blocked; audit warns)."""
    path = Path(root).expanduser() / REVOKED_FILE
    if not path.is_file():
        return {}
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    raw = doc.get("skills") if isinstance(doc, dict) else None
    if isinstance(raw, list):
        return {str(n): {} for n in raw if NAME_RE.match(str(n))}
    if not isinstance(raw, dict):
        return {}
    out: dict[str, dict[str, Any]] = {}
    for key, value in raw.items():
        if NAME_RE.match(str(key)):
            out[str(key)] = dict(value) if isinstance(value, dict) else {}
    return out


def write_revoked(root: Path | str, revoked: dict[str, dict[str, Any]]) -> None:
    base = Path(root).expanduser()
    base.mkdir(parents=True, exist_ok=True)
    path = base / REVOKED_FILE
    tmp = path.with_suffix(".tmp")
    tmp.write_text(
        json.dumps({"version": 1, "skills": revoked}, ensure_ascii=False, indent=2, sort_keys=True)
        + "\n",
        encoding="utf-8",
    )
    try:
        tmp.chmod(0o600)
    except OSError:
        pass
    tmp.replace(path)


def revoke_skill(root: Path | str, name: str, *, reason: str = "") -> dict[str, Any]:
    if not NAME_RE.match(name or ""):
        raise ValueError(f"invalid skill name: {name!r}")
    base = Path(root).expanduser()
    revoked = read_revoked(base)
    entry = {
        "reason": str(reason or "")[:300],
        "revoked_at": round(time.time(), 3),
    }
    revoked[name] = entry
    write_revoked(base, revoked)
    append_skill_audit(base.parent, "REVOKE", name, verdict="revoked", detail=entry["reason"])
    return {"name": name, "revoked": True, **entry}


def unrevoke_skill(root: Path | str, name: str) -> dict[str, Any]:
    if not NAME_RE.match(name or ""):
        raise ValueError(f"invalid skill name: {name!r}")
    base = Path(root).expanduser()
    revoked = read_revoked(base)
    existed = name in revoked
    if existed:
        del revoked[name]
        write_revoked(base, revoked)
        append_skill_audit(base.parent, "UNREVOKE", name, verdict="active")
    return {"name": name, "revoked": False, "removed": existed}


def list_revoked(root: Path | str) -> list[dict[str, Any]]:
    return [{"name": name, **entry} for name, entry in sorted(read_revoked(root).items())]


def set_skill_disabled(root: Path | str, name: str, disabled: bool) -> dict[str, Any]:
    if not NAME_RE.match(name or ""):
        raise ValueError(f"invalid skill name: {name!r}")
    base = Path(root).expanduser()
    directory = base / name
    if not directory.is_dir() or directory.is_symlink():
        raise ValueError(f"skill {name!r} is not installed in {base}")
    names = read_disabled(base)
    if disabled:
        names.add(name)
    else:
        names.discard(name)
    write_disabled(base, names)
    append_skill_audit(
        base.parent,
        "DISABLE" if disabled else "ENABLE",
        name,
        verdict="disabled" if disabled else "active",
    )
    return {"name": name, "disabled": disabled}


def _read_usage(root: Path) -> dict[str, dict[str, Any]]:
    path = root / USAGE_FILE
    if not path.is_file():
        return {}
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    raw = doc.get("skills") if isinstance(doc, dict) else None
    if not isinstance(raw, dict):
        return {}
    return {str(k): dict(v) for k, v in raw.items() if isinstance(v, dict)}


def _write_usage(root: Path, entries: dict[str, dict[str, Any]]) -> None:
    root.mkdir(parents=True, exist_ok=True)
    path = root / USAGE_FILE
    tmp = path.with_suffix(".tmp")
    tmp.write_text(
        json.dumps({"version": 1, "skills": entries}, ensure_ascii=False, indent=2, sort_keys=True)
        + "\n",
        encoding="utf-8",
    )
    try:
        tmp.chmod(0o600)
    except OSError:
        pass
    tmp.replace(path)


def load_usage(root: Path | str) -> dict[str, dict[str, Any]]:
    """Load ``.usage.json`` entries (name -> counters/state/pinned)."""
    return _read_usage(Path(root).expanduser())


def _with_usage_lock(root: Path):
    lock_path = root / ".usage.lock"

    class _Lock:
        def __init__(self) -> None:
            self.fh = None

        def __enter__(self):
            root.mkdir(parents=True, exist_ok=True)
            self.fh = lock_path.open("a+", encoding="utf-8")
            try:
                import fcntl

                fcntl.flock(self.fh.fileno(), fcntl.LOCK_EX)
            except (ImportError, OSError):
                pass
            return self

        def __exit__(self, *args):
            if self.fh is not None:
                try:
                    import fcntl

                    fcntl.flock(self.fh.fileno(), fcntl.LOCK_UN)
                except (ImportError, OSError):
                    pass
                self.fh.close()
            return False

    return _Lock()


def record_skill_use(
    root: Path | str, name: str, *, used_at: float | None = None
) -> dict[str, Any] | None:
    """Record one use of an installed skill in ``.usage.json`` (called by read hook)."""
    if not NAME_RE.match(name or ""):
        return None
    base = Path(root).expanduser()
    if not (base / name / "SKILL.md").is_file():
        return None
    now = time.time() if used_at is None else float(used_at)
    with _with_usage_lock(base):
        entries = _read_usage(base)
        entry = entries.setdefault(name, {})
        entry["used_count"] = int(entry.get("used_count") or 0) + 1
        entry["last_used_at"] = now
        entry.setdefault("first_seen_at", now)
        entry["state"] = "active"
        _write_usage(base, entries)
        return dict(entry)


def set_skill_pin(root: Path | str, name: str, pinned: bool) -> dict[str, Any]:
    if not NAME_RE.match(name or ""):
        raise ValueError(f"invalid skill name: {name!r}")
    base = Path(root).expanduser()
    if not (base / name / "SKILL.md").is_file():
        raise ValueError(f"skill {name!r} is not installed in {base}")
    with _with_usage_lock(base):
        entries = _read_usage(base)
        entry = entries.setdefault(name, {})
        entry["pinned"] = bool(pinned)
        _write_usage(base, entries)
    append_skill_audit(
        base.parent,
        "PIN" if pinned else "UNPIN",
        name,
        verdict="pinned" if pinned else "unpinned",
    )
    return {"name": name, "pinned": bool(pinned)}


def _archive_curator_skill(base: Path, name: str) -> Path:
    archive_root = base / ".archive"
    archive_root.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
    target = archive_root / f"{name}-curator-{stamp}"
    shutil.move(str(base / name), str(target))
    return target


def read_curator_state(root: Path | str) -> dict[str, Any]:
    path = Path(root).expanduser() / CURATOR_STATE_FILE
    if not path.is_file():
        return {}
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return doc if isinstance(doc, dict) else {}


def write_curator_state(root: Path | str, state: dict[str, Any]) -> None:
    base = Path(root).expanduser()
    base.mkdir(parents=True, exist_ok=True)
    path = base / CURATOR_STATE_FILE
    tmp = path.with_suffix(".tmp")
    tmp.write_text(
        json.dumps({"version": 1, **state}, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    try:
        tmp.chmod(0o600)
    except OSError:
        pass
    tmp.replace(path)


def set_curator_paused(root: Path | str, paused: bool) -> dict[str, Any]:
    state = read_curator_state(root)
    state["paused"] = bool(paused)
    write_curator_state(root, state)
    return {"paused": bool(paused)}


def locked_skill_names(root: Path | str) -> list[str]:
    """Names of skills locked against agent-initiated changes."""
    entries = load_usage(root)
    return sorted(name for name, entry in entries.items() if entry.get("locked"))


def is_skill_locked(root: Path | str, name: str) -> bool:
    return bool(load_usage(root).get(name, {}).get("locked"))


def set_skill_locked(root: Path | str, name: str, locked: bool) -> dict[str, Any]:
    """Lock/unlock a skill so agent self-review and curator leave it alone."""
    if not NAME_RE.match(name or ""):
        raise ValueError(f"invalid skill name: {name!r}")
    base = Path(root).expanduser()
    exists = (base / name / "SKILL.md").is_file()
    entries = load_usage(base)
    if not exists and name not in entries:
        raise ValueError(f"skill {name!r} is not installed in {base}")
    with _with_usage_lock(base):
        current = _read_usage(base)
        entry = current.setdefault(name, {})
        entry["locked"] = bool(locked)
        _write_usage(base, current)
    append_skill_audit(
        base.parent,
        "LOCK" if locked else "UNLOCK",
        name,
        verdict="locked" if locked else "unlocked",
    )
    return {"name": name, "locked": bool(locked)}


def curator_status(root: Path | str) -> dict[str, Any]:
    """Read-only curator overview for CLI/status consumers."""
    base = Path(root).expanduser()
    rows = library_entries(base)
    entries = load_usage(base)
    states: dict[str, int] = {}
    names = {str(row["name"]) for row in rows} | set(entries)
    for name in names:
        state = str((entries.get(name) or {}).get("state") or "untracked")
        states[state] = states.get(state, 0) + 1
    state_doc = read_curator_state(base)
    return {
        "root": str(base),
        "skills": len(rows),
        "tracked": len(entries),
        "states": states,
        "pinned": sum(1 for r in rows if r.get("pinned")),
        "disabled": sum(1 for r in rows if r.get("disabled")),
        "revoked": sum(1 for r in rows if r.get("revoked")),
        "locked": len(locked_skill_names(base)),
        "paused": bool(state_doc.get("paused")),
        "last_run_at": state_doc.get("last_run_at"),
    }


def curator_usage_rows(root: Path | str) -> list[dict[str, Any]]:
    """Usage/provenance rows for ALL library skills (incl. untracked/archived)."""
    base = Path(root).expanduser()
    entries = load_usage(base)
    library = {row["name"]: row for row in library_entries(base)}
    names = sorted(set(library) | set(entries))
    out: list[dict[str, Any]] = []
    for name in names:
        entry = entries.get(name, {})
        row = library.get(name, {})
        out.append(
            {
                "name": name,
                "state": entry.get("state", "untracked"),
                "used_count": int(entry.get("used_count") or 0),
                "last_used_at": entry.get("last_used_at"),
                "first_seen_at": entry.get("first_seen_at"),
                "pinned": bool(entry.get("pinned")),
                "locked": bool(entry.get("locked")),
                "archived_to": entry.get("archived_to", ""),
                "tracked": name in entries,
                "managed": bool(row.get("status") and row.get("status") != "unmanaged"),
                "description": row.get("description", ""),
                "status": row.get("status", ""),
                "origin": row.get("origin", ""),
                "source": row.get("source", ""),
            }
        )
    return out


def _new_ledger_id(ts: float) -> str:
    return f"cur-{int(ts * 1000)}-{secrets.token_hex(2)}"


def read_curator_ledger(root: Path | str, *, limit: int = 50) -> list[dict[str, Any]]:
    """Last ``limit`` JSON records from ``.curator.jsonl`` (invalid lines skipped)."""
    path = Path(root).expanduser() / CURATOR_LEDGER
    if not path.is_file():
        return []
    try:
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return []
    start = max(0, len(lines) - max(1, limit))
    out: list[dict[str, Any]] = []
    for offset, line in enumerate(lines[start:]):
        try:
            doc = json.loads(line)
        except ValueError:
            continue
        if isinstance(doc, dict):
            doc.setdefault("id", f"line-{start + offset + 1}")
            doc["line"] = start + offset + 1
            out.append(doc)
    return out


def rollback_curator_entry(
    root: Path | str, entry_id: str, *, apply: bool = False
) -> dict[str, Any]:
    """Restore archived skills recorded in one curator ledger entry (dry-run unless apply)."""
    base = Path(root).expanduser()
    entries = read_curator_ledger(base, limit=100000)
    wanted = str(entry_id or "").strip()
    doc = None
    for item in entries:
        if str(item.get("id")) == wanted or str(item.get("line")) == wanted:
            doc = item
            break
    if doc is None:
        raise ValueError(f"curator ledger entry not found: {entry_id!r}")
    actions = doc.get("actions") or []
    planned: list[dict[str, Any]] = []
    restored: list[str] = []
    skipped: list[dict[str, str]] = []
    for action in actions:
        if not isinstance(action, dict):
            continue
        name = str(action.get("name") or "")
        archived_to = str(action.get("archived_to") or "")
        if action.get("action") not in {"archive", "archive_manual"} or not archived_to:
            continue
        archive_dir = Path(archived_to)
        if not archive_dir.is_dir():
            skipped.append({"name": name, "reason": "archive missing"})
            continue
        if (base / name).exists():
            skipped.append({"name": name, "reason": "already installed"})
            continue
        planned.append(
            {
                "name": name,
                "archived_to": archived_to,
                "action": "would_restore" if not apply else "restore",
            }
        )
        if apply:
            try:
                restore_skill(base, name, archive=archive_dir.name)
                restored.append(name)
            except (ValueError, OSError) as exc:
                skipped.append({"name": name, "reason": str(exc)})
    if apply and restored:
        record = {
            "id": _new_ledger_id(time.time()),
            "ts": round(time.time(), 3),
            "date": datetime.now().date().isoformat(),
            "actions": [
                {"name": name, "action": "rollback_entry", "source_entry": doc.get("id")}
                for name in restored
            ],
        }
        try:
            path = base / CURATOR_LEDGER
            with path.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(record, ensure_ascii=False, sort_keys=True) + "\n")
            path.chmod(0o600)
        except OSError:
            pass
    return {
        "entry_id": doc.get("id"),
        "line": doc.get("line"),
        "apply": apply,
        "actions": planned,
        "restored": restored,
        "skipped": skipped,
    }


def archive_curator_skill(root: Path | str, name: str) -> dict[str, Any]:
    """Manually archive one library skill under ``.archive/`` and record the action."""
    if not NAME_RE.match(name or ""):
        raise ValueError(f"invalid skill name: {name!r}")
    base = Path(root).expanduser()
    dest = base / name
    if not dest.is_dir() or dest.is_symlink():
        raise ValueError(f"skill {name!r} is not installed in {base}")
    if is_skill_locked(base, name):
        raise ValueError(f"skill {name!r} is locked; run `skills curator unlock {name}` first")
    target = _archive_curator_skill(base, name)
    with _with_usage_lock(base):
        entries = _read_usage(base)
        entry = entries.setdefault(name, {})
        entry["state"] = "archived"
        entry["archived_to"] = str(target)
        _write_usage(base, entries)
    now_ts = round(time.time(), 3)
    record = {
        "id": _new_ledger_id(now_ts),
        "ts": now_ts,
        "date": datetime.now().date().isoformat(),
        "actions": [{"name": name, "action": "archive_manual", "archived_to": str(target)}],
    }
    try:
        path = base / CURATOR_LEDGER
        with path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(record, ensure_ascii=False, sort_keys=True) + "\n")
        path.chmod(0o600)
    except OSError:
        pass
    return {"name": name, "archived": str(target)}


def curator_list_unmanaged(root: Path | str) -> list[dict[str, Any]]:
    """Library skills with no usage/provenance entry."""
    base = Path(root).expanduser()
    entries = load_usage(base)
    rows = library_entries(base)
    return [
        {
            "name": row["name"],
            "description": row.get("description", ""),
            "status": row.get("status", ""),
        }
        for row in rows
        if row["name"] not in entries
    ]


def curator_adopt_skills(
    root: Path | str, names: Sequence[str], *, all_unmanaged: bool = False, apply: bool = False
) -> dict[str, Any]:
    """Hand unmanaged skills to curator management (adds usage/provenance entries)."""
    base = Path(root).expanduser()
    entries = load_usage(base)
    if all_unmanaged:
        target = [row["name"] for row in library_entries(base) if row["name"] not in entries]
    else:
        target = []
        for raw in names:
            name = str(raw).strip()
            if not NAME_RE.match(name):
                raise ValueError(f"invalid skill name: {name!r}")
            if not (base / name / "SKILL.md").is_file():
                raise ValueError(f"skill {name!r} is not installed in {base}")
            if name in entries:
                continue
            if name not in target:
                target.append(name)
    if apply:
        for name in target:
            record_skill_use(base, name)
    return {
        "adopted": target if apply else [],
        "would_adopt": [] if apply else target,
        "apply": apply,
        "count": len(target),
    }


def curator_prune(
    root: Path | str, *, days: float = 30.0, apply: bool = False, now: float | None = None
) -> dict[str, Any]:
    """Bulk-archive curator-managed skills idle for at least ``days`` (dry-run unless apply)."""
    base = Path(root).expanduser()
    now_ts = time.time() if now is None else float(now)
    entries = load_usage(base)
    actions: list[dict[str, Any]] = []
    for name in sorted(entries):
        entry = entries[name]
        if entry.get("pinned") or entry.get("locked") or not (base / name / "SKILL.md").is_file():
            continue
        last = entry.get("last_used_at") or entry.get("first_seen_at")
        if not last:
            continue
        try:
            age_days = max(0.0, (now_ts - float(last)) / 86400.0)
        except (TypeError, ValueError):
            continue
        if age_days < float(days):
            continue
        if apply:
            result = archive_curator_skill(base, name)
            actions.append(
                {
                    "name": name,
                    "age_days": round(age_days, 2),
                    "action": "archived",
                    "archived_to": result["archived"],
                }
            )
        else:
            actions.append(
                {"name": name, "age_days": round(age_days, 2), "action": "would_archive"}
            )
    return {
        "days": float(days),
        "apply": apply,
        "actions": actions,
        "archived": [a["name"] for a in actions if a["action"] == "archived"],
        "would_archive": [a["name"] for a in actions if a["action"] == "would_archive"],
    }


def curator_purge_archives(
    root: Path | str, *, days: float, apply: bool = False, now: float | None = None
) -> dict[str, Any]:
    """Delete archived skill directories older than ``days`` (explicit, dry-run unless apply)."""
    if days is None or float(days) <= 0:
        raise ValueError("purge requires --days N > 0")
    base = Path(root).expanduser()
    archive_root = base / ".archive"
    now_ts = time.time() if now is None else float(now)
    candidates: list[tuple[str, Path, float]] = []
    if archive_root.is_dir():
        for path in sorted(archive_root.iterdir()):
            if not path.is_dir() or path.is_symlink() or path.name.startswith("."):
                continue
            try:
                ts = path.stat().st_mtime
            except OSError:
                continue
            age = max(0.0, (now_ts - ts) / 86400.0)
            if age >= float(days):
                candidates.append((path.name, path, age))
    if apply:
        purged: list[str] = []
        failed: list[dict[str, str]] = []
        for name, path, _ in candidates:
            try:
                shutil.rmtree(path)
                purged.append(name)
            except OSError as exc:
                failed.append({"name": name, "error": str(exc)})
        return {
            "days": float(days),
            "apply": True,
            "purged": purged,
            "failed": failed,
            "would_purge": [],
        }
    return {
        "days": float(days),
        "apply": False,
        "purged": [],
        "failed": [],
        "would_purge": [{"name": name, "age_days": round(age, 2)} for name, _, age in candidates],
    }


def curator_due(
    root: Path | str, interval_hours: float = 168.0, *, now: float | None = None
) -> bool:
    state = read_curator_state(root)
    if state.get("paused"):
        return False
    last = state.get("last_run_at")
    if not last:
        return True
    try:
        elapsed = (time.time() if now is None else float(now)) - float(last)
    except (TypeError, ValueError):
        return True
    return elapsed >= max(0.0, float(interval_hours)) * 3600.0


def curate_library(
    root: Path | str,
    *,
    stale_days: float = 14.0,
    archive_days: float = 30.0,
    apply: bool = False,
    now: float | None = None,
) -> dict[str, Any]:
    """Usage-driven lifecycle: active -> stale -> archived (never deletes, pinned exempt)."""
    base = Path(root).expanduser()
    now_ts = time.time() if now is None else float(now)
    entries = load_usage(base)
    actions: list[dict[str, Any]] = []
    planned: list[tuple[str, str, bool]] = []
    for name in sorted(entries):
        entry = entries[name]
        skill_md = base / name / "SKILL.md"
        last = entry.get("last_used_at") or entry.get("first_seen_at")
        age_days = max(0.0, (now_ts - float(last)) / 86400.0) if last else None
        pinned = bool(entry.get("pinned"))
        locked = bool(entry.get("locked"))
        action = "keep"
        new_state = str(entry.get("state") or "active")
        archive = False
        if not skill_md.is_file():
            new_state = "archived"
            action = "missing" if entry.get("state") != "archived" else "keep"
        elif pinned:
            new_state = "active"
            action = "pinned_keep"
        elif locked:
            new_state = "active"
            action = "locked_keep"
        elif age_days is not None and age_days >= archive_days:
            new_state = "archived"
            action = "archive"
            archive = True
        elif age_days is not None and age_days >= stale_days:
            new_state = "stale"
            action = "mark_stale" if entry.get("state") != "stale" else "keep"
        else:
            new_state = "active"
            action = "reactivate" if entry.get("state") not in (None, "active") else "keep"
        actions.append(
            {
                "name": name,
                "action": action,
                "state": new_state,
                "age_days": round(age_days, 2) if age_days is not None else None,
                "pinned": pinned,
                "used_count": int(entry.get("used_count") or 0),
                "last_used_at": last,
            }
        )
        planned.append((name, new_state, archive))
    applied_actions: list[dict[str, Any]] = []
    pre_backup = ""
    if apply:
        mutating = any(a["action"] not in {"keep", "pinned_keep", "locked_keep"} for a in actions)
        if mutating:
            try:
                from ..infra import config as _cfg

                backup_on = _cfg.curator_backup_enabled()
            except ImportError:
                backup_on = True
            if backup_on:
                try:
                    backup = create_library_backup(base, base.parent / BACKUP_DIR)
                    pre_backup = str(backup.get("path") or "")
                except OSError:
                    pre_backup = ""
        for name, planned_state, archive in planned:
            entry = entries[name]
            final_state = planned_state
            if archive:
                try:
                    target = _archive_curator_skill(base, name)
                    entry["archived_to"] = str(target)
                    for item in actions:
                        if item["name"] == name:
                            item["archived_to"] = str(target)
                except OSError:
                    final_state = str(entry.get("state") or "active")
                    for item in actions:
                        if item["name"] == name:
                            item["action"] = "archive_failed"
                            item["state"] = final_state
            entry["state"] = final_state
        _write_usage(base, entries)
        applied_actions = actions
        state = read_curator_state(base)
        state["last_run_at"] = round(now_ts, 3)
        write_curator_state(base, state)
        if any(a["action"] not in {"keep", "pinned_keep", "locked_keep"} for a in actions):
            ts_round = round(now_ts, 3)
            record = {
                "id": _new_ledger_id(ts_round),
                "ts": ts_round,
                "date": datetime.fromtimestamp(now_ts).date().isoformat(),
                "actions": actions,
            }
            try:
                path = base / CURATOR_LEDGER
                with path.open("a", encoding="utf-8") as fh:
                    fh.write(json.dumps(record, ensure_ascii=False, sort_keys=True) + "\n")
                path.chmod(0o600)
            except OSError:
                pass
    return {
        "root": str(base),
        "now": round(now_ts, 3),
        "applied": apply,
        "stale_days": stale_days,
        "archive_days": archive_days,
        "actions": actions,
        "applied_actions": applied_actions,
        "pre_backup": pre_backup,
    }


PROJECT_SKILLS_SUBDIRS = (".agent3/skills", ".hermes/skills", ".agents/skills")
_PROJECT_ROOT_MAX_DEPTH = 64


def find_project_root(start: Path | str | None = None) -> Path | None:
    """Nearest ancestor containing ``.git`` (skipping the user's home directory)."""
    try:
        cur = Path(start).expanduser().resolve() if start is not None else Path.cwd().resolve()
    except OSError:
        return None
    home = Path.home().resolve()
    try:
        for _ in range(_PROJECT_ROOT_MAX_DEPTH):
            if (cur / ".git").exists():
                return None if cur == home else cur
            if cur.parent == cur:
                return None
            cur = cur.parent
    except OSError:
        pass
    return None


def candidate_project_skill_dirs(root: Path | str) -> list[Path]:
    """Existing project-local skill dirs under ``root`` (``.agent3/skills``, ``.agents/skills``)."""
    base = Path(root).expanduser()
    out: list[Path] = []
    for sub in PROJECT_SKILLS_SUBDIRS:
        p = base / sub
        try:
            if p.is_dir():
                out.append(p.resolve())
        except OSError:
            continue
    return out


def readonly_library_entries(
    roots: Sequence[Path | str], *, tier: str, disabled: set[str] | None = None
) -> list[dict[str, Any]]:
    """Read-only skill rows from external/project directories (no mutation metadata)."""
    disabled_set = set(disabled or ())
    rows: list[dict[str, Any]] = []
    seen: set[tuple[str, str]] = set()
    for root in roots:
        base = Path(root).expanduser()
        if not base.is_dir():
            continue
        for directory in sorted(base.rglob("*")):
            if not directory.is_dir() or directory.is_symlink():
                continue
            if ".git" in directory.parts or not (directory / "SKILL.md").is_file():
                continue
            try:
                rel_parts = directory.relative_to(base).parts
            except ValueError:
                continue
            if any(part in SKIP_PARTS or part.startswith(".") for part in rel_parts):
                continue
            try:
                info = load_skill(directory)
                digest = skill_digest(directory)
            except ValueError as exc:
                rows.append(
                    {
                        "name": directory.name,
                        "dir_name": directory.name,
                        "path": str(directory / "SKILL.md"),
                        "tier": tier,
                        "read_only": True,
                        "valid": False,
                        "status": "invalid",
                        "error": str(exc),
                    }
                )
                continue
            key = (info.name, str(directory))
            if key in seen:
                continue
            seen.add(key)
            rows.append(
                {
                    "name": info.name,
                    "dir_name": directory.name,
                    "description": info.description,
                    "tags": list(info.tags),
                    "path": str(info.path),
                    "digest": digest,
                    "status": "external" if tier == "external" else "project",
                    "tier": tier,
                    "read_only": True,
                    "origin": tier,
                    "source": str(base),
                    "disabled": info.name in disabled_set,
                    "revoked": False,
                    "locked": False,
                    "used_count": 0,
                    "last_used_at": None,
                    "state": "untracked",
                    "pinned": False,
                    "valid": True,
                }
            )
    return sorted(rows, key=lambda r: (str(r.get("name", "")).lower(), str(r.get("path", ""))))


def find_readonly_skill(roots: Sequence[Path | str], name: str) -> tuple[str, SkillInfo] | None:
    for root in roots:
        for info in iter_skills(root):
            if name in (info.name, info.root.name):
                return str(root), info
    return None


def set_bundled_opt_out(marker: Path | str, enabled: bool) -> dict[str, Any]:
    """Toggle the ``.no-bundled-skills`` marker (future seeds keep essentials only)."""
    path = Path(marker).expanduser()
    existed = path.is_file()
    try:
        if enabled:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(
                "This profile opted out of bundled-skill seeding (`agent3 skills opt-out`).\n"
                "Delete this file to re-enable seeding on the next sync.\n",
                encoding="utf-8",
            )
            try:
                path.chmod(0o600)
            except OSError:
                pass
        elif existed:
            path.unlink()
    except OSError as exc:
        return {
            "ok": False,
            "changed": False,
            "marker": str(path),
            "message": f"Could not update marker: {exc}",
        }
    changed = enabled != existed
    messages = {
        (
            True,
            True,
        ): "Opted out of bundled skills. Future workspace seeds get essential built-ins only.",
        (True, False): "Already opted out — marker was already present.",
        (False, True): "Opted back in. New workspaces seed bundled skills again.",
        (False, False): "Not opted out — no marker to remove.",
    }
    return {
        "ok": True,
        "changed": changed,
        "marker": str(path),
        "message": messages[(enabled, changed)],
    }


def _seed_keys_for_skill(seed: dict[str, str], name: str) -> list[str]:
    prefix = f"skills/{name}/"
    return [key for key in seed if key.startswith(prefix)]


def _read_ws_seed(ws: Path) -> dict[str, str]:
    path = ws / ".agent3" / "seed.json"
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    files = data.get("files") if isinstance(data, dict) else None
    return {str(k): str(v) for k, v in files.items()} if isinstance(files, dict) else {}


def _write_ws_seed(ws: Path, seed: dict[str, str]) -> None:
    path = ws / ".agent3" / "seed.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps({"files": seed}, ensure_ascii=False, indent=2, sort_keys=True),
        encoding="utf-8",
    )


def _skill_tree_digests(skill_dir: Path) -> dict[str, str]:
    out: dict[str, str] = {}
    if not skill_dir.is_dir():
        return out
    for path in sorted(skill_dir.rglob("*")):
        rel = path.relative_to(skill_dir)
        if any(part in SKIP_PARTS or part.startswith(".") for part in rel.parts):
            continue
        if path.is_symlink() or not path.is_file():
            continue
        out[rel.as_posix()] = _file_digest(path)
    return out


def _bundled_root(source: Path | str) -> Path:
    """Accept either a harness dir containing ``skills/`` or the skills root itself."""
    base = Path(source).expanduser()
    nested = base / "skills"
    return nested if nested.is_dir() else base


def is_pristine_workspace_skill(ws: Path | str, self_source: Path | str, name: str) -> bool:
    """True when the workspace copy of builtin ``name`` matches the bundled source exactly."""
    ws_skill = Path(ws).expanduser() / "skills" / name
    src_skill = _bundled_root(self_source) / name
    if not ws_skill.is_dir() or not src_skill.is_dir():
        return False
    return _skill_tree_digests(ws_skill) == _skill_tree_digests(src_skill)


def bundled_skill_names(self_source: Path | str) -> list[str]:
    base = _bundled_root(self_source)
    if not base.is_dir():
        return []
    return sorted({info.name for info in iter_skills(base)})


def remove_pristine_bundled_skills(
    workspaces: Sequence[Path | str], self_source: Path | str, *, dry_run: bool = False
) -> dict[str, Any]:
    """Remove byte-identical bundled workspace copies; user-edited copies are kept."""
    removed: list[str] = []
    skipped: list[dict[str, str]] = []
    removed_copies: list[dict[str, str]] = []
    base = _bundled_root(self_source)
    if not base.is_dir():
        return {"ok": True, "removed": [], "removed_copies": [], "skipped": [], "dry_run": dry_run}
    bundled = {info.name: info.root for info in iter_skills(base)}
    for ws_raw in workspaces:
        ws = Path(ws_raw).expanduser()
        ws_skills = ws / "skills"
        if not ws_skills.is_dir():
            continue
        seed = _read_ws_seed(ws)
        for name in bundled:
            dst = ws_skills / name
            if not dst.exists():
                continue
            if not is_pristine_workspace_skill(ws, self_source, name):
                skipped.append(
                    {"name": name, "workspace": str(ws), "reason": "user-modified (kept)"}
                )
                continue
            if not dry_run:
                try:
                    shutil.rmtree(dst)
                except OSError as exc:
                    skipped.append(
                        {"name": name, "workspace": str(ws), "reason": f"delete failed: {exc}"}
                    )
                    continue
                for key in _seed_keys_for_skill(seed, name):
                    seed.pop(key, None)
                removed_copies.append({"name": name, "workspace": str(ws)})
            if name not in removed:
                removed.append(name)
        if not dry_run:
            _write_ws_seed(ws, seed)
    return {
        "ok": True,
        "removed": sorted(removed),
        "removed_copies": removed_copies,
        "skipped": skipped,
        "dry_run": dry_run,
    }


def restore_bundled_skill_in_workspace(
    ws: Path | str, self_source: Path | str, name: str
) -> dict[str, Any]:
    """Re-copy one built-in skill into a workspace; an existing copy is archived first."""
    ws_path = Path(ws).expanduser()
    bundled_root = _bundled_root(self_source)
    src_skill = bundled_root / name
    if not src_skill.is_dir():
        try:
            matched = {info.name: info.root for info in iter_skills(bundled_root)}
        except OSError:
            matched = {}
        if name not in matched:
            return {
                "ok": False,
                "action": "bundled_missing",
                "message": f"'{name}' has no bundled source",
            }
        src_skill = matched[name]
    dst = ws_path / "skills" / name
    seed = _read_ws_seed(ws_path)
    archived: str | None = None
    if dst.exists():
        from datetime import datetime as _dt

        stamp = _dt.now().strftime("%Y%m%d-%H%M%S-%f")
        backup_root = ws_path / ".agent3" / "skill_backups"
        backup_root.mkdir(parents=True, exist_ok=True)
        target = backup_root / f"{name}-reset-{stamp}"
        shutil.move(str(dst), str(target))
        archived = str(target)
    for key in _seed_keys_for_skill(seed, name):
        seed.pop(key, None)
    dst.parent.mkdir(parents=True, exist_ok=True)
    shutil.copytree(src_skill, dst, dirs_exist_ok=True)
    for path in sorted(src_skill.rglob("*")):
        rel = path.relative_to(src_skill)
        if any(part in SKIP_PARTS or part.startswith(".") for part in rel.parts):
            continue
        if path.is_symlink() or not path.is_file():
            continue
        seed[f"skills/{name}/{rel.as_posix()}"] = _file_digest(path)
    _write_ws_seed(ws_path, seed)
    return {
        "ok": True,
        "action": "restored",
        "path": str(dst),
        "archived": archived,
        "message": f"Restored '{name}' from bundled source.",
    }


def library_entries(root: Path | str) -> list[dict[str, Any]]:
    """Installed skill summaries with manifest sync status (for CLI list/inspect)."""
    base = Path(root).expanduser()
    if not base.is_dir():
        return []
    manifest = read_manifest(base)
    disabled = read_disabled(base)
    usage = load_usage(base)
    revoked = read_revoked(base)
    locked = locked_skill_names(base)
    rows: list[dict[str, Any]] = []
    for d in sorted(base.iterdir()):
        if not d.is_dir() or d.is_symlink() or d.name.startswith("."):
            continue
        if not (d / "SKILL.md").is_file():
            continue
        try:
            info = load_skill(d)
            digest = skill_digest(d)
            entry = manifest.get(d.name) or manifest.get(info.name)
            if not entry:
                status = "unmanaged"
            elif entry.get("hash") == digest:
                status = "clean"
            else:
                status = "modified"
            usage_entry = usage.get(info.name, {})
            rows.append(
                {
                    "name": info.name,
                    "dir_name": d.name,
                    "description": info.description,
                    "tags": list(info.tags),
                    "path": str(info.path),
                    "digest": digest,
                    "status": status,
                    "origin": entry.get("origin", "") if entry else "",
                    "source": entry.get("source", "") if entry else "",
                    "trust_level": skill_trust_level(
                        entry.get("origin", "") if entry else "",
                        entry.get("source", "") if entry else "",
                    ),
                    "disabled": info.name in disabled,
                    "revoked": info.name in revoked,
                    "locked": info.name in locked,
                    "used_count": int(usage_entry.get("used_count") or 0),
                    "last_used_at": usage_entry.get("last_used_at"),
                    "state": usage_entry.get("state", "untracked"),
                    "pinned": bool(usage_entry.get("pinned")),
                    "valid": True,
                }
            )
        except ValueError as exc:
            rows.append(
                {
                    "name": d.name,
                    "dir_name": d.name,
                    "path": str(d / "SKILL.md"),
                    "valid": False,
                    "status": "invalid",
                    "error": str(exc),
                }
            )
    return rows


def _skill_files(directory: Path) -> list[tuple[str, int]]:
    files: list[tuple[str, int]] = []
    for path in sorted(directory.rglob("*")):
        rel = path.relative_to(directory)
        if any(part in SKIP_PARTS or part.startswith(".") for part in rel.parts):
            continue
        if path.is_file() and not path.is_symlink():
            files.append((rel.as_posix(), path.stat().st_size))
    return files


def library_check(root: Path | str, *, name: str | None = None) -> dict[str, Any]:
    """Static library health report: invalid/modified/unmanaged/missing source/revoked."""
    base = Path(root).expanduser()
    rows = library_entries(base)
    if name is not None:
        rows = [r for r in rows if r.get("name") == name or r.get("dir_name") == name]
    manifest = read_manifest(base)
    revoked = read_revoked(base)
    issues: list[dict[str, str]] = []
    for row in rows:
        skill_name = str(row.get("name") or row.get("dir_name") or "?")
        if not row.get("valid"):
            issues.append(
                {
                    "name": skill_name,
                    "severity": "error",
                    "code": "invalid",
                    "message": str(row.get("error") or "invalid skill"),
                }
            )
            continue
        status = row.get("status")
        if status == "modified":
            issues.append(
                {
                    "name": skill_name,
                    "severity": "warning",
                    "code": "modified",
                    "message": "installed files differ from the manifest digest",
                }
            )
        elif status == "unmanaged":
            issues.append(
                {
                    "name": skill_name,
                    "severity": "warning",
                    "code": "unmanaged",
                    "message": "no manifest record (origin/source unknown)",
                }
            )
        if skill_name in revoked or row.get("revoked"):
            issues.append(
                {
                    "name": skill_name,
                    "severity": "warning",
                    "code": "revoked",
                    "message": "skill is on the revocation list",
                }
            )
        source = str(row.get("source") or "")
        if (
            source
            and not (_is_git_source(source) or _is_remote_skill_url(source))
            and not Path(source).expanduser().exists()
        ):
            issues.append(
                {
                    "name": skill_name,
                    "severity": "error",
                    "code": "source_missing",
                    "message": f"recorded local source not found: {source}",
                }
            )
    if name is None:
        installed = {r.get("name") for r in rows if r.get("valid")}
        for manifest_name in sorted(manifest):
            if manifest_name not in installed:
                row = next((r for r in rows if r.get("dir_name") == manifest_name), None)
                if row is None:
                    issues.append(
                        {
                            "name": manifest_name,
                            "severity": "warning",
                            "code": "manifest_missing_skill",
                            "message": "manifest entry has no installed directory",
                        }
                    )
    errors = sum(1 for i in issues if i["severity"] == "error")
    warnings = sum(1 for i in issues if i["severity"] == "warning")
    return {
        "root": str(base),
        "ok": errors == 0,
        "summary": {
            "skills": len(rows),
            "errors": errors,
            "warnings": warnings,
            "modified": sum(1 for r in rows if r.get("status") == "modified"),
            "unmanaged": sum(1 for r in rows if r.get("status") == "unmanaged"),
            "invalid": sum(1 for r in rows if not r.get("valid")),
            "revoked": sum(1 for r in rows if r.get("revoked")),
            "disabled": sum(1 for r in rows if r.get("disabled")),
        },
        "issues": issues,
    }


def _name_tokens(name: str) -> list[str]:
    return [t for t in re.split(r"[-_]+", name.lower()) if t]


DUPLICATE_IGNORES_FILE = ".duplicate_ignores.json"


def _canonical_duplicate_names(names: Sequence[str]) -> list[str]:
    canonical = sorted({str(n).strip() for n in names if str(n).strip()})
    if len(canonical) < 2:
        raise ValueError("at least two distinct skill names are required")
    return canonical


def read_duplicate_ignores(root: Path | str) -> list[dict[str, Any]]:
    path = Path(root).expanduser() / DUPLICATE_IGNORES_FILE
    if not path.is_file():
        return []
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    raw = doc.get("groups") if isinstance(doc, dict) else None
    if not isinstance(raw, list):
        return []
    out: list[dict[str, Any]] = []
    for item in raw:
        if not isinstance(item, dict):
            continue
        skills = item.get("skills")
        if not isinstance(skills, list) or len(skills) < 2:
            continue
        try:
            canonical = _canonical_duplicate_names(skills)
        except ValueError:
            continue
        out.append(
            {
                "skills": canonical,
                "note": str(item.get("note") or ""),
                "created_at": item.get("created_at"),
            }
        )
    return out


def _write_duplicate_ignores(root: Path | str, groups: list[dict[str, Any]]) -> None:
    base = Path(root).expanduser()
    base.mkdir(parents=True, exist_ok=True)
    path = base / DUPLICATE_IGNORES_FILE
    tmp = path.with_suffix(".tmp")
    tmp.write_text(
        json.dumps({"version": 1, "groups": groups}, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    try:
        tmp.chmod(0o600)
    except OSError:
        pass
    tmp.replace(path)


def ignore_duplicate_group(
    root: Path | str, names: Sequence[str], *, note: str = ""
) -> dict[str, Any]:
    canonical = _canonical_duplicate_names(names)
    groups = read_duplicate_ignores(root)
    for group in groups:
        if set(group["skills"]) == set(canonical):
            if note:
                group["note"] = str(note)[:200]
            _write_duplicate_ignores(root, groups)
            return group
    entry = {
        "skills": canonical,
        "note": str(note)[:200],
        "created_at": round(time.time(), 3),
    }
    groups.append(entry)
    _write_duplicate_ignores(root, groups)
    return entry


def unignore_duplicate_group(root: Path | str, names: Sequence[str]) -> bool:
    canonical = _canonical_duplicate_names(names)
    groups = read_duplicate_ignores(root)
    kept = [g for g in groups if set(g["skills"]) != set(canonical)]
    if len(kept) == len(groups):
        return False
    _write_duplicate_ignores(root, kept)
    return True


def find_duplicates(
    root: Path | str,
    *,
    name_threshold: float = 0.72,
    desc_threshold: float = 0.55,
    include_ignored: bool = False,
) -> dict[str, Any]:
    """Near-duplicate clusters plus topic clusters (shared first token) for review."""
    base = Path(root).expanduser()
    rows = [r for r in library_entries(base) if r.get("valid")]
    by_name = {r["name"]: r for r in rows}
    names = sorted(by_name)
    edges: list[dict[str, Any]] = []
    adjacency: dict[str, set[str]] = {n: set() for n in names}
    for i, left in enumerate(names):
        for right in names[i + 1 :]:
            a, b = by_name[left], by_name[right]
            name_ratio = SequenceMatcher(None, left, right).ratio()
            ta, tb = _name_tokens(left), _name_tokens(right)
            shared = sorted(set(ta) & set(tb))
            same_prefix = bool(ta and tb and ta[0] == tb[0])
            da = str(a.get("description") or "").lower()
            db = str(b.get("description") or "").lower()
            desc_ratio = SequenceMatcher(None, da, db).ratio() if da and db else 0.0
            is_near = (
                name_ratio >= name_threshold
                or (same_prefix and shared and desc_ratio >= desc_threshold)
                or (shared and desc_ratio >= 0.75)
            )
            if not is_near:
                continue
            edges.append(
                {
                    "a": left,
                    "b": right,
                    "name_similarity": round(name_ratio, 2),
                    "description_similarity": round(desc_ratio, 2),
                    "shared_tokens": shared,
                    "same_prefix": same_prefix,
                }
            )
            adjacency[left].add(right)
            adjacency[right].add(left)
    seen: set[str] = set()
    near_clusters: list[dict[str, Any]] = []
    for node in names:
        if node in seen or not adjacency[node]:
            continue
        stack = [node]
        component: list[str] = []
        while stack:
            cur = stack.pop()
            if cur in seen:
                continue
            seen.add(cur)
            component.append(cur)
            stack.extend(sorted(adjacency[cur] - seen))
        component.sort()
        members = set(component)
        near_clusters.append(
            {
                "skills": component,
                "pairs": [e for e in edges if e["a"] in members and e["b"] in members],
            }
        )
    near_clusters.sort(key=lambda c: (-len(c["skills"]), c["skills"]))
    ignored_sets = (
        set() if include_ignored else {frozenset(g["skills"]) for g in read_duplicate_ignores(base)}
    )
    ignored_count = 0
    if ignored_sets:
        kept_clusters = []
        for cluster in near_clusters:
            if frozenset(cluster["skills"]) in ignored_sets:
                ignored_count += 1
            else:
                kept_clusters.append(cluster)
        near_clusters = kept_clusters
    topic_groups: dict[str, list[str]] = {}
    for name in names:
        tokens = _name_tokens(name)
        if tokens:
            topic_groups.setdefault(tokens[0], []).append(name)
    topic_clusters = [
        {"token": token, "skills": sorted(group)}
        for token, group in sorted(topic_groups.items())
        if len(group) >= 2
    ]
    topic_clusters.sort(key=lambda c: (-len(c["skills"]), c["token"]))
    return {
        "root": str(base),
        "summary": {
            "skills": len(rows),
            "near_duplicate_clusters": len(near_clusters),
            "topic_clusters": len(topic_clusters),
            "ignored_clusters": ignored_count,
        },
        "near_duplicates": near_clusters,
        "topic_clusters": topic_clusters,
    }


def update_all(root: Path | str) -> dict[str, Any]:
    """Reinstall every installed skill that has a recorded source; report per-skill errors."""
    base = Path(root).expanduser()
    updated: list[str] = []
    skipped: list[dict[str, str]] = []
    errors: list[dict[str, str]] = []
    manifest = read_manifest(base)
    rows = library_entries(base)
    for row in rows:
        if not row.get("valid"):
            errors.append(
                {"name": str(row.get("name") or "?"), "error": str(row.get("error") or "invalid")}
            )
            continue
        skill_name = row["name"]
        source = str((manifest.get(skill_name) or {}).get("source") or row.get("source") or "")
        if not source:
            skipped.append({"name": skill_name, "reason": "no recorded source"})
            continue
        try:
            update_skill(base, skill_name)
        except (ValueError, OSError) as exc:
            errors.append({"name": skill_name, "error": str(exc)[:300]})
            continue
        updated.append(skill_name)
    return {"ok": not errors, "updated": updated, "skipped": skipped, "errors": errors}


def skill_info(root: Path | str, name: str) -> dict[str, Any]:
    """Detailed view of one installed skill (metadata, files, digest, manifest status)."""
    if not NAME_RE.match(name or ""):
        raise ValueError(f"invalid skill name: {name!r}")
    base = Path(root).expanduser()
    directory = base / name
    if not directory.is_dir() or directory.is_symlink():
        raise ValueError(f"skill {name!r} is not installed in {base}")
    info = load_skill(directory)
    digest = skill_digest(directory)
    entry = read_manifest(base).get(name) or {}
    status = "unmanaged" if not entry else ("clean" if entry.get("hash") == digest else "modified")
    return {
        "name": info.name,
        "dir_name": directory.name,
        "description": info.description,
        "tags": list(info.tags),
        "path": str(info.path),
        "digest": digest,
        "status": status,
        "origin": entry.get("origin", ""),
        "source": entry.get("source", ""),
        "trust_level": skill_trust_level(entry.get("origin", ""), entry.get("source", "")),
        "disabled": name in read_disabled(base),
        "revoked": name in read_revoked(base),
        "locked": name in locked_skill_names(base),
        "used_count": int(load_usage(base).get(name, {}).get("used_count") or 0),
        "last_used_at": load_usage(base).get(name, {}).get("last_used_at"),
        "state": load_usage(base).get(name, {}).get("state", "untracked"),
        "pinned": bool(load_usage(base).get(name, {}).get("pinned")),
        "files": [{"path": rel, "bytes": size} for rel, size in _skill_files(directory)],
        "bytes": sum(size for _rel, size in _skill_files(directory)),
        "preview": "\n".join(info.path.read_text(encoding="utf-8").splitlines()[:50]),
    }


def readonly_skill_info(
    source_root: Path | str,
    skill: Any,
    *,
    status: str = "read-only",
    trust_level: str = "read-only",
) -> dict[str, Any]:
    """Inspect payload for a skill living outside the user library."""
    files = [{"path": rel, "bytes": size} for rel, size in _skill_files(skill.root)]
    return {
        "name": skill.name,
        "description": skill.description,
        "tags": list(skill.tags),
        "path": str(skill.path),
        "status": status,
        "digest": skill_digest(skill.root),
        "origin": "read-only",
        "source": source_root,
        "trust_level": trust_level,
        "disabled": False,
        "revoked": False,
        "locked": False,
        "pinned": False,
        "files": files,
        "bytes": sum(size for _, size in _skill_files(skill.root)),
        "preview": "\n".join(skill.path.read_text(encoding="utf-8").splitlines()[:50]),
    }


def _deep_audit_python(path: Path, rel: str) -> list[dict[str, str]]:
    issues: list[dict[str, str]] = []
    try:
        tree = ast.parse(path.read_text(encoding="utf-8", errors="ignore"))
    except (SyntaxError, OSError) as exc:
        return [
            {
                "severity": "warning",
                "code": "python_syntax",
                "message": f"cannot parse {rel}: {exc}",
            }
        ]
    risky_imports = {"subprocess", "socket", "urllib", "requests", "httpx"}
    risky_calls = {"eval", "exec", "compile", "__import__"}
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            issues.extend(
                {
                    "severity": "warning",
                    "code": "deep_import",
                    "message": f"{rel}: imports {alias.name}",
                }
                for alias in node.names
                if alias.name.split(".")[0] in risky_imports
            )
        elif isinstance(node, ast.ImportFrom) and node.module:
            if node.module.split(".")[0] in risky_imports:
                issues.append(
                    {
                        "severity": "warning",
                        "code": "deep_import",
                        "message": f"{rel}: imports from {node.module}",
                    }
                )
        elif isinstance(node, ast.Call):
            if isinstance(node.func, ast.Name) and node.func.id in risky_calls:
                issues.append(
                    {
                        "severity": "warning",
                        "code": "deep_call",
                        "message": f"{rel}: calls {node.func.id}()",
                    }
                )
            elif (
                isinstance(node.func, ast.Attribute)
                and node.func.attr in {"system", "popen"}
                and isinstance(node.func.value, ast.Name)
                and node.func.value.id == "os"
            ):
                issues.append(
                    {
                        "severity": "warning",
                        "code": "deep_call",
                        "message": f"{rel}: calls os.{node.func.attr}()",
                    }
                )
    return issues


def _audit_one(
    directory: Path,
    *,
    deep: bool = False,
    manifest: dict[str, Any] | None = None,
) -> tuple[dict[str, Any], list[dict[str, str]]]:
    issues: list[dict[str, str]] = []

    def _issue(severity: str, code: str, message: str) -> None:
        issues.append({"severity": severity, "code": code, "message": message})

    manifest = manifest or {}
    entry = manifest.get(directory.name) or {}
    trust = skill_trust_level(str(entry.get("origin") or ""), str(entry.get("source") or ""))
    if directory.is_symlink():
        _issue("error", "symlink", "skill directory is a symlink")
        return {
            "name": directory.name,
            "dir_name": directory.name,
            "trust_level": trust,
        }, issues
    skill_md = directory / "SKILL.md"
    if not skill_md.is_file():
        _issue("error", "missing_skill_md", "SKILL.md is missing")
        return {
            "name": directory.name,
            "dir_name": directory.name,
            "trust_level": trust,
        }, issues
    try:
        info = load_skill(directory)
    except ValueError as exc:
        _issue("error", "invalid_skill", str(exc))
        return {
            "name": directory.name,
            "dir_name": directory.name,
            "trust_level": trust,
        }, issues
    entry = manifest.get(directory.name) or manifest.get(info.name) or entry
    trust = skill_trust_level(str(entry.get("origin") or ""), str(entry.get("source") or ""))
    if directory.name != info.name:
        _issue(
            "warning",
            "name_mismatch",
            f"directory name {directory.name!r} differs from frontmatter name {info.name!r}",
        )
    if len(info.description) > 60:
        _issue(
            "warning",
            "description_long",
            f"description is {len(info.description)} chars (recommended <= 60)",
        )
    try:
        _check_tree(directory)
    except ValueError as exc:
        _issue("error", "unsafe_tree", str(exc))
    for path in sorted(directory.rglob("*")):
        rel = path.relative_to(directory)
        if any(part in SKIP_PARTS or part.startswith(".") for part in rel.parts):
            continue
        if path.is_symlink():
            _issue("error", "symlink", f"symlink not allowed: {rel.as_posix()}")
            continue
        if not path.is_file():
            continue
        try:
            text = path.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue
        if SECRET_RE.search(text):
            _issue("error", "credential", f"possible credential in {rel.as_posix()}")
        if deep and path.suffix == ".py":
            issues.extend(_deep_audit_python(path, rel.as_posix()))
    meta: dict[str, Any] = {
        "name": info.name,
        "dir_name": directory.name,
        "description": info.description,
        "digest": skill_digest(directory),
        "body_digest": hashlib.sha256(info.body.strip().encode("utf-8")).hexdigest(),
        "trust_level": trust,
    }
    # Hermes audits only hub-installed community/trusted skills. Builtin,
    # user-created and agent-created skills are not scanned by `skills audit`
    # (agent-created writes are gated separately by guard_agent_created).
    if trust in {"community", "trusted"}:
        from . import skill_guard

        scan = skill_guard.scan_skill(directory, source="community", trust_level=trust)
        meta["guard_verdict"] = scan.get("verdict", "dangerous")
        meta["guard_scanned"] = True
        for finding in scan.get("findings", []):
            where = ""
            if finding.get("file"):
                where = f" ({finding['file']}:{finding.get('line', 0)})"
            # Audit is a review report, never an enforcement gate.
            _issue(
                "warning",
                f"guard_{finding.get('pattern_id') or 'finding'}",
                f"{finding.get('severity', '')}: {finding.get('description', '')}{where}",
            )
    else:
        meta["guard_verdict"] = "skipped"
        meta["guard_scanned"] = False
    return meta, issues


def audit_library(
    root: Path | str, *, name: str | None = None, deep: bool = False
) -> dict[str, Any]:
    """Static audit: validation, credentials, symlinks, duplicate content/names.

    ``deep=True`` also runs a lightweight AST scan over Python files in a skill.
    """
    base = Path(root).expanduser()
    results: list[dict[str, Any]] = []
    manifest = read_manifest(base)
    if base.is_dir():
        for directory in sorted(base.iterdir()):
            if not directory.is_dir() or directory.name.startswith("."):
                continue
            if name is not None and directory.name != name:
                continue
            meta, issues = _audit_one(directory, deep=deep, manifest=manifest)
            if directory.name in read_revoked(base) or meta.get("name") in read_revoked(base):
                issues.append(
                    {
                        "severity": "warning",
                        "code": "revoked",
                        "message": "skill is on the revocation list",
                    }
                )
            results.append(
                {**meta, "ok": not any(i["severity"] == "error" for i in issues), "issues": issues}
            )
        by_hash: dict[str, list[str]] = {}
        by_name: dict[str, dict[str, Any]] = {}
        for row in results:
            body_digest = row.get("body_digest")
            if body_digest:
                by_hash.setdefault(body_digest, []).append(row["name"])
            if row.get("digest"):
                by_name[row["name"]] = row
        for names in by_hash.values():
            if len(names) > 1:
                for row in results:
                    if row.get("name") in names:
                        others = ", ".join(n for n in names if n != row["name"])
                        row["issues"].append(
                            {
                                "severity": "warning",
                                "code": "duplicate_content",
                                "message": f"identical content to: {others}",
                            }
                        )
        keys = sorted(by_name)
        for i, left in enumerate(keys):
            for right in keys[i + 1 :]:
                ratio = SequenceMatcher(None, left, right).ratio()
                if ratio >= 0.82:
                    for row in results:
                        other = right if row.get("name") == left else left
                        if row.get("name") in (left, right):
                            row["issues"].append(
                                {
                                    "severity": "warning",
                                    "code": "similar_name",
                                    "message": f"name similar to {other!r} ({ratio:.2f})",
                                }
                            )
    errors = sum(1 for row in results for issue in row["issues"] if issue["severity"] == "error")
    warnings = sum(
        1 for row in results for issue in row["issues"] if issue["severity"] == "warning"
    )
    trust_counts: dict[str, int] = {}
    for row in results:
        level = str(row.get("trust_level") or "unknown")
        trust_counts[level] = trust_counts.get(level, 0) + 1
    return {
        "root": str(base),
        "ok": errors == 0,
        "summary": {
            "skills": len(results),
            "errors": errors,
            "warnings": warnings,
            "guard_scanned": sum(1 for row in results if row.get("guard_scanned")),
            "guard_skipped": sum(1 for row in results if not row.get("guard_scanned")),
            "trust": trust_counts,
        },
        "results": results,
    }


def uninstall_skill(root: Path | str, name: str) -> dict[str, str]:
    """Archive an installed skill under ``.archive/<name>-<timestamp>`` (recoverable)."""
    if not NAME_RE.match(name or ""):
        raise ValueError(f"invalid skill name: {name!r}")
    base = Path(root).expanduser()
    dest = base / name
    if not dest.is_dir() or dest.is_symlink():
        raise ValueError(f"skill {name!r} is not installed in {base}")
    if is_skill_locked(base, name):
        raise ValueError(f"skill {name!r} is locked; run `skills curator unlock {name}` first")
    archive_root = base / ".archive"
    archive_root.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
    target = archive_root / f"{name}-{stamp}"
    shutil.move(str(dest), str(target))
    entries = read_manifest(base)
    if name in entries:
        del entries[name]
        write_manifest(base, entries)
    with _with_usage_lock(base):
        usage = _read_usage(base)
        if name in usage:
            usage[name]["state"] = "archived"
            usage[name]["archived_to"] = str(target)
            _write_usage(base, usage)
    append_skill_audit(base.parent, "UNINSTALL", name, detail="archived")
    return {"name": name, "archived": str(target)}


def list_archives(root: Path | str, name: str | None = None) -> list[Path]:
    base = Path(root).expanduser()
    archive_root = base / ".archive"
    if not archive_root.is_dir():
        return []
    dirs = [p for p in archive_root.iterdir() if p.is_dir() and not p.is_symlink()]
    if name is not None:
        dirs = [p for p in dirs if p.name.startswith(f"{name}-")]
    return sorted(dirs, reverse=True)


def restore_skill(root: Path | str, name: str, *, archive: str | None = None) -> dict[str, str]:
    """Restore a skill archived by :func:`uninstall_skill`."""
    if not NAME_RE.match(name or ""):
        raise ValueError(f"invalid skill name: {name!r}")
    base = Path(root).expanduser()
    dest = base / name
    if dest.exists():
        raise FileExistsError(f"skill {name!r} already exists in {base}")
    if archive:
        chosen = Path(archive).name
        if chosen != archive or not chosen.startswith(f"{name}-"):
            raise ValueError(f"invalid archive name: {archive!r}")
        target = base / ".archive" / chosen
        if not target.is_dir():
            raise ValueError(f"archive not found: {archive}")
    else:
        candidates = list_archives(base, name)
        if not candidates:
            raise ValueError(f"no archived copies for skill {name!r}")
        target = candidates[0]
    load_skill(target)  # validate before restoring
    shutil.move(str(target), str(dest))
    record_skill_use(base, name)
    append_skill_audit(base.parent, "RESTORE", name, detail=f"archive={target.name}")
    return {"name": name, "restored": str(dest), "archive": target.name}


def export_snapshot(root: Path | str) -> dict[str, Any]:
    """Export installed skill configurations (metadata only; no content/secrets)."""
    base = Path(root).expanduser()
    usage = load_usage(base)
    revoked = read_revoked(base)
    skills: list[dict[str, Any]] = []
    for row in library_entries(base):
        if not row.get("valid"):
            continue
        entry = usage.get(row["name"], {})
        skills.append(
            {
                "name": row["name"],
                "description": row.get("description", ""),
                "origin": row.get("origin", ""),
                "source": row.get("source", ""),
                "digest": row.get("digest", ""),
                "disabled": bool(row.get("disabled")),
                "pinned": bool(entry.get("pinned")),
                "state": entry.get("state", "untracked"),
                "revoked": row["name"] in revoked,
            }
        )
    return {
        "version": 1,
        "exported_at": round(time.time(), 3),
        "root": str(base),
        "skills": skills,
    }


def import_snapshot(
    root: Path | str, snapshot: dict[str, Any], *, force: bool = False
) -> dict[str, Any]:
    """Reinstall skills described by :func:`export_snapshot` from recorded sources.

    ``force`` overrides a caution scan verdict for new installs; overwriting an
    already-installed skill is independent of that flag.
    """
    base = Path(root).expanduser()
    if not isinstance(snapshot, dict) or not isinstance(snapshot.get("skills"), list):
        raise ValueError("invalid snapshot: expected {'skills': [...]}")
    installed: list[str] = []
    skipped: list[str] = []
    errors: list[dict[str, str]] = []
    current = {row["name"]: row for row in library_entries(base) if row.get("valid")}
    for item in snapshot["skills"]:
        if not isinstance(item, dict):
            continue
        name = str(item.get("name") or "")
        if not NAME_RE.match(name):
            errors.append({"name": name, "error": "invalid skill name"})
            continue
        if name in read_revoked(base):
            errors.append({"name": name, "error": "skill is revoked"})
            continue
        row = current.get(name)
        if row is not None and row.get("digest") == item.get("digest"):
            if bool(item.get("disabled")) != bool(row.get("disabled")):
                set_skill_disabled(base, name, bool(item.get("disabled")))
            if bool(item.get("pinned")) != bool(row.get("pinned")):
                set_skill_pin(base, name, bool(item.get("pinned")))
            skipped.append(name)
            continue
        source = str(item.get("source") or "").strip()
        if not source:
            errors.append({"name": name, "error": "no source in snapshot"})
            continue
        try:
            install_skill(
                source,
                base,
                force=True,
                scan_force=bool(force),
                origin=str(item.get("origin") or ""),
            )
            set_skill_disabled(base, name, bool(item.get("disabled")))
            set_skill_pin(base, name, bool(item.get("pinned")))
        except (ValueError, OSError) as exc:
            errors.append({"name": name, "error": str(exc)[:300]})
            continue
        installed.append(name)
    return {
        "ok": not errors,
        "installed": installed,
        "skipped": skipped,
        "errors": errors,
    }


def diff_bundled_skill(
    bundled_source: Path | str, name: str, workspaces: Sequence[Path | str]
) -> dict[str, Any]:
    """Diff a bundled skill's SKILL.md against its copies in session workspaces."""
    if not NAME_RE.match(name or ""):
        raise ValueError(f"invalid skill name: {name!r}")
    src = _bundled_root(bundled_source) / name
    if not (src / "SKILL.md").is_file():
        raise ValueError(f"no bundled skill named {name!r}")
    before = (src / "SKILL.md").read_text(encoding="utf-8", errors="replace")
    rows: list[dict[str, Any]] = []
    for ws_raw in workspaces:
        ws = Path(ws_raw).expanduser()
        installed = ws / "skills" / name / "SKILL.md"
        if not installed.is_file():
            continue
        after = installed.read_text(encoding="utf-8", errors="replace")
        diff = "".join(
            unified_diff(
                before.splitlines(keepends=True),
                after.splitlines(keepends=True),
                fromfile=f"bundled/{name}/SKILL.md",
                tofile=f"workspace/{ws.name}/{name}/SKILL.md",
            )
        )
        rows.append(
            {
                "workspace": str(ws),
                "installed": str(installed),
                "changed": bool(diff),
                "diff": diff,
            }
        )
    return {
        "name": name,
        "bundled": str(src),
        "workspaces": rows,
        "changed": any(row["changed"] for row in rows),
    }


def repair_official_bundled_skill(
    workspaces: Sequence[Path | str],
    bundled_source: Path | str,
    name: str,
    *,
    restore: bool = False,
    dry_run: bool = False,
) -> dict[str, Any]:
    """Backfill missing bundled-skill copies and optionally restore modified ones."""
    if not NAME_RE.match(name or ""):
        raise ValueError(f"invalid skill name: {name!r}")
    root = _bundled_root(bundled_source)
    src = root / name
    if not (src / "SKILL.md").is_file():
        raise ValueError(f"no bundled skill named {name!r}")
    src_digests = _skill_tree_digests(src)
    results: list[dict[str, Any]] = []
    for ws_raw in workspaces:
        ws = Path(ws_raw).expanduser()
        if not ws.is_dir():
            continue
        dst = ws / "skills" / name
        if not dst.exists():
            if dry_run:
                results.append({"workspace": str(ws), "action": "would_backfill"})
            else:
                res = restore_bundled_skill_in_workspace(ws, root, name)
                results.append({"workspace": str(ws), "action": "backfilled", "result": res})
            continue
        if _skill_tree_digests(dst) == src_digests:
            results.append({"workspace": str(ws), "action": "ok"})
            continue
        if restore:
            if dry_run:
                results.append({"workspace": str(ws), "action": "would_restore"})
            else:
                res = restore_bundled_skill_in_workspace(ws, root, name)
                results.append({"workspace": str(ws), "action": "restored", "result": res})
            continue
        results.append({"workspace": str(ws), "action": "kept-modified"})
    return {
        "ok": True,
        "name": name,
        "bundled": str(src),
        "restore": restore,
        "dry_run": dry_run,
        "results": results,
        "backfilled": [r["workspace"] for r in results if r["action"] == "backfilled"],
        "restored": [r["workspace"] for r in results if r["action"] == "restored"],
        "kept": [r["workspace"] for r in results if r["action"] == "kept-modified"],
    }


def list_modified_bundled_skills(
    bundled_source: Path | str, workspaces: Sequence[Path | str]
) -> list[dict[str, str]]:
    """Workspace copies of bundled skills whose content differs from the bundled source."""
    base = _bundled_root(bundled_source)
    rows: list[dict[str, str]] = []
    for info in iter_skills(base):
        src_digests = _skill_tree_digests(info.root)
        for ws_raw in workspaces:
            ws = Path(ws_raw).expanduser()
            copy = ws / "skills" / info.name
            if not copy.is_dir() or _skill_tree_digests(copy) == src_digests:
                continue
            rows.append(
                {
                    "name": info.name,
                    "status": "modified",
                    "workspace": str(ws),
                    "bundled": str(info.root),
                }
            )
    return rows


def diff_skill(root: Path | str, name: str) -> dict[str, Any]:
    """Unified diff between an installed skill's SKILL.md and its recorded local source."""
    if not NAME_RE.match(name or ""):
        raise ValueError(f"invalid skill name: {name!r}")
    base = Path(root).expanduser()
    entry = read_manifest(base).get(name)
    if not entry:
        raise ValueError(f"skill {name!r} has no manifest record")
    source = str(entry.get("source") or "").strip()
    if not source:
        raise ValueError(f"skill {name!r} has no recorded source")
    if _is_git_source(source) or _is_remote_skill_url(source):
        raise ValueError("diff requires a local recorded source")
    src_dir = Path(source).expanduser()
    src_md = src_dir / "SKILL.md" if src_dir.is_dir() else src_dir
    if not src_md.is_file():
        raise ValueError(f"recorded source not found: {source}")
    installed = base / name / "SKILL.md"
    if not installed.is_file():
        raise ValueError(f"skill {name!r} is not installed in {base}")
    before = src_md.read_text(encoding="utf-8", errors="replace")
    after = installed.read_text(encoding="utf-8", errors="replace")
    diff = "".join(
        unified_diff(
            before.splitlines(keepends=True),
            after.splitlines(keepends=True),
            fromfile=f"source/{name}/SKILL.md",
            tofile=f"installed/{name}/SKILL.md",
        )
    )
    return {"name": name, "source": str(src_dir), "changed": bool(diff), "diff": diff}


def update_skill(root: Path | str, name: str) -> InstallResult:
    """Reinstall an installed skill from its manifest-recorded local source."""
    if not NAME_RE.match(name or ""):
        raise ValueError(f"invalid skill name: {name!r}")
    base = Path(root).expanduser()
    entry = read_manifest(base).get(name)
    if not entry:
        raise ValueError(f"skill {name!r} has no manifest record")
    source = str(entry.get("source") or "").strip()
    if not source:
        raise ValueError(f"skill {name!r} has no recorded source")
    if (
        not (_is_remote_skill_url(source) or _is_git_source(source))
        and not Path(source).expanduser().exists()
    ):
        raise ValueError(f"recorded source not found: {source}")
    return install_skill(
        source,
        base,
        force=True,
        scan_force=False,
        manifest=True,
        origin=entry.get("origin", ""),
    )


def consolidate_suggestions(root: Path | str, *, include_ignored: bool = False) -> dict[str, Any]:
    """Read-only heuristic keeper recommendation for each near-duplicate cluster."""
    base = Path(root).expanduser()
    rows = {r["name"]: r for r in library_entries(base) if r.get("valid", True)}
    dups = find_duplicates(base, include_ignored=include_ignored)
    clusters: list[dict[str, Any]] = []
    for cluster in dups.get("near_duplicates", []):
        names = [n for n in cluster.get("skills", []) if n in rows]
        if len(names) < 2:
            continue
        scored: list[tuple[float, str, list[str]]] = []
        for name in names:
            row = rows[name]
            skill_dir = base / row.get("dir_name", name)
            ref_files = 0
            for sub in ("references", "scripts", "templates"):
                folder = skill_dir / sub
                if folder.is_dir():
                    ref_files += sum(
                        1 for p in folder.rglob("*") if p.is_file() and not p.is_symlink()
                    )
            body_bytes = 0
            try:
                body_bytes = (skill_dir / "SKILL.md").stat().st_size
            except OSError:
                pass
            score = 0.0
            reasons: list[str] = []
            if row.get("pinned"):
                score += 1000.0
                reasons.append("pinned")
            state = row.get("state", "untracked")
            state_bonus = {"active": 100.0, "stale": 10.0, "untracked": 30.0}.get(state, 0.0)
            score += state_bonus
            used = int(row.get("used_count") or 0)
            if used:
                score += min(200.0, used * 20.0)
                reasons.append(f"used {used}x")
            if ref_files:
                score += min(80.0, ref_files * 15.0)
                reasons.append(f"{ref_files} support files")
            score += min(40.0, body_bytes / 2000.0)
            if row.get("status") == "clean":
                score += 10.0
            if row.get("disabled"):
                score -= 20.0
            if row.get("revoked"):
                score -= 100.0
            scored.append((score, name, reasons))
        scored.sort(key=lambda item: (-item[0], item[1]))
        top_score, keep_name, _ = scored[0]
        close = len(scored) > 1 and (top_score - scored[1][0]) < 10.0
        pinned_names = [n for n in names if rows[n].get("pinned")]
        if len(pinned_names) > 1:
            close = True
        archive = [{"name": n, "score": round(s, 2), "reasons": rs} for s, n, rs in scored[1:]]
        details: list[dict[str, Any]] = []
        bodies: dict[str, str] = {}
        for name in names:
            row = rows[name]
            skill_dir = base / row.get("dir_name", name)
            file_list = [p for p in skill_dir.rglob("*") if p.is_file() and not p.is_symlink()]
            body = ""
            try:
                body = (skill_dir / "SKILL.md").read_text(encoding="utf-8", errors="ignore")[:4000]
            except OSError:
                pass
            bodies[name] = body.lower()
            details.append(
                {
                    "name": name,
                    "description": str(row.get("description") or "")[:300],
                    "bytes": sum(p.stat().st_size for p in file_list),
                    "files": len(file_list),
                    "state": row.get("state", "untracked"),
                    "used_count": int(row.get("used_count") or 0),
                    "pinned": bool(row.get("pinned")),
                }
            )
        max_desc_sim = 0.0
        max_body_sim = 0.0
        for i in range(len(names)):
            for j in range(i + 1, len(names)):
                da = details[i]["description"].lower()
                db = details[j]["description"].lower()
                max_desc_sim = max(max_desc_sim, SequenceMatcher(None, da, db).ratio())
                max_body_sim = max(
                    max_body_sim, SequenceMatcher(None, bodies[names[i]], bodies[names[j]]).ratio()
                )
        recommendation = (
            "keep_both" if max_desc_sim < 0.45 and max_body_sim < 0.45 else "review_merge"
        )
        clusters.append(
            {
                "skills": sorted(names),
                "keep": keep_name,
                "keep_score": round(top_score, 2),
                "keep_reasons": scored[0][2],
                "archive": archive,
                "ambiguous": close,
                "details": details,
                "similarity": {
                    "description": round(max_desc_sim, 3),
                    "body": round(max_body_sim, 3),
                },
                "recommendation": recommendation,
                "commands": [f"agent3 skills uninstall {a['name']}" for a in archive],
            }
        )
    return {
        "clusters": clusters,
        "summary": {
            "clusters": len(clusters),
            "archive_candidates": sum(len(c["archive"]) for c in clusters),
            "ambiguous": sum(1 for c in clusters if c["ambiguous"]),
        },
    }


def build_consolidation_prompt(
    root: Path | str, *, include_ignored: bool = False, max_chars: int = 12_000
) -> tuple[str, str]:
    """Prompt asking a model to semantically review near-duplicate skill clusters."""
    base = Path(root).expanduser()
    report = consolidate_suggestions(base, include_ignored=include_ignored)
    clusters = report.get("clusters", [])
    if not clusters:
        return "", ""
    system = (
        "You review a skill library for redundant skills.  Only use the supplied "
        "SKILL.md excerpts; do not invent capabilities.  For each cluster decide "
        "whether the skills are truly duplicates or distinct: recommendation must "
        "be one of keep_both, merge, archive_one.  Reply ONLY JSON: "
        '{"clusters":[{"skills":["..."],"recommendation":"keep_both|merge|archive_one",'
        '"keep":"<name or empty>","reason":"<short reason>"}]}.  Never rename skills '
        "and never remove content; this is advice only."
    )
    blocks: list[str] = []
    used = 0
    for idx, cluster in enumerate(clusters, 1):
        lines = [
            f"## Cluster {idx}: {', '.join(cluster['skills'])}",
            f"similarity: desc={cluster.get('similarity', {}).get('description')} "
            f"body={cluster.get('similarity', {}).get('body')}",
        ]
        for detail in cluster.get("details", []):
            lines.append(
                f"- {detail['name']}: {detail['description']} "
                f"({detail['bytes']}B, {detail['files']} files, {detail['state']}, "
                f"used {detail['used_count']})"
            )
            try:
                body = (base / detail["name"] / "SKILL.md").read_text(
                    encoding="utf-8", errors="ignore"
                )[:1800]
            except OSError:
                body = ""
            lines.append("```markdown\n" + body.strip() + "\n```")
        block = "\n".join(lines)
        if used + len(block) > max_chars:
            remaining = max_chars - used
            if remaining > 120:
                blocks.append(block[:remaining])
            break
        blocks.append(block)
        used += len(block) + 2
    return system, "\n\n".join(blocks)


def apply_llm_consolidation(
    model: Any,
    root: Path | str,
    *,
    include_ignored: bool = False,
    model_name: str = "",
) -> dict[str, Any]:
    """One read-only model call proposing semantic duplicate advice; no mutation."""
    system, user = build_consolidation_prompt(root, include_ignored=include_ignored)
    base_report = consolidate_suggestions(root, include_ignored=include_ignored)
    base_clusters = base_report.get("clusters", [])
    result: dict[str, Any] = {
        "clusters": base_clusters,
        "usage": {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0},
        "cost_cny": 0.0,
        "error": None,
    }
    if not user:
        result["error"] = "no duplicate clusters to review"
        return result
    try:
        from langchain_core.messages import HumanMessage, SystemMessage

        reply = model.invoke([SystemMessage(content=system), HumanMessage(content=user)])
    except Exception as exc:
        result["error"] = f"{type(exc).__name__}: {exc}"[:300]
        return result
    usage = getattr(reply, "usage_metadata", None) or {}
    prompt_tokens = int(usage.get("input_tokens") or 0)
    completion_tokens = int(usage.get("output_tokens") or 0)
    from . import llm as LLM

    resolved_name = (
        model_name
        or getattr(model, "model_name", None)
        or getattr(model, "model", None)
        or "deepseek-flash"
    )
    result["usage"] = {
        "prompt_tokens": prompt_tokens,
        "completion_tokens": completion_tokens,
        "total_tokens": prompt_tokens + completion_tokens,
    }
    result["cost_cny"] = LLM.cost_cny(
        str(resolved_name), prompt_tokens, completion_tokens, LLM.cache_read_of(usage)
    )
    try:
        from .self_review import _extract_json

        payload = _extract_json(str(getattr(reply, "content", "") or ""))
    except Exception as exc:
        result["error"] = f"invalid model reply: {type(exc).__name__}: {exc}"[:300]
        return result
    rows = payload.get("clusters") if isinstance(payload, dict) else payload
    if not isinstance(rows, list):
        result["error"] = "model reply missing clusters list"
        return result
    by_key = {frozenset(c["skills"]): c for c in base_clusters}
    allowed = {"keep_both", "merge", "archive_one"}
    for row in rows:
        if not isinstance(row, dict):
            continue
        names = row.get("skills")
        if not isinstance(names, list):
            continue
        cluster = by_key.get(frozenset(str(n) for n in names))
        if cluster is None:
            continue
        rec = str(row.get("recommendation") or "").strip()
        if rec not in allowed:
            continue
        keep = str(row.get("keep") or "").strip()
        if rec == "archive_one" and keep not in cluster["skills"]:
            rec = "merge"
        cluster["llm_recommendation"] = rec
        cluster["llm_keep"] = keep if keep in cluster["skills"] else ""
        cluster["llm_reason"] = str(row.get("reason") or "")[:500]
    return result


def check_upstream(root: Path | str, name: str) -> dict[str, Any]:
    """Compare one manifest-tracked remote/git skill against its upstream content."""
    if not NAME_RE.match(name or ""):
        raise ValueError(f"invalid skill name: {name!r}")
    base = Path(root).expanduser()
    entry = read_manifest(base).get(name)
    if not entry:
        return {"name": name, "status": "unmanaged", "outdated": False, "local_modified": False}
    source = str(entry.get("source") or "").strip()
    if not source:
        return {"name": name, "status": "no_source", "outdated": False, "local_modified": False}
    if not (_is_remote_skill_url(source) or _is_git_source(source)):
        return {"name": name, "status": "unsupported", "outdated": False, "local_modified": False}
    skill_dir = base / name
    current_hash = skill_digest(skill_dir) if skill_dir.is_dir() else ""
    manifest_hash = str(entry.get("hash") or "")
    local_modified = bool(current_hash) and current_hash != manifest_hash
    try:
        with tempfile.TemporaryDirectory(prefix="agent3-upstream-check-") as td:
            local = _materialize_skill_source(source, Path(td))
            info = load_skill(local)
            _check_tree(info.root)
            upstream_hash = skill_digest(info.root)
    except Exception as exc:
        return {
            "name": name,
            "status": "error",
            "outdated": False,
            "local_modified": local_modified,
            "error": str(exc)[:300],
        }
    outdated = upstream_hash != manifest_hash
    return {
        "name": name,
        "status": "outdated" if outdated else "current",
        "outdated": outdated,
        "local_modified": local_modified,
        "source": source,
        "current_hash": current_hash,
        "manifest_hash": manifest_hash,
        "upstream_hash": upstream_hash,
    }


def check_upstreams(root: Path | str, name: str | None = None) -> dict[str, Any]:
    base = Path(root).expanduser()
    if name:
        rows = [check_upstream(base, name)]
    else:
        rows = []
        for skill_name, entry in sorted(read_manifest(base).items()):
            source = str(entry.get("source") or "").strip()
            if source and (_is_remote_skill_url(source) or _is_git_source(source)):
                rows.append(check_upstream(base, skill_name))
    summary = {
        "checked": len(rows),
        "outdated": sum(1 for r in rows if r.get("outdated")),
        "current": sum(1 for r in rows if r.get("status") == "current"),
        "local_modified": sum(1 for r in rows if r.get("local_modified")),
        "errors": sum(1 for r in rows if r.get("status") == "error"),
        "unsupported": sum(
            1 for r in rows if r.get("status") in {"unsupported", "no_source", "unmanaged"}
        ),
    }
    return {"skills": rows, "summary": summary}


MAX_BACKUP_FILES = 2000
MAX_BACKUP_BYTES = 50_000_000


def _backup_member_rel(name: str) -> Path:
    raw = str(name or "")
    if not raw or raw.startswith("/") or "\\" in raw:
        raise ValueError(f"unsafe backup member path: {name!r}")
    rel = Path(raw)
    if any(part in {"", ".", ".."} for part in rel.parts):
        raise ValueError(f"unsafe backup member path: {name!r}")
    return rel


def verify_library_backup(archive: Path | str) -> dict[str, Any]:
    """Validate a skills backup tarball without extracting or executing anything."""
    path = Path(archive).expanduser()
    if not path.is_file():
        raise ValueError(f"backup not found: {path}")
    files = 0
    total = 0
    seen: set[str] = set()
    skills: set[str] = set()
    metadata: list[str] = []
    try:
        with tarfile.open(path, "r:gz") as tar:
            for member in tar.getmembers():
                if member.isdir():
                    continue
                if member.issym() or member.islnk() or not member.isfile():
                    raise ValueError(f"backup contains non-regular member: {member.name!r}")
                rel = _backup_member_rel(member.name)
                key = rel.as_posix()
                if key in seen:
                    raise ValueError(f"duplicate backup member: {key}")
                seen.add(key)
                files += 1
                total += int(member.size or 0)
                if files > MAX_BACKUP_FILES:
                    raise ValueError(f"backup has too many files (max {MAX_BACKUP_FILES})")
                if total > MAX_BACKUP_BYTES:
                    raise ValueError(f"backup is too large (max {MAX_BACKUP_BYTES} bytes)")
                top = rel.parts[0]
                if len(rel.parts) == 1:
                    if top not in _BACKUP_FILES:
                        raise ValueError(f"backup contains unknown root file: {top!r}")
                    metadata.append(top)
                else:
                    if top.startswith(".") or top == BACKUP_DIR:
                        raise ValueError(f"backup contains unsafe root dir: {top!r}")
                    if any(part.startswith(".") or part in SKIP_PARTS for part in rel.parts):
                        raise ValueError(f"backup contains hidden/skipped path: {key}")
                    skills.add(top)
            for skill in sorted(skills):
                if f"{skill}/SKILL.md" not in seen:
                    raise ValueError(f"backup skill {skill!r} has no SKILL.md")
    except tarfile.TarError as exc:
        raise ValueError(f"invalid backup archive: {exc}") from exc
    return {
        "archive": str(path),
        "skills": sorted(skills),
        "metadata": sorted(metadata),
        "files": files,
        "bytes": total,
    }


def restore_library_backup(
    root: Path | str,
    archive: Path | str,
    *,
    apply: bool = False,
    metadata: bool = False,
) -> dict[str, Any]:
    """Restore skills from a backup; dry-run by default, pre-backup on apply."""
    verified = verify_library_backup(archive)
    if not apply:
        return {"applied": False, **verified}
    base = Path(root).expanduser()
    base.mkdir(parents=True, exist_ok=True)
    pre_backup = create_library_backup(base, base.parent / BACKUP_DIR)
    tmpdir = Path(tempfile.mkdtemp(prefix="agent3-restore-", dir=str(base.parent)))
    try:
        with tarfile.open(Path(archive).expanduser(), "r:gz") as tar:
            for member in tar.getmembers():
                if not member.isfile():
                    continue
                rel = _backup_member_rel(member.name)
                dest = tmpdir / rel
                dest.parent.mkdir(parents=True, exist_ok=True)
                extracted = tar.extractfile(member)
                if extracted is None:
                    raise ValueError(f"cannot read backup member: {member.name!r}")
                dest.write_bytes(extracted.read())
                try:
                    dest.chmod(0o644)
                except OSError:
                    pass
        for dirname in verified["skills"]:
            staged = tmpdir / dirname
            load_skill(staged)
            _check_tree(staged)
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
        archive_root = base / ".archive"
        restore_archive = archive_root / f"pre-restore-{stamp}"
        archived: list[str] = []
        restored: list[str] = []
        for dirname in verified["skills"]:
            dest = base / dirname
            if dest.exists():
                restore_archive.mkdir(parents=True, exist_ok=True)
                target = restore_archive / dirname
                shutil.move(str(dest), str(target))
                archived.append(str(target))
            shutil.move(str(tmpdir / dirname), str(dest))
            restored.append(dirname)
        manifest_merged = 0
        try:
            archive_manifest = read_manifest(tmpdir)
        except (OSError, ValueError):
            archive_manifest = {}
        if archive_manifest:
            current_manifest = read_manifest(base)
            for dirname in restored:
                try:
                    info = load_skill(base / dirname)
                except ValueError:
                    continue
                entry = archive_manifest.get(info.name) or archive_manifest.get(dirname)
                if entry:
                    current_manifest[info.name] = entry
                    manifest_merged += 1
            if manifest_merged:
                write_manifest(base, current_manifest)
        metadata_restored: list[str] = []
        if metadata:
            for fname in sorted(_BACKUP_FILES - {MANIFEST_FILE}):
                staged_file = tmpdir / fname
                if not staged_file.is_file():
                    continue
                dest_file = base / fname
                tmp_file = dest_file.with_suffix(dest_file.suffix + ".restore-tmp")
                tmp_file.write_bytes(staged_file.read_bytes())
                try:
                    tmp_file.chmod(0o600)
                except OSError:
                    pass
                tmp_file.replace(dest_file)
                metadata_restored.append(fname)
        return {
            "applied": True,
            **verified,
            "restored": restored,
            "archived_existing": archived,
            "pre_backup": pre_backup["path"],
            "manifest_merged": manifest_merged,
            "metadata_restored": metadata_restored,
        }
    finally:
        shutil.rmtree(tmpdir, ignore_errors=True)


BACKUP_DIR = "skill_backups"
_BACKUP_FILES = frozenset(
    {
        MANIFEST_FILE,
        DISABLED_FILE,
        REVOKED_FILE,
        USAGE_FILE,
        CURATOR_STATE_FILE,
        CURATOR_LEDGER,
        DUPLICATE_IGNORES_FILE,
        ".skill_ledger.jsonl",
    }
)


def create_library_backup(
    root: Path | str, backup_dir: Path | str | None = None, *, now: float | None = None
) -> dict[str, Any]:
    """Archive active skill dirs + library metadata into a 0600 tar.gz."""
    base = Path(root).expanduser()
    if not base.is_dir():
        raise ValueError(f"skills library not found: {base}")
    out_dir = Path(backup_dir).expanduser() if backup_dir else base.parent / BACKUP_DIR
    out_dir.mkdir(parents=True, exist_ok=True)
    try:
        out_dir.chmod(0o700)
    except OSError:
        pass
    stamp = time.strftime("%Y%m%d-%H%M%S", time.localtime(now))
    dest = out_dir / f"skills-{stamp}.tar.gz"
    counter = 1
    while dest.exists():
        dest = out_dir / f"skills-{stamp}-{counter}.tar.gz"
        counter += 1
    tmp = out_dir / f".{dest.name}.tmp"
    skills = 0
    files = 0
    try:
        with tarfile.open(tmp, "w:gz") as tar:
            for entry in sorted(base.iterdir()):
                if entry.is_symlink():
                    continue
                if entry.is_dir():
                    if entry.name.startswith(".") or entry.name == BACKUP_DIR:
                        continue
                    if not (entry / "SKILL.md").is_file():
                        continue
                    skills += 1
                    for path in sorted(entry.rglob("*")):
                        if path.is_symlink():
                            continue
                        rel = path.relative_to(base)
                        if any(part in SKIP_PARTS or part.startswith(".") for part in rel.parts):
                            continue
                        if not path.is_file():
                            continue
                        tar.add(path, arcname=rel.as_posix(), recursive=False)
                        files += 1
                elif entry.is_file() and entry.name in _BACKUP_FILES:
                    tar.add(entry, arcname=entry.name, recursive=False)
                    files += 1
        tmp.chmod(0o600)
        tmp.replace(dest)
    finally:
        if tmp.exists():
            tmp.unlink(missing_ok=True)
    pruned: list[str] = []
    try:
        from ..infra import config as _cfg

        pruned = prune_library_backups(out_dir, _cfg.curator_backup_keep())
    except ImportError:
        pruned = []
    return {
        "path": str(dest),
        "skills": skills,
        "files": files,
        "bytes": dest.stat().st_size,
        "pruned": pruned,
    }


def prune_library_backups(backup_dir: Path | str, keep: int) -> list[str]:
    """Delete oldest ``skills-*.tar.gz`` backups beyond ``keep`` (keep <= 0 = no-op)."""
    if keep <= 0:
        return []
    rows = list_library_backups(backup_dir)
    removed: list[str] = []
    for row in rows[keep:]:
        target = Path(str(row["path"]))
        try:
            target.unlink()
        except OSError:
            continue
        removed.append(str(row["name"]))
    return removed


def list_library_backups(backup_dir: Path | str | None = None) -> list[dict[str, Any]]:
    if backup_dir is None:
        return []
    folder = Path(backup_dir).expanduser()
    if not folder.is_dir():
        return []
    rows: list[dict[str, Any]] = []
    for path in folder.glob("skills-*.tar.gz"):
        if not path.is_file() or path.is_symlink():
            continue
        stat_obj = path.stat()
        rows.append(
            {
                "name": path.name,
                "path": str(path),
                "bytes": stat_obj.st_size,
                "mtime": stat_obj.st_mtime,
            }
        )
    rows.sort(key=lambda r: (r["mtime"], r["name"]), reverse=True)
    return rows


def library_report(root: Path | str, backup_dir: Path | str | None = None) -> dict[str, Any]:
    base = Path(root).expanduser()
    rows = library_entries(base)
    usage = load_usage(base)
    states: dict[str, int] = {}
    names = {str(row["name"]) for row in rows} | set(usage)
    for name in names:
        state = str((usage.get(name) or {}).get("state") or "untracked")
        states[state] = states.get(state, 0) + 1
    check = library_check(base)
    dups = find_duplicates(base)
    state_doc = read_curator_state(base)
    backups = list_library_backups(backup_dir) if backup_dir is not None else []
    trust_counts: dict[str, int] = {}
    for row in rows:
        level = str(row.get("trust_level") or "unknown")
        trust_counts[level] = trust_counts.get(level, 0) + 1
    return {
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "library": str(base),
        "skills": len(rows),
        "trust": trust_counts,
        "audit": skill_audit_stats(base.parent),
        "states": states,
        "untracked": states.get("untracked", 0),
        "pinned": sum(1 for r in rows if r.get("pinned")),
        "locked": len(locked_skill_names(base)),
        "disabled": sum(1 for r in rows if r.get("disabled")),
        "revoked": sum(1 for r in rows if r.get("revoked")),
        "issues": [
            {"severity": i["severity"], "name": i["name"], "code": i["code"]}
            for i in check["issues"]
        ],
        "check": check["summary"],
        "duplicates": dups["summary"],
        "duplicate_clusters": dups["near_duplicates"][:10],
        "curator": {
            "last_run_at": state_doc.get("last_run_at"),
            "paused": bool(state_doc.get("paused")),
        },
        "backups": len(backups),
        "latest_backup": backups[0]["path"] if backups else None,
    }


__all__ = [
    "BACKUP_DIR",
    "CURATOR_LEDGER",
    "CURATOR_STATE_FILE",
    "DISABLED_FILE",
    "DUPLICATE_IGNORES_FILE",
    "MANIFEST_FILE",
    "MAX_BYTES",
    "MAX_FILES",
    "REVOKED_FILE",
    "USAGE_FILE",
    "InstallResult",
    "SkillInfo",
    "apply_llm_consolidation",
    "archive_curator_skill",
    "audit_library",
    "build_consolidation_prompt",
    "bundled_skill_names",
    "candidate_project_skill_dirs",
    "check_upstream",
    "check_upstreams",
    "consolidate_suggestions",
    "create_library_backup",
    "curate_library",
    "curator_adopt_skills",
    "curator_due",
    "curator_list_unmanaged",
    "curator_prune",
    "curator_purge_archives",
    "curator_status",
    "curator_usage_rows",
    "diff_bundled_skill",
    "diff_skill",
    "export_snapshot",
    "find_duplicates",
    "find_project_root",
    "find_readonly_skill",
    "find_skill_source",
    "ignore_duplicate_group",
    "import_snapshot",
    "install_skill",
    "is_pristine_workspace_skill",
    "is_skill_locked",
    "iter_skills",
    "library_check",
    "library_entries",
    "library_report",
    "list_archives",
    "list_library_backups",
    "list_modified_skills",
    "list_revoked",
    "load_skill",
    "load_usage",
    "locked_skill_names",
    "manifest_path",
    "prune_library_backups",
    "read_curator_ledger",
    "read_curator_state",
    "read_disabled",
    "read_duplicate_ignores",
    "read_manifest",
    "read_revoked",
    "readonly_library_entries",
    "record_skill_manifest",
    "record_skill_use",
    "remove_pristine_bundled_skills",
    "render_skill_templates",
    "repair_official_bundled_skill",
    "reset_skill_manifest",
    "restore_bundled_skill_in_workspace",
    "restore_library_backup",
    "restore_skill",
    "revoke_skill",
    "rollback_curator_entry",
    "search_skills",
    "set_bundled_opt_out",
    "set_curator_paused",
    "set_skill_disabled",
    "set_skill_locked",
    "set_skill_pin",
    "skill_digest",
    "skill_info",
    "skill_trust_level",
    "sync_skill_overlay",
    "unignore_duplicate_group",
    "uninstall_skill",
    "unrevoke_skill",
    "update_all",
    "update_skill",
    "verify_library_backup",
    "write_curator_state",
    "write_manifest",
    "write_revoked",
]
