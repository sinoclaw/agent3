"""Import and sync external agent setups into an agent3 profile.

Equivalent to Hermes' ``import-agent`` sync manifest for Claude Code, Codex CLI
and Cursor: a per-profile ``import-sync.json`` tracks each source's canonical
digest, imported skills and last import.  ``--sync`` re-imports only sources
whose digest changed; unchanged sources are skipped.  Credential files are never
read, and secret-looking MCP env/headers are stripped and reported.

Imports land in the active profile (``-p <name>`` or ``AGENT3_PROFILE``):
instructions -> Hindsight memory (document id ``import-agent-<agent>-instructions``)
plus provenance copy ``imports/<agent>/instructions.md``; skills ->
``skills/<agent>-imports/<name>/``; MCP servers -> ``mcp.json`` (agent3
``servers`` shape).
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import sys
import time
import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .. import BRAND, SLUG
from ..infra import config

MANIFEST_FILENAME = "import-sync.json"
SUPPORTED = ("claude-code", "codex", "cursor")
CREDENTIAL_NAMES = frozenset(
    {".credentials.json", "auth.json", "cli-config.json", "credentials.json", ".env"}
)
_SKILL_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")
_SECRET_KEY_RE = re.compile(
    r"(?:^|[_-])(?:api[_-]?key|token|secret|password|passwd|credential|authorization)(?:$|[_-])",
    re.IGNORECASE,
)
_SECRET_KEY_SUBSTR = (
    "api_key",
    "apikey",
    "token",
    "secret",
    "password",
    "passwd",
    "credential",
    "authorization",
)


@dataclass
class SkillPlan:
    name: str
    files: dict[str, bytes] = field(default_factory=dict)

    @property
    def digest(self) -> str:
        h = hashlib.sha256()
        for rel in sorted(self.files):
            h.update(rel.encode("utf-8"))
            h.update(b"\0")
            h.update(self.files[rel])
            h.update(b"\0")
        return h.hexdigest()


@dataclass
class ImportPlan:
    agent: str
    source: Path
    instructions: str = ""
    skills: dict[str, SkillPlan] = field(default_factory=dict)
    mcp_servers: dict[str, dict[str, Any]] = field(default_factory=dict)
    stripped_secrets: list[str] = field(default_factory=list)
    skipped: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)

    @property
    def instructions_digest(self) -> str:
        return hashlib.sha256(self.instructions.encode("utf-8")).hexdigest()

    @property
    def digest(self) -> str:
        h = hashlib.sha256()
        h.update(self.agent.encode("utf-8"))
        h.update(b"\0")
        h.update(self.instructions.encode("utf-8"))
        h.update(b"\0")
        for name in sorted(self.skills):
            h.update(name.encode("utf-8"))
            h.update(b"\0")
            h.update(self.skills[name].digest.encode("ascii"))
            h.update(b"\0")
        h.update(json.dumps(self.mcp_servers, sort_keys=True, ensure_ascii=False).encode("utf-8"))
        return h.hexdigest()


class ImportError_(ValueError):
    """Import/sync failure (bad manifest/source/config)."""


def _is_secret_name(name: str) -> bool:
    lowered = name.lower()
    if lowered in {"env", "headers"}:
        return False
    if _SECRET_KEY_RE.search(name):
        return True
    return any(hint in lowered for hint in _SECRET_KEY_SUBSTR)


def _strip_secret_pairs(pairs: Any, prefix: str, stripped: list[str]) -> dict[str, str]:
    out: dict[str, str] = {}
    if not isinstance(pairs, dict):
        return out
    for key, value in pairs.items():
        name = str(key)
        if _is_secret_name(name):
            stripped.append(f"{prefix}.{name}")
            continue
        out[name] = str(value)
    return out


def _read_text(path: Path) -> str | None:
    try:
        if path.is_symlink() or not path.is_file():
            return None
        if path.stat().st_size > 2_000_000:
            return None
        return path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None


def _find_skill_dirs(root: Path) -> tuple[list[Path], list[str]]:
    found: list[Path] = []
    skipped: list[str] = []
    if not root.is_dir() or root.is_symlink():
        return found, skipped
    stack = [root]
    while stack:
        current = stack.pop()
        if current.name != root.name and (current / "SKILL.md").is_file():
            found.append(current)
            continue
        try:
            children = sorted(current.iterdir())
        except OSError:
            continue
        for child in children:
            if child.is_dir() and not child.is_symlink():
                if child.name.startswith(".") or child.name in {"node_modules", "__pycache__"}:
                    continue
                stack.append(child)
    # stable order: shallow paths first, then name
    found.sort(key=lambda p: (len(p.relative_to(root).parts), p.name))
    return found, skipped


def _collect_skill_dirs(root: Path, plan: ImportPlan) -> None:
    dirs, skipped = _find_skill_dirs(root)
    plan.skipped.extend(skipped)
    for skill_dir in dirs:
        name = skill_dir.name
        if not _SKILL_NAME_RE.match(name):
            plan.skipped.append(f"skill {name!r} (invalid name)")
            continue
        if name in plan.skills:
            plan.skipped.append(f"skill {name!r} (duplicate name)")
            continue
        files: dict[str, bytes] = {}
        for path in sorted(skill_dir.rglob("*")):
            if path.is_symlink() or not path.is_file():
                continue
            rel = path.relative_to(skill_dir).as_posix()
            if any(
                part.startswith(".") and part != "." for part in path.relative_to(skill_dir).parts
            ):
                # allow files under normal folders; skip dot dirs/files such as .git/.env
                continue
            if path.name in CREDENTIAL_NAMES:
                continue
            if path.stat().st_size > 2_000_000:
                plan.skipped.append(f"skill {name}/{rel} (too large)")
                continue
            try:
                files[rel] = path.read_bytes()
            except OSError:
                continue
        if "SKILL.md" not in files:
            plan.skipped.append(f"skill {name!r} (missing SKILL.md)")
            continue
        plan.skills[name] = SkillPlan(name=name, files=files)


def _normalize_mcp_server(name: str, spec: Any, plan: ImportPlan) -> dict[str, Any] | None:
    if not isinstance(spec, dict):
        return None
    prefix = f"mcp.{name}"
    command = str(spec.get("command") or "").strip()
    url = str(spec.get("url") or spec.get("serverUrl") or "").strip()
    if not command and not url:
        plan.skipped.append(f"mcp server {name!r} (no command/url)")
        return None
    out: dict[str, Any] = {}
    if command:
        out["command"] = command
    raw_args = spec.get("args")
    if isinstance(raw_args, list):
        out["args"] = [str(a) for a in raw_args]
    if url:
        out["url"] = url
    raw_env = spec.get("env")
    env = _strip_secret_pairs(raw_env, f"{prefix}.env", plan.stripped_secrets)
    if env:
        out["env"] = env
    raw_headers = spec.get("headers") or spec.get("http_headers")
    headers = _strip_secret_pairs(raw_headers, f"{prefix}.headers", plan.stripped_secrets)
    if headers:
        out["headers"] = headers
    timeout = spec.get("timeout")
    if isinstance(timeout, (int, float)) and timeout > 0:
        out["timeout"] = float(timeout)
    return out


def _merge_mcp_servers(raw: Any, plan: ImportPlan, source_label: str) -> None:
    if isinstance(raw, dict):
        for name, spec in raw.items():
            normalized = _normalize_mcp_server(str(name), spec, plan)
            if normalized is not None:
                if str(name) in plan.mcp_servers:
                    plan.skipped.append(f"mcp server {name!r} (duplicate)")
                    continue
                plan.mcp_servers[str(name)] = normalized
    elif raw is not None:
        plan.skipped.append(f"{source_label}: expected a mapping")


def _load_json(path: Path, plan: ImportPlan) -> Any:
    text = _read_text(path)
    if text is None:
        return None
    try:
        return json.loads(text)
    except Exception as exc:
        plan.skipped.append(f"{path.name} (malformed JSON: {exc})")
        return None


def _strip_frontmatter(text: str) -> str:
    if not text.startswith("---"):
        return text
    lines = text.splitlines()
    for idx in range(1, min(len(lines), 120)):
        if lines[idx].strip() == "---":
            return "\n".join(lines[idx + 1 :]).strip() + "\n"
    return text


def _collect_claude(source: Path, plan: ImportPlan) -> None:
    claude_md = source / "CLAUDE.md"
    text = _read_text(claude_md)
    if text and text.strip():
        plan.instructions += f"# CLAUDE.md\n\n{text.strip()}\n"
    _collect_skill_dirs(source / "skills", plan)
    settings = _load_json(source / "settings.json", plan)
    if isinstance(settings, dict):
        _merge_mcp_servers(settings.get("mcpServers"), plan, "settings.json mcpServers")
        perms = settings.get("permissions")
        if isinstance(perms, dict) and (perms.get("allow") or perms.get("deny")):
            plan.notes.append(
                "permissions.allow/deny rules are not imported (agent3 policy differs)"
            )
    extra = source.parent / ".claude.json"
    if extra.is_file():
        doc = _load_json(extra, plan)
        if isinstance(doc, dict):
            _merge_mcp_servers(doc.get("mcpServers"), plan, ".claude.json mcpServers")


def _collect_codex(source: Path, plan: ImportPlan) -> None:
    agents = _read_text(source / "AGENTS.md")
    if agents and agents.strip():
        plan.instructions += f"# AGENTS.md\n\n{agents.strip()}\n"
    memories = source / "memories"
    if memories.is_dir():
        for path in sorted(memories.glob("*.md")):
            text = _read_text(path)
            if text and text.strip():
                plan.instructions += f"# memories/{path.name}\n\n{text.strip()}\n"
    _collect_skill_dirs(source / "skills", plan)
    cfg = source / "config.toml"
    text = _read_text(cfg)
    if text is not None:
        try:
            doc = tomllib.loads(text)
        except Exception as exc:
            plan.skipped.append(f"config.toml (malformed TOML: {exc})")
            doc = {}
        _merge_mcp_servers(doc.get("mcp_servers"), plan, "config.toml mcp_servers")


def _collect_cursor(source: Path, plan: ImportPlan) -> None:
    agents = _read_text(source / "AGENTS.md")
    if agents and agents.strip():
        plan.instructions += f"# AGENTS.md\n\n{agents.strip()}\n"
    rules = source / "rules"
    if rules.is_dir():
        for pattern in ("*.md", "*.mdc"):
            for path in sorted(rules.glob(pattern)):
                text = _read_text(path)
                if text and text.strip():
                    body = _strip_frontmatter(text).strip()
                    if body:
                        plan.instructions += f"# rules/{path.name}\n\n{body}\n"
    _collect_skill_dirs(source / "skills", plan)
    doc = _load_json(source / "mcp.json", plan)
    if isinstance(doc, dict):
        _merge_mcp_servers(doc.get("mcpServers"), plan, "mcp.json mcpServers")


def build_plan(agent: str, source: Path) -> ImportPlan:
    source = Path(source).expanduser()
    if agent not in SUPPORTED:
        raise ImportError_(f"unsupported agent {agent!r} (supported: {', '.join(SUPPORTED)})")
    if not source.is_dir():
        raise ImportError_(f"source directory not found: {source}")
    plan = ImportPlan(agent=agent, source=source.resolve())
    if agent == "claude-code":
        _collect_claude(source, plan)
    elif agent == "codex":
        _collect_codex(source, plan)
    else:
        _collect_cursor(source, plan)
    return plan


def default_source(agent: str) -> Path:
    return Path.home() / {"claude-code": ".claude", "codex": ".codex", "cursor": ".cursor"}[agent]


def read_manifest(home: Path) -> dict[str, Any]:
    path = home / MANIFEST_FILENAME
    if not path.is_file():
        return {"version": 1, "agents": {}}
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
    except Exception as exc:
        raise ImportError_(f"invalid {MANIFEST_FILENAME}: {exc}") from exc
    if not isinstance(doc, dict) or not isinstance(doc.get("agents", {}), dict):
        raise ImportError_(f"invalid {MANIFEST_FILENAME}: expected object with agents map")
    doc.setdefault("version", 1)
    doc.setdefault("agents", {})
    return doc


def _write_manifest(home: Path, doc: dict[str, Any]) -> None:
    path = home / MANIFEST_FILENAME
    tmp = path.with_name(f".{path.name}.tmp-{os.getpid()}")
    tmp.write_text(json.dumps(doc, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    os.chmod(tmp, 0o600)
    os.replace(tmp, path)


def _tree_digest(root: Path) -> str | None:
    if not root.is_dir() or root.is_symlink():
        return None
    h = hashlib.sha256()
    any_file = False
    for path in sorted(root.rglob("*")):
        if path.is_symlink() or not path.is_file():
            continue
        any_file = True
        rel = path.relative_to(root).as_posix()
        h.update(rel.encode("utf-8"))
        h.update(b"\0")
        try:
            h.update(path.read_bytes())
        except OSError:
            return None
        h.update(b"\0")
    return h.hexdigest() if any_file else None


def _materialize_skill(root: Path, plan: SkillPlan) -> None:
    if root.exists():
        shutil.rmtree(root)
    root.mkdir(parents=True, exist_ok=True)
    for rel, data in plan.files.items():
        dest = root / rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(data)
        try:
            os.chmod(dest, 0o600)
        except OSError:
            pass


def _apply_skills(
    home: Path,
    plan: ImportPlan,
    prev_entry: dict[str, Any],
    *,
    overwrite: bool,
    dry_run: bool,
) -> tuple[list[str], list[str], dict[str, str], list[str]]:
    imported: list[str] = []
    conflicts: list[str] = []
    digests: dict[str, str] = {}
    details: list[str] = []
    prev_digests = prev_entry.get("skill_digests")
    if not isinstance(prev_digests, dict):
        prev_digests = {}
    base = home / "skills" / f"{plan.agent}-imports"
    for name in sorted(plan.skills):
        skill = plan.skills[name]
        target = base / name
        source_digest = skill.digest
        target_digest = _tree_digest(target)
        prev_source = str(prev_digests.get(name) or "")
        if target_digest is None:
            action = "add"
        elif target_digest == prev_source or overwrite:
            action = "update" if target_digest != source_digest else "unchanged"
        else:
            conflicts.append(f"skill {name} (modified locally; use --overwrite to replace)")
            digests[name] = prev_source
            continue
        if action == "unchanged":
            details.append(f"skill {name}: unchanged")
            digests[name] = source_digest
            imported.append(name)
            continue
        if not dry_run:
            _materialize_skill(target, skill)
        details.append(f"skill {name}: {action}")
        digests[name] = source_digest
        imported.append(name)
    return imported, conflicts, digests, details


def _merge_mcp_file(
    home: Path,
    plan: ImportPlan,
    prev_entry: dict[str, Any],
    *,
    overwrite: bool,
    dry_run: bool,
) -> tuple[list[str], list[str], list[str]]:
    if not plan.mcp_servers:
        return [], [], []
    path = home / "mcp.json"
    existing: dict[str, Any] = {}
    if path.is_file():
        try:
            existing = json.loads(path.read_text(encoding="utf-8"))
        except Exception as exc:
            raise ImportError_(f"invalid {path}: {exc}") from exc
        if not isinstance(existing, dict):
            raise ImportError_(f"invalid {path}: expected a JSON object")
    servers = existing.get("servers")
    if not isinstance(servers, dict):
        servers = {}
        existing["servers"] = servers
    imported: list[str] = []
    conflicts: list[str] = []
    details: list[str] = []
    for name in sorted(plan.mcp_servers):
        spec = plan.mcp_servers[name]
        if name in servers and not overwrite:
            # Re-importing the identical server is a no-op; changed spec counts as a conflict.
            if servers[name] == spec:
                details.append(f"mcp {name}: unchanged")
                imported.append(name)
            else:
                conflicts.append(f"mcp server {name} already exists (use --overwrite to replace)")
            continue
        servers[name] = spec
        imported.append(name)
        details.append(f"mcp {name}: {'replace' if overwrite else 'add'}")
    if imported and not dry_run:
        existing["servers"] = servers
        tmp = path.with_name(f".{path.name}.tmp-{os.getpid()}")
        tmp.write_text(json.dumps(existing, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        os.chmod(tmp, 0o600)
        os.replace(tmp, path)
    return imported, conflicts, details


def _sync_instructions(
    home: Path,
    plan: ImportPlan,
    prev_entry: dict[str, Any],
    *,
    bank: str,
    dry_run: bool,
) -> str:
    if not plan.instructions.strip():
        return "none"
    prev_digest = str(prev_entry.get("instructions_digest") or "")
    local_path = home / "imports" / plan.agent / "instructions.md"
    if prev_digest == plan.instructions_digest and local_path.is_file():
        return "unchanged"
    if dry_run:
        return "would-update"
    local_path.parent.mkdir(parents=True, exist_ok=True)
    tmp = local_path.with_name(f".{local_path.name}.tmp-{os.getpid()}")
    tmp.write_text(plan.instructions, encoding="utf-8")
    os.chmod(tmp, 0o600)
    os.replace(tmp, local_path)
    from ..tools import memory

    try:
        memory.retain_text(
            plan.instructions,
            bank_id=bank,
            context=f"External instructions imported from {plan.agent}",
            tags=["import-agent", plan.agent],
            document_id=f"import-agent-{plan.agent}-instructions",
            update_mode="replace",
        )
    except Exception as exc:
        raise ImportError_(
            f"instructions saved to {local_path} but Hindsight retain failed: {exc}"
        ) from exc
    return "updated"


def _preview(plan: ImportPlan) -> None:
    print(f"Agent:  {plan.agent}")
    print(f"Source: {plan.source}")
    print(
        f"Instructions: {len(plan.instructions)} chars; skills: {len(plan.skills)}; "
        f"mcp servers: {len(plan.mcp_servers)}"
    )
    if plan.skills:
        print("  skills: " + ", ".join(sorted(plan.skills)))
    if plan.mcp_servers:
        print("  mcp: " + ", ".join(sorted(plan.mcp_servers)))
    if plan.stripped_secrets:
        print("  stripped secret env/headers: " + ", ".join(sorted(set(plan.stripped_secrets))))
    for note in plan.notes:
        print(f"  note: {note}")
    for skipped in plan.skipped:
        print(f"  skipped: {skipped}")


def _confirm_apply(yes: bool, dry_run: bool, sync: bool) -> bool:
    if dry_run or sync or yes:
        return True
    if not sys.stdin.isatty():
        print("preview only (non-interactive): re-run with --yes to apply")
        return False
    answer = input("Apply this import? [y/N] ").strip().lower()
    return answer in {"y", "yes"}


def _apply_plan(
    home: Path,
    doc: dict[str, Any],
    plan: ImportPlan,
    *,
    bank: str,
    overwrite: bool,
    dry_run: bool,
) -> tuple[bool, list[str]]:
    prev = doc["agents"].get(plan.agent)
    if not isinstance(prev, dict):
        prev = {}
    if not dry_run:
        home.mkdir(parents=True, exist_ok=True)
    details: list[str] = []
    imported_skills, skill_conflicts, skill_digests, skill_details = _apply_skills(
        home, plan, prev, overwrite=overwrite, dry_run=dry_run
    )
    details.extend(skill_details)
    details.extend(f"conflict: {c}" for c in skill_conflicts)
    imported_mcp, mcp_conflicts, mcp_details = _merge_mcp_file(
        home, plan, prev, overwrite=overwrite, dry_run=dry_run
    )
    details.extend(mcp_details)
    details.extend(f"conflict: {c}" for c in mcp_conflicts)
    instruction_status = _sync_instructions(home, plan, prev, bank=bank, dry_run=dry_run)
    details.append(f"instructions: {instruction_status}")
    for d in details:
        print(f"  {d}")
    if dry_run:
        return False, details
    merged_skills = sorted(set(prev.get("imported_skills") or []) | set(imported_skills))
    merged_mcp = sorted(set(prev.get("imported_mcp") or []) | set(imported_mcp))
    entry = {
        "source": str(plan.source),
        "digest": plan.digest,
        "overwrite": bool(overwrite),
        "last_import": int(time.time()),
        "imported_skills": merged_skills,
        "imported_mcp": merged_mcp,
        "skill_digests": skill_digests,
        "instructions_digest": plan.instructions_digest if plan.instructions.strip() else "",
        "pending_conflicts": skill_conflicts + mcp_conflicts,
    }
    doc["agents"][plan.agent] = entry
    _write_manifest(home, doc)
    return True, details


def _needs_import(plan: ImportPlan, entry: dict[str, Any]) -> bool:
    if entry.get("pending_conflicts"):
        return True
    if str(entry.get("digest") or "") != plan.digest:
        return True
    if plan.instructions.strip():
        return str(entry.get("instructions_digest") or "") != plan.instructions_digest
    return False


def _cmd_import_agent(argv: list[str] | None = None) -> int:  # noqa: PLR0912
    parser = argparse.ArgumentParser(
        prog=f"{SLUG} import-agent",
        description=f"{BRAND}: import external agent instructions/skills/MCP and keep them in sync.",
    )
    parser.add_argument("agent", nargs="?", default=None, help="claude-code | codex | cursor")
    parser.add_argument("--source", type=Path, default=None, help="override source directory")
    parser.add_argument("--dry-run", action="store_true", help="preview only; never write")
    parser.add_argument("--overwrite", action="store_true", help="replace conflicting skills/MCP")
    parser.add_argument("--yes", "-y", action="store_true", help="apply without confirmation")
    parser.add_argument(
        "--sync",
        action="store_true",
        help="re-import registered sources whose digest changed (prompt-free)",
    )
    parser.add_argument("--status", action="store_true", help="show import-sync.json entries")
    args = parser.parse_args(argv)
    home = config.agent3_home()
    if not home.is_dir():
        print(f"import-agent: profile home not found: {home}")
        return 1
    try:
        doc = read_manifest(home)
    except ImportError_ as exc:
        print(f"import-agent: {exc}")
        return 1
    if args.status:
        agents = doc.get("agents") or {}
        if not agents:
            print("(no import-sync.json sources)")
            return 0
        for name, entry in sorted(agents.items()):
            if not isinstance(entry, dict):
                continue
            print(
                f"{name}: source={entry.get('source')} last_import={entry.get('last_import')} "
                f"skills={len(entry.get('imported_skills') or [])} "
                f"mcp={len(entry.get('imported_mcp') or [])}"
            )
        return 0
    from ..tools import memory as memory_mod

    bank = config.resolve_memory_bank(None) or memory_mod.DEFAULT_BANK
    if args.sync:
        entries = doc.get("agents") or {}
        targets: list[tuple[str, str, dict[str, Any]]] = []
        if args.agent:
            if args.agent not in SUPPORTED:
                print(f"import-agent: unsupported agent {args.agent!r}")
                return 2
            if args.agent not in entries:
                print(f"import-agent: no registered sync source for {args.agent}")
                return 1
            targets.append(
                (args.agent, str(entries[args.agent].get("source") or ""), entries[args.agent])
            )
        else:
            for name in SUPPORTED:
                if name in entries and isinstance(entries[name], dict):
                    recorded = str(entries[name].get("source") or "")
                    targets.append((name, recorded, entries[name]))
        if not targets:
            print("import-agent: no registered sync sources (run without --sync first)")
            return 1
        changed = 0
        failed = 0
        for agent, recorded_source, entry in targets:
            source = args.source if (args.source and len(targets) == 1) else Path(recorded_source)
            if not str(source):
                print(f"import-agent: {agent}: missing recorded source")
                failed += 1
                continue
            try:
                plan = build_plan(agent, source)
            except ImportError_ as exc:
                print(f"import-agent: {agent}: {exc}")
                failed += 1
                continue
            if not _needs_import(plan, entry):
                print(f"{agent}: unchanged (digest match)")
                continue
            print(f"{agent}: changed -> syncing from {plan.source}")
            _preview(plan)
            overwrite = bool(args.overwrite or entry.get("overwrite"))
            try:
                applied, _ = _apply_plan(
                    home, doc, plan, bank=bank, overwrite=overwrite, dry_run=args.dry_run
                )
            except ImportError_ as exc:
                print(f"import-agent: {agent}: {exc}")
                failed += 1
                continue
            if applied:
                changed += 1
        if args.dry_run:
            print("dry-run: no files changed")
        else:
            print(f"sync done: {changed} updated, {failed} failed")
        return 1 if failed else 0
    if args.agent:
        agents = [args.agent]
        source = args.source or default_source(args.agent)
    else:
        detected = [(name, default_source(name)) for name in SUPPORTED]
        present = [(name, src) for name, src in detected if src.is_dir()]
        if not present:
            print("import-agent: no external agent source found (pass an agent name and --source)")
            return 1
        if len(present) > 1 and args.source is None:
            names = ", ".join(name for name, _ in present)
            print(f"import-agent: multiple sources detected ({names}); pass an agent name")
            return 2
        agents = [present[0][0]]
        source = args.source or present[0][1]
    if args.agent and args.agent not in SUPPORTED:
        print(f"import-agent: unsupported agent {args.agent!r} (supported: {', '.join(SUPPORTED)})")
        return 2
    plan = build_plan(agents[0], source)
    _preview(plan)
    if not _confirm_apply(args.yes, args.dry_run, False):
        return 0
    try:
        applied, _ = _apply_plan(
            home, doc, plan, bank=bank, overwrite=bool(args.overwrite), dry_run=args.dry_run
        )
    except ImportError_ as exc:
        print(f"import-agent: {exc}")
        return 1
    if args.dry_run:
        print("dry-run: no files changed")
    elif applied:
        print(f"imported {plan.agent} into {home} (manifest: {home / MANIFEST_FILENAME})")
    return 0


def cmd_import_agent(argv: list[str] | None = None) -> int:
    try:
        return _cmd_import_agent(argv)
    except ImportError_ as exc:
        print(f"import-agent: {exc}")
        return 1
