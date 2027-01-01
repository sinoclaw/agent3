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

import hashlib
import json
import os
import re
import shutil
import tempfile
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

FRONT_RE = re.compile(r"\A---\s*\n(.*?)\n---\s*\n?(.*)\Z", re.S)
NAME_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")
MAX_FILES = 200
MAX_BYTES = 5_000_000
SKIP_PARTS = frozenset({".git", "__pycache__", ".DS_Store", "node_modules", ".pytest_cache"})
MANIFEST_FILE = ".manifest.json"
_OVERLAY_EDITED = "<edited>"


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
    ws_skills: Path | str, source: Path | str, seed_path: Path | str
) -> dict[str, int]:
    """Overlay the user skill library into a session workspace, upgrade-safe per file.

    New files are copied; an existing workspace file that still matches the hash we last
    copied is refreshed when the library changes; agent-edited files are preserved; a
    pre-existing workspace file with no seed (e.g. a builtin skill seeded from ``self/``)
    is never overwritten. This mirrors Hermes' "pristine files follow upstream, user edits
    stay" rule.
    """
    ws_root = Path(ws_skills)
    src_root = Path(source).expanduser()
    seed_file = Path(seed_path)
    stats = {"copied": 0, "updated": 0, "skipped": 0, "edited": 0}
    if not src_root.is_dir():
        return stats
    seed = _load_overlay_seed(seed_file)
    for info in iter_skills(src_root):
        rel_skill = info.root.relative_to(src_root)
        for src in sorted(info.root.rglob("*")):
            rel = src.relative_to(info.root)
            if any(part in SKIP_PARTS or part.startswith(".") for part in rel.parts):
                continue
            if src.is_symlink() or not src.is_file():
                continue
            key = (rel_skill / rel).as_posix()
            dst = ws_root / key
            src_hash = _file_digest(src)
            if not dst.exists():
                dst.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(src, dst)
                seed[key] = src_hash
                stats["copied"] += 1
                continue
            dst_hash = _file_digest(dst)
            if dst_hash == src_hash:
                seed[key] = src_hash
                stats["skipped"] += 1
            elif seed.get(key) == dst_hash:
                shutil.copy2(src, dst)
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


def install_skill(
    source: Path | str,
    dest_root: Path | str,
    *,
    force: bool = False,
    manifest: bool = True,
    origin: str = "",
) -> InstallResult:
    """Copy one skill into ``dest_root/<frontmatter name>/`` (atomic staging, no symlinks)."""
    src_dir = find_skill_source(source)
    info = load_skill(src_dir)
    _check_tree(src_dir)
    dest_root = Path(dest_root).expanduser()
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
    if manifest:
        try:
            record_skill_manifest(dest_root, info.name, dest, source=str(src_dir), origin=origin)
        except OSError:
            pass
    return InstallResult(
        name=info.name,
        source=src_dir,
        destination=dest,
        files=copied,
        bytes=total,
    )


__all__ = [
    "MANIFEST_FILE",
    "MAX_BYTES",
    "MAX_FILES",
    "InstallResult",
    "SkillInfo",
    "find_skill_source",
    "install_skill",
    "iter_skills",
    "list_modified_skills",
    "load_skill",
    "manifest_path",
    "read_manifest",
    "record_skill_manifest",
    "reset_skill_manifest",
    "search_skills",
    "skill_digest",
    "sync_skill_overlay",
    "write_manifest",
]
