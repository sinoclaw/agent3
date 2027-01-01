"""``agent3 profile`` — isolated agent³ homes (skills / cron / tokens / sessions)."""

from __future__ import annotations

import argparse
import json
import os
import re
import shlex
import shutil
import sys
import tarfile
import tempfile
import time
from pathlib import Path, PurePosixPath

from ..infra import config

DEFAULT_HOME_NAME = "default"


def _validate(name: str) -> str:
    return config.validate_profile_name(name)


def _validate_new(name: str) -> str:
    value = _validate(name)
    if value == DEFAULT_HOME_NAME:
        raise ValueError("profile name 'default' is reserved for the default home")
    return value


def _write_profile_yaml(home: Path, name: str, *, memory_bank: str | None = None) -> None:
    path = home / "profile.yaml"
    path.write_text(
        f"name: {name}\nmemory_bank: {memory_bank or f'agent3-{name}'}\n",
        encoding="utf-8",
    )
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass


_BANK_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$")


def _validate_bank_name(bank: str) -> str:
    value = str(bank or "").strip()
    if not _BANK_NAME_RE.match(value):
        raise ValueError("memory bank name must match [A-Za-z0-9][A-Za-z0-9_-]{0,63}")
    return value


def _retired_banks_path() -> Path:
    return config.base_agent3_home() / "retired_banks.json"


def _load_retired_banks() -> dict[str, dict]:
    path = _retired_banks_path()
    if not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _save_retired_banks(data: dict[str, dict]) -> None:
    path = _retired_banks_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(data, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass


def _bank_owners() -> dict[str, str]:
    """Map memory bank -> profile name for all existing named profiles."""
    owners: dict[str, str] = {}
    root = config.profiles_root()
    if not root.is_dir():
        return owners
    for home in sorted(root.iterdir()):
        if not home.is_dir() or home.name.startswith("."):
            continue
        try:
            name = _validate_new(home.name)
        except ValueError:
            continue
        doc = config.load_yaml(home / "profile.yaml")
        meta = dict(doc) if isinstance(doc, dict) else {}
        bank = str(meta.get("memory_bank") or f"agent3-{name}").strip()
        if bank:
            owners[bank] = name
    return owners


def _delete_hindsight_bank(bank_id: str) -> tuple[bool, str]:
    from ..infra.hindsight_banks import delete_bank

    return delete_bank(bank_id)


def _migrate_hindsight_bank(old_bank: str, new_bank: str) -> tuple[bool, str]:
    from ..infra.hindsight_banks import migrate_bank

    return migrate_bank(old_bank, new_bank)


def migrate_profile_identity(old_name: str, new_name: str) -> int:
    """Retry legacy identity migration for a rename whose bank id changed.

    Current `rename` keeps the memory bank id unchanged.  Older versions changed
    `agent3-<old>` -> `agent3-<new>` and left the data behind; this command
    clones that old bank (memories + sessions) into the profile's new bank and
    deletes the old one. Idempotent when the old bank is already gone.
    """
    old_name = _validate_new(old_name)
    new_name = _validate_new(new_name)
    new_home = config.profiles_root() / new_name
    old_home = config.profiles_root() / old_name
    if not new_home.is_dir():
        print(f"unknown profile '{new_name}'")
        return 1
    if old_home.exists():
        print(f"profile '{old_name}' still exists; delete/rename it first")
        return 1
    old_bank = f"agent3-{old_name}"
    new_bank = f"agent3-{new_name}"
    meta = config.profile_metadata(new_name)
    current_bank = str(meta.get("memory_bank") or new_bank).strip() or new_bank
    if current_bank == old_bank:
        print(f"identity already preserved: profile '{new_name}' uses bank '{old_bank}'")
        return 0
    if current_bank != new_bank:
        print(
            f"profile '{new_name}' uses custom bank '{current_bank}'; "
            f"nothing to migrate from '{old_bank}'"
        )
        return 0
    ok, detail = _migrate_hindsight_bank(old_bank, new_bank)
    if not ok:
        print(f"identity migration failed: {detail}")
        print(
            f"retry after fixing Hindsight: agent3 profile migrate-identity {old_name} {new_name}"
        )
        return 1
    print(f"identity migrated: {detail}")
    return 0


def purge_profile_identity(name: str) -> int:
    """Delete the retired Hindsight bank of a deleted profile (identity settlement)."""
    name = _validate_new(name)
    retired = _load_retired_banks()
    entries = [(bank, info) for bank, info in retired.items() if (info or {}).get("name") == name]
    if not entries:
        print(f"no retired memory bank recorded for profile '{name}'")
        return 0
    owners = _bank_owners()
    if any(bank in owners for bank, _info in entries):
        print(f"profile '{name}' exists and still owns a retired memory bank; delete it first")
        return 1
    remaining = dict(retired)
    failed = 0
    for bank, _info in entries:
        ok, detail = _delete_hindsight_bank(bank)
        if ok:
            remaining.pop(bank, None)
            print(f"purged memory bank '{bank}' (Hindsight: {detail or 'deleted'})")
        else:
            failed += 1
            print(
                f"failed to purge memory bank '{bank}': {detail or 'unknown error'}; "
                f"retry: agent3 profile purge-identity {name}"
            )
    if remaining != retired:
        _save_retired_banks(remaining)
    return 1 if failed else 0


def _save_profile_meta(home: Path, doc: dict) -> None:
    import yaml

    path = home / "profile.yaml"
    path.write_text(
        yaml.safe_dump(doc, sort_keys=False, allow_unicode=True),
        encoding="utf-8",
    )
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass


def describe_profile(name: str, text: str | None = None) -> int:
    name = _validate_new(name)
    home = config.profiles_root() / name
    if not home.is_dir():
        print(f"unknown profile '{name}'")
        return 1
    doc = config.load_yaml(home / "profile.yaml")
    meta = dict(doc) if isinstance(doc, dict) else {}
    meta.setdefault("name", name)
    meta.setdefault("memory_bank", f"agent3-{name}")
    if text is None:
        desc = str(meta.get("description") or "").strip()
        print(f"profile: {name}")
        print(f"description: {desc or '(none)'}")
        print(f"memory_bank: {meta.get('memory_bank')}")
        return 0
    desc = " ".join(str(text).split()).strip()
    if len(desc) > 500:
        print("description: must be at most 500 characters")
        return 2
    if desc:
        meta["description"] = desc
    else:
        meta.pop("description", None)
    _save_profile_meta(home, meta)
    print(f"description for '{name}' -> {desc or '(cleared)'}")
    return 0


def _alias_marker(name: str) -> str:
    return f"# agent3-profile-alias: {name}"


def _alias_bin_dir() -> Path:
    path = config.base_agent3_home() / "bin"
    path.mkdir(parents=True, exist_ok=True)
    return path


def _remove_aliases_for_profile(name: str) -> list[Path]:
    bin_dir = config.base_agent3_home() / "bin"
    if not bin_dir.is_dir():
        return []
    removed: list[Path] = []
    marker = _alias_marker(name)
    for path in sorted(bin_dir.iterdir()):
        if not path.is_file() or path.is_symlink():
            continue
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        if marker in text.splitlines()[:3]:
            try:
                path.unlink()
                removed.append(path)
            except OSError:
                pass
    return removed


def alias_profile(name: str, *, alias_name: str | None = None, remove: bool = False) -> int:
    name = _validate_new(name)
    home = config.profiles_root() / name
    if not home.is_dir():
        print(f"unknown profile '{name}'")
        return 1
    alias = _validate(alias_name or name)
    path = _alias_bin_dir() / alias
    marker = _alias_marker(name)
    if remove:
        if not path.is_file():
            print(f"alias not found: {path}")
            return 1
        try:
            lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError as exc:
            print(f"cannot read alias {path}: {exc}")
            return 1
        if marker not in lines[:3]:
            print(f"refusing to remove {path}: not an agent3 profile alias")
            return 1
        path.unlink()
        print(f"removed alias '{alias}': {path}")
        return 0
    if path.exists():
        try:
            lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError:
            lines = []
        if marker not in lines[:3]:
            print(f"refusing to overwrite {path}: not an agent3 profile alias")
            return 1
    exe = shutil.which("agent3")
    if not exe:
        sibling = Path(sys.executable).with_name("agent3")
        exe = str(sibling) if sibling.is_file() else "agent3"
    script = f'#!/bin/sh\n{marker}\nexec {shlex.quote(exe)} -p {shlex.quote(name)} "$@"\n'
    path.write_text(script, encoding="utf-8")
    os.chmod(path, 0o755)  # noqa: S103  (shell wrapper must be executable)
    print(f"alias '{alias}' -> profile '{name}': {path}")
    print(f'add to PATH if needed: export PATH="{path.parent}:$PATH"')
    return 0


def _copy_file(src: Path, dst: Path) -> None:
    if not src.is_file() or src.is_symlink():
        return
    dst.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(src, dst)
    try:
        os.chmod(dst, 0o600)
    except OSError:
        pass


def _rewrite_memory_bank_env(path: Path, bank: str) -> None:
    if not path.is_file():
        return
    try:
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return
    found = False
    out: list[str] = []
    for line in lines:
        raw = line.strip()
        candidate = raw[7:].strip() if raw.startswith("export ") else raw
        key, sep, _value = candidate.partition("=")
        if sep and key.strip() == "AGENT3_MEMORY_BANK":
            out.append(f"AGENT3_MEMORY_BANK={bank}")
            found = True
        else:
            out.append(line)
    if not found:
        out.append(f"AGENT3_MEMORY_BANK={bank}")
    path.write_text("\n".join(out) + "\n", encoding="utf-8")
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass


def _clone_standard(source: Path, target: Path, bank: str, *, sync_imports: bool = False) -> bool:
    """Clone config / credentials config / skills; leave messaging + state behind."""
    for name in (
        "config.yaml",
        "providers.yaml",
        "gateway.env",
        "SOUL.md",
        "USER.md",
        "MEMORY.md",
    ):
        _copy_file(source / name, target / name)
    _rewrite_memory_bank_env(target / "gateway.env", bank)
    src_skills = source / "skills"
    if src_skills.is_dir() and not src_skills.is_symlink():
        shutil.copytree(src_skills, target / "skills", symlinks=False)
    if sync_imports:
        _copy_file(source / "import-sync.json", target / "import-sync.json")
        return (target / "import-sync.json").is_file()
    return False


_CLONE_ALL_EXCLUDE = {
    "gateway.yaml",
    "gateway.yml",
    "gateway.yaml.env",
    "gateway.env",
    "paired.json",
    "approval_whitelist.json",
    "a2a_token",
    "a2a_peers.json",
    "webhook_token",
    "browser_profile",
    "processes.json",
    "proc",
    "switch.json",
    "cron.json",
    "runs",
    "cache",
    "backups",
    "models",
    "profile.yaml",
    "profiles",
    "profile-exports",
    "active_profile",
}


def _clone_all(source: Path, target: Path, bank: str) -> None:
    """Copy all user state except messaging tokens, pairing and runtime/history dirs."""
    for entry in source.iterdir():
        if entry.name in _CLONE_ALL_EXCLUDE or entry.is_symlink():
            continue
        dst = target / entry.name
        if entry.is_dir():
            shutil.copytree(entry, dst, symlinks=False)
        elif entry.is_file():
            _copy_file(entry, dst)
    _copy_file(source / "gateway.env", target / "gateway.env")
    _rewrite_memory_bank_env(target / "gateway.env", bank)


def _source_home(clone_from: str | None) -> tuple[str, Path]:
    raw = str(clone_from or "").strip()
    source_name = raw or config.current_profile() or DEFAULT_HOME_NAME
    if source_name == DEFAULT_HOME_NAME:
        return DEFAULT_HOME_NAME, config.base_agent3_home()
    validated = _validate(source_name)
    return validated, config.profiles_root() / validated


def create_profile(
    name: str,
    *,
    clone: bool = False,
    clone_all: bool = False,
    clone_from: str | None = None,
    clone_channels: bool = False,
    sync_imports: bool = False,
    memory_bank: str | None = None,
    env_file: str | None = None,
) -> int:
    name = _validate_new(name)
    home = config.profiles_root() / name
    if home.exists():
        print(f"profile '{name}' already exists: {home}")
        return 1
    env_source: Path | None = None
    if env_file:
        env_source = Path(env_file).expanduser()
        if not env_source.is_file():
            print(f"env file not found: {env_source}")
            return 1
    source_name, source_home = _source_home(clone_from)
    wants_clone = bool(clone or clone_all or clone_from)
    if sync_imports and not wants_clone:
        raise ValueError("--sync-imports requires --clone, --clone-from or --clone-all")
    if wants_clone and (source_home == home or not source_home.is_dir()):
        print(f"unknown source profile '{source_name}': {source_home}")
        return 1
    try:
        bank = _validate_bank_name(memory_bank or f"agent3-{name}")
    except ValueError as exc:
        print(f"invalid memory bank: {exc}")
        return 2
    owner = _bank_owners().get(bank)
    if owner:
        print(
            f"memory bank '{bank}' already belongs to profile '{owner}'; "
            "choose another profile name or pass --memory-bank <bank>"
        )
        return 1
    retired = _load_retired_banks()
    if bank in retired:
        old_name = str((retired[bank] or {}).get("name") or "")
        print(
            f"memory bank '{bank}' is retired from deleted profile '{old_name}'; "
            f"purge it first: agent3 profile purge-identity {old_name} "
            "(or pass --memory-bank <bank>)"
        )
        return 1
    home.mkdir(parents=True, mode=0o700)
    try:
        os.chmod(home, 0o700)
    except OSError:
        pass
    _write_profile_yaml(home, name, memory_bank=bank)
    copied_imports = False
    if clone_all:
        _clone_all(source_home, home, bank)
        copied_imports = (home / "import-sync.json").is_file()
    elif clone or clone_from:
        copied_imports = _clone_standard(source_home, home, bank, sync_imports=sync_imports)
    if env_source is not None:
        try:
            shutil.copy2(env_source, home / "gateway.env")
            os.chmod(home / "gateway.env", 0o600)
            _rewrite_memory_bank_env(home / "gateway.env", bank)
        except OSError as exc:
            print(f"failed to copy env file {env_source}: {exc}")
            shutil.rmtree(home, ignore_errors=True)
            return 1
        print(f"gateway.env copied from {env_source} (memory bank -> {bank})")
    if clone_channels:
        for fname in ("gateway.yaml", "gateway.yml"):
            if (source_home / fname).is_file():
                _copy_file(source_home / fname, home / fname)
                break
        else:
            print(f"no gateway.yaml/gateway.yml in source profile '{source_name}'")
        print(
            "warning: cloned messaging channels reuse the source bot token — "
            "do not run both profiles against the same bot at once"
        )
    print(f"created profile '{name}': {home}")
    if wants_clone:
        print(
            "cloned from "
            f"'{source_name}' (gateway channels excluded unless --clone-channels; "
            "tokens, pairing and history excluded)"
        )
    if wants_clone and not (home / "gateway.env").is_file():
        print(
            f"warning: no gateway.env in source profile '{source_name}'; "
            f"this profile will have no credentials — place its env at {home / 'gateway.env'}"
        )
    if sync_imports:
        if copied_imports:
            print(
                "Import sources carried over — `agent3 -p "
                f"{name} import-agent --sync` keeps pulling from the same external trees"
            )
        elif source_home.is_dir():
            print(f"no import-sync.json in source profile '{source_name}'; nothing carried over")
    print(f"use it: agent3 --profile {name} <command>   (or agent3 profile use {name})")
    return 0


def use_profile(name: str) -> int:
    raw = str(name or "").strip()
    if raw == DEFAULT_HOME_NAME:
        base = config.base_agent3_home()
        active = base / "active_profile"
        try:
            active.unlink()
        except FileNotFoundError:
            pass
        print(f"active profile -> {DEFAULT_HOME_NAME} ({base})")
        return 0
    name = _validate(name)
    home = config.profiles_root() / name
    if not home.is_dir():
        print(f"unknown profile '{name}' (create it first: agent3 profile create {name})")
        return 1
    base = config.base_agent3_home()
    base.mkdir(parents=True, exist_ok=True)
    active = base / "active_profile"
    active.write_text(name + "\n", encoding="utf-8")
    try:
        os.chmod(active, 0o600)
    except OSError:
        pass
    print(f"active profile -> {name} ({home})")
    print("running processes keep their current home; restart them to switch.")
    return 0


def list_profiles() -> list[tuple[str, Path]]:
    root = config.profiles_root()
    if not root.is_dir():
        return []
    return [
        (p.name, p) for p in sorted(root.iterdir()) if p.is_dir() and p.name != DEFAULT_HOME_NAME
    ]


def _profile_paths(name: str | None) -> tuple[str, Path]:
    display = str(name or "").strip()
    if not display:
        display = config.current_profile() or DEFAULT_HOME_NAME
    if display == DEFAULT_HOME_NAME:
        return DEFAULT_HOME_NAME, config.base_agent3_home()
    name = _validate(display)
    return name, config.profiles_root() / name


def show_profile(name: str | None = None) -> int:
    display, home = _profile_paths(name)
    if display != DEFAULT_HOME_NAME and not home.is_dir():
        print(f"unknown profile '{display}'")
        return 1
    meta = config.profile_metadata("" if display == DEFAULT_HOME_NAME else display)
    bank = str(meta.get("memory_bank") or "").strip()
    if not bank:
        bank = f"agent3-{display}" if display != DEFAULT_HOME_NAME else ""
    print(f"profile: {display}")
    print(f"home: {home}")
    print(f"base: {config.base_agent3_home()}")
    print(f"skills: {home / 'skills'}")
    print(f"cron: {home / 'cron.json'}")
    print(f"config: {home / 'config.yaml'}")
    print(f"gateway_config: {home / 'gateway.yaml'}")
    print(f"gateway_env: {home / 'gateway.env'}")
    print(f"output: {home / 'runs' / 'gateway'}")
    print(f"memory_bank: {bank or config.env('AGENT3_MEMORY_BANK') or '(disabled)'}")
    return 0


def delete_profile(name: str, *, yes: bool = False, purge_memory: bool = False) -> int:
    name = _validate_new(name)
    home = config.profiles_root() / name
    if not home.is_dir():
        print(f"unknown profile '{name}'")
        return 1
    if config.current_profile() == name:
        print(f"profile '{name}' is active; switch away first: agent3 profile use default")
        return 1
    doc = config.load_yaml(home / "profile.yaml")
    meta = dict(doc) if isinstance(doc, dict) else {}
    bank = str(meta.get("memory_bank") or f"agent3-{name}").strip()
    if not yes:
        try:
            answer = input(f"delete profile '{name}' at {home}? [y/N] ").strip().lower()
        except (EOFError, KeyboardInterrupt):
            answer = ""
        if answer not in {"y", "yes"}:
            print("cancelled")
            return 1
    shutil.rmtree(home)
    removed = _remove_aliases_for_profile(name)
    if removed:
        print(f"removed {len(removed)} alias(es)")
    if bank:
        retired = _load_retired_banks()
        retired[bank] = {"name": name, "retired_at": time.strftime("%Y-%m-%dT%H:%M:%S%z")}
        _save_retired_banks(retired)
    print(f"deleted profile '{name}': {home}")
    if bank and purge_memory:
        return purge_profile_identity(name)
    if bank:
        print(
            f"memory bank '{bank}' is retained (not visible to any profile); "
            f"purge it with: agent3 profile purge-identity {name}"
        )
    return 0


def rename_profile(old_name: str, new_name: str) -> int:
    old_name = _validate_new(old_name)
    new_name = _validate_new(new_name)
    root = config.profiles_root()
    old = root / old_name
    new = root / new_name
    if not old.is_dir():
        print(f"unknown profile '{old_name}'")
        return 1
    if new.exists():
        print(f"profile '{new_name}' already exists: {new}")
        return 1
    old.rename(new)
    active = config.base_agent3_home() / "active_profile"
    was_active = False
    try:
        if active.is_file() and active.read_text(encoding="utf-8").strip() == old_name:
            active.write_text(new_name + "\n", encoding="utf-8")
            os.chmod(active, 0o600)
            was_active = True
    except OSError:
        pass
    old_meta = config.profile_metadata(new_name)
    old_bank = str(old_meta.get("memory_bank") or "").strip() or f"agent3-{old_name}"
    meta = dict(old_meta)
    meta["name"] = new_name
    meta["memory_bank"] = old_bank
    previous = list(meta.get("previous_names") or [])
    if old_name not in previous:
        previous.append(old_name)
    meta["previous_names"] = previous
    _save_profile_meta(new, meta)
    print(f"memory bank kept: {old_bank} (identity preserved across rename)")
    bin_dir = config.base_agent3_home() / "bin"
    if bin_dir.is_dir():
        old_marker, new_marker = _alias_marker(old_name), _alias_marker(new_name)
        for path in sorted(bin_dir.iterdir()):
            if not path.is_file() or path.is_symlink():
                continue
            try:
                text = path.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            if old_marker in text.splitlines()[:3]:
                updated = text.replace(old_marker, new_marker).replace(
                    f"-p {old_name} ", f"-p {new_name} "
                )
                path.write_text(updated, encoding="utf-8")
                os.chmod(path, 0o755)  # noqa: S103  # noqa: S103
    print(f"renamed profile '{old_name}' -> '{new_name}': {new}")
    if was_active:
        print(f"active profile updated -> {new_name}")
    return 0


_EXPORT_TEXT_SUFFIXES = frozenset(
    {
        ".md",
        ".txt",
        ".yaml",
        ".yml",
        ".json",
        ".jsonl",
        ".toml",
        ".ini",
        ".cfg",
        ".conf",
        ".env",
        ".py",
        ".sh",
        ".bash",
        ".zsh",
        ".js",
        ".ts",
        ".tsx",
        ".jsx",
        ".html",
        ".xml",
        ".csv",
    }
)
_EXPORT_SECRET_KEY_RE = re.compile(
    r'(?im)^(\s*(?:[-*]\s*)?["\']?(?:[A-Za-z0-9_.-]*(?:token|secret|password|passwd|api[_-]?key)'
    r'|\.env\.[A-Za-z0-9_-]+)["\']?\s*[:=]\s*)("[^"\n]*"|\'[^\'\n]*\'|[^\s,#][^\n]*)'
)


def _should_scrub_export_file(path: Path) -> bool:
    name = path.name.lower()
    return (
        name == ".env"
        or name.startswith(".env.")
        or name.startswith("config.yaml.")
        or path.suffix.lower() in _EXPORT_TEXT_SUFFIXES
    )


def _redact_export_text(text: str) -> str:
    from ..core.guard import redact_secrets

    redacted = redact_secrets(text)
    return _EXPORT_SECRET_KEY_RE.sub(r"\1\"[REDACTED]\"", redacted)


def _scrub_export_tree(staged: Path) -> int:
    changed = 0
    for path in staged.rglob("*"):
        if path.is_symlink() or not path.is_file():
            continue
        if not _should_scrub_export_file(path):
            continue
        try:
            text = path.read_text(encoding="utf-8-sig")
        except (UnicodeDecodeError, OSError):
            continue
        redacted = _redact_export_text(text)
        if redacted != text:
            path.write_text(redacted, encoding="utf-8")
            changed += 1
    return changed


def _stage_export(source: Path, staged: Path) -> int:
    copied = 0
    for root, dirs, files in os.walk(source, followlinks=False):
        dirs[:] = [d for d in dirs if not Path(root, d).is_symlink()]
        rel_root = Path(root).relative_to(source)
        target_root = staged / rel_root
        target_root.mkdir(parents=True, exist_ok=True)
        try:
            os.chmod(target_root, 0o700)
        except OSError:
            pass
        for fname in files:
            src = Path(root) / fname
            if src.is_symlink() or not src.is_file():
                continue
            dst = target_root / fname
            shutil.copy2(src, dst)
            try:
                os.chmod(dst, 0o600)
            except OSError:
                pass
            copied += 1
    return copied


def export_profile(name: str, *, output: Path | None = None, with_secrets: bool = False) -> int:
    name = _validate_new(name)
    home = config.profiles_root() / name
    if not home.is_dir():
        print(f"unknown profile '{name}'")
        return 1
    if output is None:
        exports = config.base_agent3_home() / "profile-exports"
        exports.mkdir(parents=True, exist_ok=True)
        try:
            os.chmod(exports, 0o700)
        except OSError:
            pass
        output = exports / f"{name}-{time.strftime('%Y%m%d-%H%M%S')}.tar.gz"
    output = Path(output).expanduser()
    output.parent.mkdir(parents=True, exist_ok=True)
    staged = Path(tempfile.mkdtemp(prefix=f".export-{name}-"))
    try:
        os.chmod(staged, 0o700)
        copied = _stage_export(home, staged)
        scrubbed = 0 if with_secrets else _scrub_export_tree(staged)
        with tarfile.open(output, "w:gz") as tf:
            tf.add(staged, arcname=name)
    finally:
        shutil.rmtree(staged, ignore_errors=True)
    try:
        os.chmod(output, 0o600)
    except OSError:
        pass
    print(f"exported profile '{name}' -> {output}")
    print(f"files: {copied}; scrubbed: {scrubbed}" + (" (secrets kept)" if with_secrets else ""))
    return 0


def _archive_members(tf: tarfile.TarFile) -> tuple[list[tarfile.TarInfo], str]:
    members = tf.getmembers()
    if not members:
        raise ValueError("archive is empty")
    roots: set[str] = set()
    for member in members:
        p = PurePosixPath(member.name)
        if p.is_absolute() or ".." in p.parts:
            raise ValueError(f"unsafe archive member: {member.name}")
        if member.issym() or member.islnk():
            raise ValueError(f"symlink archive member refused: {member.name}")
        if p.parts:
            roots.add(p.parts[0])
    if len(roots) != 1:
        raise ValueError("archive must have exactly one top-level profile directory")
    return members, next(iter(roots))


def import_profile(archive: str | Path, *, name: str | None = None) -> int:
    archive = Path(archive).expanduser()
    if not archive.is_file():
        print(f"archive not found: {archive}")
        return 1
    try:
        with tarfile.open(archive, "r:*") as tf:
            members, root_name = _archive_members(tf)
            target_name = _validate_new(name or root_name)
            root = config.profiles_root()
            root.mkdir(parents=True, exist_ok=True)
            target = root / target_name
            if target.exists():
                print(f"profile '{target_name}' already exists: {target}")
                return 1
            tmp = Path(tempfile.mkdtemp(prefix=f".import-{target_name}-", dir=str(root)))
            try:
                for member in members:
                    p = PurePosixPath(member.name)
                    rel = Path(*p.parts[1:]) if len(p.parts) > 1 else Path()
                    if not rel.parts:
                        continue
                    dest = tmp / rel
                    if member.isdir():
                        dest.mkdir(parents=True, exist_ok=True)
                    elif member.isfile():
                        dest.parent.mkdir(parents=True, exist_ok=True)
                        src = tf.extractfile(member)
                        if src is not None:
                            with src, open(dest, "wb") as out:
                                shutil.copyfileobj(src, out)
                            os.chmod(dest, 0o600)
                meta_doc = config.load_yaml(tmp / "profile.yaml")
                meta = dict(meta_doc) if isinstance(meta_doc, dict) else {}
                old_bank = str(meta.get("memory_bank") or "").strip()
                default_bank = f"agent3-{target_name}"
                keep_bank = (
                    old_bank if old_bank and old_bank != f"agent3-{root_name}" else default_bank
                )
                owners = _bank_owners()
                retired = _load_retired_banks()
                if keep_bank in owners or keep_bank in retired:
                    keep_bank = default_bank
                if keep_bank in owners or keep_bank in retired:
                    raise ValueError(
                        f"memory bank '{keep_bank}' is already used or retired; "
                        "import under another profile name"
                    )
                meta["name"] = target_name
                meta["memory_bank"] = keep_bank
                _save_profile_meta(tmp, meta)
                _rewrite_memory_bank_env(tmp / "gateway.env", keep_bank)
                for d in (tmp, *[p for p in tmp.rglob("*") if p.is_dir()]):
                    try:
                        os.chmod(d, 0o700)
                    except OSError:
                        pass
                tmp.rename(target)
            except Exception:
                shutil.rmtree(tmp, ignore_errors=True)
                raise
    except (tarfile.TarError, ValueError, OSError) as exc:
        print(f"import failed: {exc}")
        return 1
    print(f"imported profile '{target_name}': {target}")
    return 0


def cmd_profile(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog=f"{config.env('AGENT3_SLUG', 'agent3')} profile",
        description="Isolated agent3 homes under ~/.agent3/profiles/<name>.",
    )
    sub = parser.add_subparsers(dest="action")
    sub.add_parser("list", help="list profiles")
    sub.add_parser("current", help="show the active profile and effective home")
    p_show = sub.add_parser("show", help="show paths for a profile (default: active)")
    p_show.add_argument("name", nargs="?", default=None)
    p_create = sub.add_parser("create", help="create a profile directory")
    p_create.add_argument("name")
    p_create.add_argument(
        "--clone",
        action="store_true",
        help="copy config.yaml, providers.yaml, gateway.env, skills and identity markdown from the source profile",
    )
    p_create.add_argument(
        "--clone-all",
        action="store_true",
        help="copy configs/skills/state except gateway channels, tokens, pairing, cron and runtime/history",
    )
    p_create.add_argument(
        "--clone-from",
        metavar="SOURCE",
        default=None,
        help="source profile for --clone/--clone-all (default: active/default home)",
    )
    p_create.add_argument(
        "--clone-channels",
        action="store_true",
        help="also copy the source gateway.yaml messaging channels (same bot token collision risk)",
    )
    p_create.add_argument(
        "--sync-imports",
        action="store_true",
        help="with --clone/--clone-from: carry over import-sync.json so `agent3 -p <name> import-agent --sync` works",
    )
    p_create.add_argument(
        "--memory-bank",
        dest="memory_bank",
        default=None,
        help="Hindsight memory bank for the profile (default: agent3-<name>)",
    )
    p_create.add_argument(
        "--env-file",
        dest="env_file",
        default=None,
        help="copy this gateway env file to <profile>/gateway.env and rewrite AGENT3_MEMORY_BANK",
    )
    p_use = sub.add_parser("use", help="set the active profile for new processes")
    p_use.add_argument("name", help="profile name (or 'default')")
    p_delete = sub.add_parser("delete", help="delete a profile")
    p_delete.add_argument("name")
    p_delete.add_argument("-y", "--yes", action="store_true", help="skip confirmation")
    p_delete.add_argument(
        "--purge-memory",
        action="store_true",
        help="after deleting the profile, also delete its Hindsight memory bank",
    )
    p_purge = sub.add_parser(
        "purge-identity",
        help="delete the retired Hindsight memory bank of an already-deleted profile",
    )
    p_purge.add_argument("name")
    p_migrate = sub.add_parser(
        "migrate-identity",
        help="retry migrating a legacy renamed profile's Hindsight bank (old -> new)",
    )
    p_migrate.add_argument("old_name")
    p_migrate.add_argument("new_name")
    p_describe = sub.add_parser("describe", help="read or set a profile description")
    p_describe.add_argument("name")
    p_describe.add_argument("--text", default=None, help="set description (empty clears)")
    p_alias = sub.add_parser("alias", help="create/remove a shell wrapper for a profile")
    p_alias.add_argument("name")
    p_alias.add_argument("--name", dest="alias_name", default=None, help="alias command name")
    p_alias.add_argument("--remove", action="store_true", help="remove the alias")
    p_rename = sub.add_parser("rename", help="rename a profile")
    p_rename.add_argument("old_name")
    p_rename.add_argument("new_name")
    p_export = sub.add_parser(
        "export",
        help="export a profile to a .tar.gz archive (secrets scrubbed by default)",
    )
    p_export.add_argument("name")
    p_export.add_argument("-o", "--output", type=Path, default=None)
    p_export.add_argument(
        "--with-secrets",
        action="store_true",
        help="keep credentials/tokens in the archive (unsafe; 0600 archive still required)",
    )
    p_import = sub.add_parser("import", help="import a profile archive")
    p_import.add_argument("archive")
    p_import.add_argument("--name", dest="import_name", default=None)
    p_install = sub.add_parser(
        "install", help="install a profile distribution from a git URL or local directory"
    )
    p_install.add_argument("source")
    p_install.add_argument("--name", dest="install_name", default=None)
    p_install.add_argument(
        "--alias", action="store_true", help="create a shell alias for the profile"
    )
    p_install.add_argument(
        "--force", action="store_true", help="overlay an existing profile (user data preserved)"
    )
    p_install.add_argument("-y", "--yes", action="store_true", help="skip confirmation")
    p_update = sub.add_parser(
        "update", help="re-pull a distribution and apply updates (user data preserved)"
    )
    p_update.add_argument("name")
    p_update.add_argument("--force-config", action="store_true", help="also overwrite config.yaml")
    p_update.add_argument("-y", "--yes", action="store_true", help="skip confirmation")
    p_info = sub.add_parser("info", help="show a profile's distribution manifest")
    p_info.add_argument("name")
    p_info.add_argument("--json", dest="as_json", action="store_true", help="output JSON")
    args = parser.parse_args(argv)
    action = args.action or "current"
    try:
        if action == "list":
            profiles = list_profiles()
            if not profiles:
                print("(no profiles yet — agent3 profile create <name>)")
                return 0
            active = config.current_profile()
            for name, path in profiles:
                print(f"{'*' if name == active else ' '} {name}\t{path}")
            return 0
        if action == "create":
            return create_profile(
                args.name,
                clone=bool(args.clone),
                clone_all=bool(args.clone_all),
                clone_from=args.clone_from,
                clone_channels=bool(args.clone_channels),
                sync_imports=bool(args.sync_imports),
                memory_bank=args.memory_bank,
                env_file=args.env_file,
            )
        if action == "use":
            return use_profile(args.name)
        if action == "delete":
            return delete_profile(
                args.name, yes=bool(args.yes), purge_memory=bool(args.purge_memory)
            )
        if action == "purge-identity":
            return purge_profile_identity(args.name)
        if action == "migrate-identity":
            return migrate_profile_identity(args.old_name, args.new_name)
        if action == "describe":
            return describe_profile(args.name, args.text)
        if action == "alias":
            return alias_profile(args.name, alias_name=args.alias_name, remove=bool(args.remove))
        if action == "rename":
            return rename_profile(args.old_name, args.new_name)
        if action == "export":
            return export_profile(
                args.name, output=args.output, with_secrets=bool(args.with_secrets)
            )
        if action == "import":
            return import_profile(args.archive, name=args.import_name)
        if action == "install":
            from .profile_distribution import install_profile

            return install_profile(
                args.source,
                name=args.install_name,
                alias=bool(args.alias),
                force=bool(args.force),
                yes=bool(args.yes),
            )
        if action == "update":
            from .profile_distribution import update_profile

            return update_profile(
                args.name,
                force_config=bool(args.force_config),
                yes=bool(args.yes),
            )
        if action == "info":
            from .profile_distribution import profile_info

            return profile_info(args.name, as_json=bool(args.as_json))
        if action == "show":
            return show_profile(args.name)
        if action == "current":
            name = config.current_profile()
            print(f"profile: {name or DEFAULT_HOME_NAME}")
            print(f"home: {config.agent3_home()}")
            print(f"base: {config.base_agent3_home()}")
            return 0
    except ValueError as exc:
        print(f"profile: {exc}")
        return 2
    return 0
