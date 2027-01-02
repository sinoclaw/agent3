"""Installed plugin store: manifest, install/enable/disable/uninstall.

Installed plugins live outside the workspace under ``$AGENT3_HOME/plugins/<name>/``
with a ``plugin.json`` manifest and an entry file (default ``plugin.py``).  They
are an *untrusted* layer: the loader only reads enabled manifests when
``AGENT3_INSTALLED_PLUGINS=1`` is set, and builtin/workspace layers keep
precedence.  Install copies only regular files and statically validates the
entry without executing it.
"""

from __future__ import annotations

import json
import os
import platform
import re
import shutil
import subprocess
import tarfile
import tempfile
import urllib.parse
import urllib.request
import zipfile
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from packaging.specifiers import InvalidSpecifier, SpecifierSet
from packaging.version import InvalidVersion, Version

from ..infra import store
from . import plugins as PL

MANIFEST_NAME = "plugin.json"
EVICTION_FILE = "plugins-disabled-by-update.json"
PLUGIN_NAME_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")
ALLOWED_PERMISSIONS = ("tools", "hooks", "middleware", "shell_backends", "prompt")
_IGNORE_NAMES = {".git", "__pycache__", ".pytest_cache", ".mypy_cache", ".ruff_cache", "__MACOSX"}
_IGNORE_SUFFIXES = {".pyc", ".pyo"}
MAX_ARCHIVE_BYTES = 50 * 1024 * 1024
MAX_ARCHIVE_FILES = 2000


def _is_archive(path: Path) -> bool:
    n = path.name.lower()
    return n.endswith((".zip", ".tar.gz", ".tgz"))


def _extract_archive(path: Path, dest: Path) -> Path:
    """Safely extract a local zip/tar.gz into ``dest`` (no traversal/symlinks/size bombs)."""
    dest.mkdir(parents=True, exist_ok=True)
    count = 0
    total = 0

    def _write(rel_name: str, stream) -> None:
        nonlocal count, total
        rel = Path(rel_name)
        if rel.is_absolute() or ".." in rel.parts:
            raise ValueError(f"archive member escapes plugin dir: {rel_name}")
        if rel.parts and rel.parts[0] == "__MACOSX":
            return
        if rel.suffix in _IGNORE_SUFFIXES or any(p in _IGNORE_NAMES for p in rel.parts):
            return
        count += 1
        if count > MAX_ARCHIVE_FILES:
            raise ValueError(f"archive has too many files (max {MAX_ARCHIVE_FILES})")
        target = dest / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        with target.open("wb") as out:
            while True:
                chunk = stream.read(1024 * 1024)
                if not chunk:
                    break
                total += len(chunk)
                if total > MAX_ARCHIVE_BYTES:
                    raise ValueError("archive is too large when extracted (max 50MB)")
                out.write(chunk)

    if zipfile.is_zipfile(path):
        with zipfile.ZipFile(path) as zf:
            for info in zf.infolist():
                if info.is_dir():
                    continue
                mode = (info.external_attr >> 16) & 0o170000
                if mode == 0o120000:
                    raise ValueError(f"refusing symlink in archive: {info.filename}")
                if info.file_size > MAX_ARCHIVE_BYTES:
                    raise ValueError("archive member is too large")
                with zf.open(info) as src:
                    _write(info.filename, src)
    else:
        try:
            tf = tarfile.open(path, "r:gz")  # noqa: SIM115
        except Exception as exc:
            raise ValueError(f"unsupported or corrupt archive: {path.name} ({exc})") from exc
        with tf:
            for member in tf:
                if member.isdir():
                    continue
                if not member.isfile():
                    raise ValueError(f"refusing non-regular archive member: {member.name}")
                if member.size > MAX_ARCHIVE_BYTES:
                    raise ValueError("archive member is too large")
                stream = tf.extractfile(member)
                if stream is not None:
                    _write(member.name, stream)
    return dest


def installed_root() -> Path:
    from ..infra.config import agent3_home

    return agent3_home() / "plugins"


def _split_source(source: str) -> tuple[str, str | None]:
    """Split a ``base#subdir=path`` source into ``(base, subdir)``."""
    marker = "#subdir="
    if marker not in source:
        return source, None
    base, sub = source.split(marker, 1)
    sub = sub.strip().strip("/")
    if not sub:
        raise ValueError("empty #subdir= in plugin source")
    p = Path(sub)
    if p.is_absolute() or ".." in p.parts:
        raise ValueError("source #subdir= must be a relative path inside the repo")
    return base, sub


def _resolve_subdir(work: Path, subdir: str | None) -> Path:
    if not subdir:
        return work
    target = (work / subdir).resolve()
    try:
        target.relative_to(work.resolve())
    except ValueError:
        raise ValueError("source #subdir= escapes the repository") from None
    if not target.is_dir():
        raise ValueError(f"source #subdir= not found: {subdir}")
    return target


def _is_remote_archive(source: str) -> bool:
    if not source.startswith(("http://", "https://")):
        return False
    path = urllib.parse.urlparse(source).path.lower()
    return path.endswith((".zip", ".tar.gz", ".tgz"))


def _remote_archive_name(source: str) -> str:
    name = Path(urllib.parse.urlparse(source).path).name
    for suffix in (".tar.gz", ".tgz", ".zip"):
        if name.lower().endswith(suffix):
            return name[: -len(suffix)]
    return name or "plugin"


def _is_git_source(source: str) -> bool:
    return source.startswith(
        ("git@", "ssh://", "http://", "https://", "git://")
    ) or source.endswith(".git")


def _valid_name(name: str) -> bool:
    return bool(PLUGIN_NAME_RE.fullmatch(str(name or "")))


def _builtin_names() -> set[str]:
    from .hooks import BUILTIN_PLUGIN_DIR

    if not BUILTIN_PLUGIN_DIR.is_dir():
        return set()
    return {
        p.stem
        for p in BUILTIN_PLUGIN_DIR.glob("*.py")
        if not p.name.startswith("_") and p.name != "__init__.py"
    }


def compute_digest(plugin_dir: Path) -> str:
    """SHA-256 over installed plugin files (excluding manifest and caches)."""
    import hashlib

    root = Path(plugin_dir)
    h = hashlib.sha256()
    files: list[Path] = []
    for p in root.rglob("*"):
        rel = p.relative_to(root)
        if any(part in _IGNORE_NAMES for part in rel.parts):
            continue
        if p.suffix in _IGNORE_SUFFIXES or p.name == MANIFEST_NAME:
            continue
        if p.is_symlink():
            raise ValueError(f"refusing symlink in plugin directory: {rel}")
        if p.is_file():
            files.append(p)
    for p in sorted(files, key=lambda x: x.relative_to(root).as_posix()):
        rel = p.relative_to(root).as_posix()
        h.update(rel.encode("utf-8"))
        h.update(b"\0")
        h.update(p.read_bytes())
        h.update(b"\0")
    return "sha256:" + h.hexdigest()


def current_agent3_version() -> str:
    from .. import __version__

    return str(__version__)


def current_python_version() -> str:
    return platform.python_version()


def _spec_field_errors(doc: dict[str, Any]) -> list[str]:
    errors: list[str] = []
    for field in ("requires_agent3", "requires_python"):
        raw = doc.get(field)
        if raw is None:
            continue
        if not isinstance(raw, str):
            errors.append(f"manifest {field} must be a version specifier string")
            continue
        text = raw.strip()
        if not text:
            continue
        try:
            SpecifierSet(text)
        except InvalidSpecifier:
            errors.append(f"manifest {field} is not a valid version specifier: {text!r}")
    return errors


def compatibility_errors(
    manifest: dict[str, Any],
    *,
    agent3_version: str | None = None,
    python_version: str | None = None,
) -> list[str]:
    """Return compatibility reasons for optional requires_agent3 / requires_python."""
    errors: list[str] = []
    agent_ver = str(agent3_version or current_agent3_version())
    py_ver = str(python_version or current_python_version())
    checks = (
        ("requires_agent3", "agent3", agent_ver),
        ("requires_python", "Python", py_ver),
    )
    for field, label, running in checks:
        spec = str(manifest.get(field) or "").strip()
        if not spec:
            continue
        try:
            ok = Version(running) in SpecifierSet(spec)
        except (InvalidSpecifier, InvalidVersion) as exc:
            errors.append(f"invalid {field} {spec!r}: {exc}")
            continue
        if not ok:
            errors.append(
                f"requires {field.replace('requires_', '')} {spec} (running {label} {running})"
            )
    return errors


def eviction_file() -> Path:
    from ..infra.config import agent3_home

    return agent3_home() / EVICTION_FILE


def read_evictions() -> dict[str, dict[str, Any]]:
    """Read the plugins-disabled-by-update ledger (empty when absent)."""
    path = eviction_file()
    if not path.is_file():
        return {}
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
    except Exception as exc:
        raise ValueError(f"cannot read {EVICTION_FILE}: {exc}") from exc
    if not isinstance(doc, dict):
        raise ValueError(f"{EVICTION_FILE} must be a JSON object")
    raw = doc.get("plugins", {})
    if not isinstance(raw, dict):
        raise ValueError(f"{EVICTION_FILE} plugins must be an object")
    out: dict[str, dict[str, Any]] = {}
    for name, rec in raw.items():
        if isinstance(rec, dict):
            out[str(name)] = dict(rec)
    return out


def _write_evictions(plugins: dict[str, dict[str, Any]]) -> None:
    path = eviction_file()
    store.atomic_write_json(path, {"version": 1, "plugins": plugins})
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass


def _clear_eviction(name: str) -> bool:
    try:
        evictions = read_evictions()
    except ValueError:
        return False
    if name not in evictions:
        return False
    evictions.pop(name, None)
    _write_evictions(evictions)
    return True


def evicted_entries() -> list[dict[str, Any]]:
    """Pending plugins-disabled-by-update records, sorted by plugin name."""
    try:
        evictions = read_evictions()
    except ValueError:
        return []
    return [{"name": name, **rec} for name, rec in sorted(evictions.items())]


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def validate_manifest(doc: Any, plugin_dir: Path | None = None) -> tuple[dict[str, Any], list[str]]:
    """Validate a manifest dict; returns ``(normalized, errors)``."""
    errors: list[str] = []
    if not isinstance(doc, dict):
        return {}, ["plugin.json must be a JSON object"]
    name = str(doc.get("name") or "").strip()
    if not _valid_name(name):
        errors.append("manifest name must match [a-z0-9][a-z0-9_-]{0,63}")
    version = str(doc.get("version") or "").strip()
    if not version:
        errors.append("manifest version is required")
    entry = str(doc.get("entry") or "plugin.py").strip()
    if not entry or Path(entry).is_absolute() or ".." in Path(entry).parts:
        errors.append("manifest entry must be a relative path inside the plugin directory")
    raw_perms = doc.get("permissions")
    perms: list[str] = []
    if not isinstance(raw_perms, list):
        errors.append(
            f"manifest permissions must be a list (allowed: {'/'.join(ALLOWED_PERMISSIONS)})"
        )
    else:
        for item in raw_perms:
            if not isinstance(item, str) or item not in ALLOWED_PERMISSIONS:
                errors.append(
                    f"unknown manifest permission {item!r} "
                    f"(allowed: {', '.join(ALLOWED_PERMISSIONS)})"
                )
            elif item not in perms:
                perms.append(item)
    errors.extend(_spec_field_errors(doc))
    digest = str(doc.get("digest") or "").strip()
    out = dict(doc)
    out.update(
        {
            "name": name,
            "version": version,
            "entry": entry,
            "enabled": bool(doc.get("enabled", False)),
            "description": str(doc.get("description") or ""),
            "permissions": perms,
        }
    )
    for field in ("requires_agent3", "requires_python"):
        raw = doc.get(field)
        if isinstance(raw, str) and raw.strip():
            out[field] = raw.strip()
        elif field in out:
            out.pop(field, None)
    if digest:
        out["digest"] = digest
    if plugin_dir is not None and not errors:
        entry_path = (plugin_dir / entry).resolve()
        try:
            entry_path.relative_to(plugin_dir.resolve())
        except ValueError:
            errors.append("manifest entry escapes the plugin directory")
        else:
            if not entry_path.is_file():
                errors.append(f"entry file not found: {entry}")
            else:
                src_errors, _src_warnings = PL.validate_plugin_source(entry_path)
                errors.extend(src_errors)
        if digest:
            try:
                actual = compute_digest(plugin_dir)
            except ValueError as exc:
                errors.append(f"digest check failed: {exc}")
            else:
                if actual != digest:
                    errors.append(
                        "plugin files changed since install (digest mismatch; "
                        "run `agent3 plugins update <name>` or `plugins rehash <name>`)"
                    )
    return out, errors


def load_manifest(plugin_dir: Path) -> tuple[dict[str, Any], list[str]]:
    path = Path(plugin_dir) / MANIFEST_NAME
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
    except Exception as exc:
        return {}, [f"cannot read {MANIFEST_NAME}: {exc}"]
    return validate_manifest(doc, Path(plugin_dir))


def installed_entries() -> list[dict[str, Any]]:
    """All installed plugin directories with manifest status (never executes code)."""
    root = installed_root()
    if not root.is_dir():
        return []
    try:
        evictions = read_evictions()
    except ValueError:
        evictions = {}
    out: list[dict[str, Any]] = []
    for d in sorted(root.iterdir()):
        if not d.is_dir() or d.name.startswith("."):
            continue
        manifest, errors = load_manifest(d)
        name = manifest.get("name") or d.name
        compat = [] if errors else compatibility_errors(manifest)
        out.append(
            {
                "name": name,
                "dir": str(d),
                "enabled": bool(manifest.get("enabled", False)),
                "version": manifest.get("version", ""),
                "description": manifest.get("description", ""),
                "entry": manifest.get("entry", "plugin.py"),
                "permissions": manifest.get("permissions", []),
                "requires_agent3": manifest.get("requires_agent3", ""),
                "requires_python": manifest.get("requires_python", ""),
                "compatible": not errors and not compat,
                "compat_errors": compat,
                "evicted": name in evictions or d.name in evictions,
                "valid": not errors,
                "errors": errors,
            }
        )
    return out


def _backup_installed(dest: Path, *, keep: int = 3) -> Path:
    """Move an existing installed plugin directory into ``.backups/`` before replacing it."""
    root = dest.parent / ".backups"
    root.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
    backup = root / f"{dest.name}-{stamp}"
    shutil.move(str(dest), str(backup))
    old = sorted(root.glob(f"{dest.name}-*"))
    for stale in old[:-keep]:
        shutil.rmtree(stale, ignore_errors=True)
    return backup


def _copy_regular_tree(src: Path, dst: Path) -> None:
    for item in src.iterdir():
        if item.name in _IGNORE_NAMES or item.suffix in _IGNORE_SUFFIXES:
            continue
        target = dst / item.name
        if item.is_symlink():
            raise ValueError(f"refusing symlink in plugin source: {item.name}")
        if item.is_dir():
            target.mkdir(parents=True, exist_ok=True)
            _copy_regular_tree(item, target)
        elif item.is_file():
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(item, target)


def _unwrap_single_dir(work: Path) -> Path:
    """If the archive wrapped everything in one top-level directory, descend into it."""
    if (work / MANIFEST_NAME).is_file():
        return work
    entries = [p for p in work.iterdir() if p.name != "__MACOSX"]
    if len(entries) == 1 and entries[0].is_dir():
        return entries[0]
    return work


def _materialize_source(source: str, tmp: Path) -> Path:
    """Copy a local file/dir or shallow-clone a git URL into ``tmp`` (no execution)."""
    if _is_remote_archive(source):
        dest = tmp / "download"
        try:
            with urllib.request.urlopen(source, timeout=30) as resp:  # noqa: S310 - CLI supplied URL
                data = resp.read(MAX_ARCHIVE_BYTES + 1)
        except Exception as exc:
            raise ValueError(f"archive download failed: {str(exc)[:200]}") from exc
        if len(data) > MAX_ARCHIVE_BYTES:
            raise ValueError("archive download is too large (max 50MB)")
        dest.write_bytes(data)
        work = _extract_archive(dest, tmp / "src")
        return _unwrap_single_dir(work)
    if _is_git_source(source):
        repo = tmp / "repo"
        proc = subprocess.run(
            ["git", "clone", "--depth", "1", "--no-tags", "--single-branch", source, str(repo)],
            capture_output=True,
            check=False,
            text=True,
            timeout=120,
        )
        if proc.returncode != 0:
            raise ValueError(f"git clone failed: {(proc.stderr or proc.stdout).strip()[:300]}")
        return repo
    p = Path(source).expanduser()
    if not p.exists():
        raise ValueError(f"plugin source not found: {source}")
    if p.is_file():
        if _is_archive(p):
            work = _extract_archive(p, tmp / "src")
            return _unwrap_single_dir(work)
        if p.suffix != ".py":
            raise ValueError("file source must be a .py plugin file or .zip/.tar.gz archive")
        work = tmp / "src"
        work.mkdir(parents=True, exist_ok=True)
        shutil.copy2(p, work / "plugin.py")
        return work
    if p.is_dir():
        work = tmp / "src"
        work.mkdir(parents=True, exist_ok=True)
        _copy_regular_tree(p, work)
        return work
    raise ValueError(f"unsupported plugin source: {source}")


def install(
    source: str,
    *,
    name: str | None = None,
    force: bool = False,
    enable: bool = False,
) -> dict[str, Any]:
    """Install a plugin from a local dir/file or git URL into the plugin store.

    Disabled by default; enabling is a separate explicit action.
    """
    with tempfile.TemporaryDirectory(prefix="agent3-plugin-install-") as td:
        tmp = Path(td)
        base_source, subdir = _split_source(source)
        work = _materialize_source(base_source, tmp)
        work = _resolve_subdir(work, subdir)
        man_path = work / MANIFEST_NAME
        if man_path.is_file():
            try:
                doc = json.loads(man_path.read_text(encoding="utf-8"))
            except Exception as exc:
                raise ValueError(f"invalid {MANIFEST_NAME}: {exc}") from exc
        else:
            if _is_remote_archive(base_source):
                default_name = _remote_archive_name(base_source)
            elif _is_git_source(base_source):
                default_name = work.name
            else:
                default_name = Path(base_source).name
                for suffix in (".tar.gz", ".tgz", ".zip"):
                    if default_name.lower().endswith(suffix):
                        default_name = default_name[: -len(suffix)]
                        break
                else:
                    default_name = Path(default_name).stem
            if subdir:
                default_name = Path(subdir).name
            doc = {
                "name": name or default_name,
                "version": "0.1.0",
                "entry": "plugin.py" if (work / "plugin.py").is_file() else "",
                "description": "",
                "permissions": ["tools"],
            }
            if name:
                doc["name"] = name
        if name:
            doc["name"] = name
        manifest, errors = validate_manifest(doc, work)
        if errors:
            raise ValueError("; ".join(errors))
        compat = compatibility_errors(manifest)
        if compat:
            raise ValueError("plugin is incompatible with this agent3: " + "; ".join(compat))
        plugin_name = manifest["name"]
        if plugin_name in _builtin_names():
            raise ValueError(f"plugin name {plugin_name!r} collides with a builtin plugin")
        dest = installed_root() / plugin_name
        if dest.exists() and not force:
            raise ValueError(
                f"plugin {plugin_name!r} is already installed (use --force to replace)"
            )
        manifest["enabled"] = bool(enable)
        manifest["source"] = source
        store.atomic_write_json(work / MANIFEST_NAME, manifest)
        dest.parent.mkdir(parents=True, exist_ok=True)
        staging = dest.parent / f".{plugin_name}.installing"
        if staging.exists():
            shutil.rmtree(staging)
        _copy_regular_tree(work, staging)
        manifest["digest"] = compute_digest(staging)
        store.atomic_write_json(staging / MANIFEST_NAME, manifest)
        backup: Path | None = None
        if dest.exists():
            backup = _backup_installed(dest)
        try:
            staging.rename(dest)
        except Exception:
            if backup is not None and not dest.exists():
                backup.rename(dest)
            raise
        _clear_eviction(plugin_name)
        return load_manifest(dest)[0] | {
            "dir": str(dest),
            "backup": str(backup) if backup is not None else "",
        }


def set_enabled(name: str, enabled: bool) -> dict[str, Any]:
    if not _valid_name(name):
        raise ValueError(f"invalid plugin name: {name!r}")
    dest = installed_root() / name
    if not dest.is_dir():
        raise ValueError(f"plugin {name!r} is not installed")
    manifest, errors = load_manifest(dest)
    if errors:
        raise ValueError("; ".join(errors))
    if enabled:
        compat = compatibility_errors(manifest)
        if compat:
            raise ValueError("plugin is incompatible with this agent3: " + "; ".join(compat))
    manifest["enabled"] = bool(enabled)
    store.atomic_write_json(dest / MANIFEST_NAME, manifest)
    _clear_eviction(name)
    return manifest


def uninstall(name: str) -> Path:
    if not _valid_name(name):
        raise ValueError(f"invalid plugin name: {name!r}")
    dest = installed_root() / name
    if not dest.is_dir():
        raise ValueError(f"plugin {name!r} is not installed")
    shutil.rmtree(dest)
    _clear_eviction(name)
    return dest


def update(name: str, *, enable: bool | None = None) -> dict[str, Any]:
    """Reinstall an installed plugin from its recorded source.

    Preserves the current enabled state by default.  If the plugin was
    disabled by an earlier update, a successful update re-enables it (unless
    *enable* explicitly says otherwise) and clears its eviction record.
    """
    if not _valid_name(name):
        raise ValueError(f"invalid plugin name: {name!r}")
    dest = installed_root() / name
    if not dest.is_dir():
        raise ValueError(f"plugin {name!r} is not installed")
    try:
        raw = json.loads((dest / MANIFEST_NAME).read_text(encoding="utf-8"))
    except Exception as exc:
        raise ValueError(f"cannot read {MANIFEST_NAME}: {exc}") from exc
    if not isinstance(raw, dict):
        raise ValueError(f"{MANIFEST_NAME} must be a JSON object")
    source = str(raw.get("source") or "").strip()
    if not source:
        raise ValueError(f"plugin {name!r} has no recorded source")
    try:
        evicted = name in read_evictions()
    except ValueError:
        evicted = False
    target_enabled = bool(raw.get("enabled", False)) if enable is None else bool(enable)
    if evicted and enable is None:
        target_enabled = True
    result = install(
        source,
        name=str(raw.get("name") or name),
        force=True,
        enable=target_enabled,
    )
    if evicted:
        _clear_eviction(name)
    return result


def reconcile_evictions() -> dict[str, list[str]]:
    """Disable enabled plugins incompatible with this core; restore now-compatible evictions.

    Local-only (no network, never executes plugin code).  Called at gateway startup.
    """
    evictions = read_evictions()
    evicted: list[str] = []
    restored: list[str] = []
    pending: list[str] = []
    root = installed_root()
    if root.is_dir():
        for d in sorted(root.iterdir()):
            if not d.is_dir() or d.name.startswith("."):
                continue
            manifest, errors = load_manifest(d)
            if errors or not manifest.get("enabled", False):
                continue
            compat = compatibility_errors(manifest)
            if not compat:
                continue
            plugin_name = str(manifest.get("name") or d.name)
            manifest["enabled"] = False
            store.atomic_write_json(d / MANIFEST_NAME, manifest)
            evictions[plugin_name] = {
                "enabled": True,
                "reason": "; ".join(compat),
                "disabled_at": _now(),
                "version": manifest.get("version", ""),
                "requires_agent3": manifest.get("requires_agent3", ""),
                "requires_python": manifest.get("requires_python", ""),
                "retries": 0,
            }
            evicted.append(plugin_name)
    for name in sorted(evictions):
        dest = root / name
        if not dest.is_dir():
            pending.append(name)
            continue
        manifest, errors = load_manifest(dest)
        if errors:
            pending.append(name)
            continue
        if compatibility_errors(manifest):
            pending.append(name)
            continue
        manifest["enabled"] = True
        store.atomic_write_json(dest / MANIFEST_NAME, manifest)
        evictions.pop(name, None)
        restored.append(name)
    if evicted or restored:
        if evictions:
            _write_evictions(evictions)
        else:
            try:
                eviction_file().unlink(missing_ok=True)
            except OSError:
                pass
    return {"evicted": evicted, "restored": restored, "pending": pending}


def retry_evicted(*, fetch_updates: bool = True) -> dict[str, list[Any]]:
    """Retry plugins disabled by update: re-enable now-compatible, else reinstall from source."""
    restored: list[str] = []
    updated: list[str] = []
    pending: list[dict[str, str]] = []
    try:
        evictions = read_evictions()
    except ValueError as exc:
        return {"restored": [], "updated": [], "pending": [{"name": "*", "error": str(exc)}]}
    for name in sorted(evictions):
        dest = installed_root() / name
        if dest.is_dir():
            manifest, errors = load_manifest(dest)
            if not errors and not compatibility_errors(manifest):
                manifest["enabled"] = True
                store.atomic_write_json(dest / MANIFEST_NAME, manifest)
                evictions.pop(name, None)
                restored.append(name)
                continue
            if errors:
                pending.append({"name": name, "error": "; ".join(errors)[:200]})
                continue
        if not fetch_updates:
            pending.append({"name": name, "error": "still incompatible (retry with update)"})
            continue
        try:
            update(name)
        except ValueError as exc:
            rec = evictions.get(name, {})
            rec["retries"] = int(rec.get("retries", 0)) + 1
            rec["last_retry"] = _now()
            rec["last_error"] = str(exc)[:300]
            evictions[name] = rec
            pending.append({"name": name, "error": str(exc)[:200]})
            continue
        evictions.pop(name, None)
        updated.append(name)
    if evictions:
        _write_evictions(evictions)
    else:
        try:
            eviction_file().unlink(missing_ok=True)
        except OSError:
            pass
    return {"restored": restored, "updated": updated, "pending": pending}


def list_backups(name: str) -> list[Path]:
    """Backup directories for an installed plugin, newest first."""
    if not _valid_name(name):
        raise ValueError(f"invalid plugin name: {name!r}")
    root = installed_root() / ".backups"
    if not root.is_dir():
        return []
    return sorted((p for p in root.glob(f"{name}-*") if p.is_dir()), reverse=True)


def rollback(name: str, *, backup: str | None = None) -> dict[str, Any]:
    """Restore an installed plugin from a previous backup (newest by default)."""
    if not _valid_name(name):
        raise ValueError(f"invalid plugin name: {name!r}")
    backups = list_backups(name)
    if not backups:
        raise ValueError(f"plugin {name!r} has no backups")
    if backup:
        chosen = Path(backup).name
        if not chosen.startswith(f"{name}-") or chosen != backup:
            raise ValueError(f"invalid backup name: {backup!r}")
        target = installed_root() / ".backups" / chosen
        if not target.is_dir():
            raise ValueError(f"backup not found: {backup}")
    else:
        target = backups[0]
    manifest, errors = load_manifest(target)
    if errors:
        raise ValueError(f"backup manifest invalid: {'; '.join(errors)}")
    compat = compatibility_errors(manifest)
    if compat:
        raise ValueError("backup plugin is incompatible with this agent3: " + "; ".join(compat))
    dest = installed_root() / name
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
    archived: Path | None = None
    if dest.exists():
        archived = installed_root() / f".rollback-{name}-{stamp}"
        shutil.move(str(dest), str(archived))
    try:
        shutil.move(str(target), str(dest))
    except Exception:
        if archived is not None and archived.exists() and not dest.exists():
            archived.rename(dest)
        raise
    restored_from = target.name
    if archived is not None:
        root = dest.parent / ".backups"
        root.mkdir(parents=True, exist_ok=True)
        final_archived = root / f"{name}-{stamp}-pre-rollback"
        shutil.move(str(archived), str(final_archived))
        archived = final_archived
    keep = 3
    for stale in sorted((dest.parent / ".backups").glob(f"{name}-*"))[:-keep]:
        shutil.rmtree(stale, ignore_errors=True)
    out = dict(manifest)
    if archived is not None:
        out["backup"] = str(archived)
    out["restored_from"] = restored_from
    return out


def rehash(name: str) -> dict[str, Any]:
    """Trust the current files: recompute and store the manifest digest."""
    if not _valid_name(name):
        raise ValueError(f"invalid plugin name: {name!r}")
    dest = installed_root() / name
    if not dest.is_dir():
        raise ValueError(f"plugin {name!r} is not installed")
    raw = json.loads((dest / MANIFEST_NAME).read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        raise ValueError(f"{MANIFEST_NAME} must be a JSON object")
    raw.pop("digest", None)
    manifest, errors = validate_manifest(raw, dest)
    if errors:
        raise ValueError("; ".join(errors))
    manifest["digest"] = compute_digest(dest)
    store.atomic_write_json(dest / MANIFEST_NAME, manifest)
    return manifest


def scaffold(
    name: str,
    directory: str | Path = ".",
    *,
    permissions: tuple[str, ...] | list[str] = ("tools",),
    description: str = "",
    force: bool = False,
) -> Path:
    """Create a minimal valid plugin package under ``directory/<name>/``."""
    if not _valid_name(name):
        raise ValueError("plugin name must match [a-z0-9][a-z0-9_-]{0,63}")
    perms: list[str] = []
    for item in permissions:
        if item not in ALLOWED_PERMISSIONS:
            raise ValueError(
                f"unknown permission {item!r} (allowed: {', '.join(ALLOWED_PERMISSIONS)})"
            )
        if item not in perms:
            perms.append(item)
    target = Path(directory).expanduser().resolve() / name
    if target.exists():
        if not force:
            raise ValueError(f"target already exists: {target} (use --force to overwrite)")
        if not (target / MANIFEST_NAME).is_file():
            raise ValueError(f"refusing to overwrite non-plugin directory: {target}")
        shutil.rmtree(target)
    target.mkdir(parents=True, exist_ok=True)
    fn_name = name.replace("-", "_") + "_ping"
    manifest = {
        "name": name,
        "version": "0.1.0",
        "entry": "plugin.py",
        "description": description,
        "permissions": perms,
        "enabled": False,
    }
    store.atomic_write_json(target / MANIFEST_NAME, manifest)
    (target / "plugin.py").write_text(
        f'"""Example installed plugin: {name}."""\n\n'
        "from __future__ import annotations\n\n"
        "from langchain_core.tools import tool\n\n\n"
        "@tool\n"
        f"def {fn_name}(text: str) -> str:\n"
        f'    """Echo text back as {name}; replace with a single-point capability."""\n'
        '    return "' + name + ': " + text\n\n\n'
        "def register(api):\n"
        "    api.register_tool(" + fn_name + ")\n",
        encoding="utf-8",
    )
    (target / "README.md").write_text(
        f"# {name}\n\n"
        f"{description or 'Installed agent3 plugin.'}\n\n"
        "```bash\n"
        f"agent3 plugins install {target}\n"
        f"agent3 plugins enable {name}\n"
        "# set AGENT3_INSTALLED_PLUGINS=1 in the runtime env\n"
        "```\n",
        encoding="utf-8",
    )
    manifest, errors = load_manifest(target)
    if errors:
        raise ValueError("; ".join(errors))
    return target


def get_installed(name: str) -> dict[str, Any] | None:
    for entry in installed_entries():
        if entry["name"] == name or Path(entry["dir"]).name == name:
            return entry
    return None
