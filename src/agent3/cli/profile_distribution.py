"""Shareable agent3 profile distributions (local directory or git URL).

A distribution is a directory with ``distribution.yaml`` at its root.  Only
explicitly distribution-owned paths are copied (never credentials, channel
tokens, pairing data, runtime state or symlinks).  Installing/updating never
executes anything from the source; it is a file overlay.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path, PurePosixPath
from typing import Any

from ..infra import config

MANIFEST_FILENAME = "distribution.yaml"
ENV_TEMPLATE_FILENAME = ".env.template"
ENV_EXAMPLE_FILENAME = ".env.EXAMPLE"
DEFAULT_OWNED: tuple[str, ...] = (
    "SOUL.md",
    "config.yaml",
    "mcp.json",
    "skills",
    "cron",
    "cron.json",
    MANIFEST_FILENAME,
)
_GIT_URL_RE = re.compile(
    r"^(?:https?://|file://|ssh://|git://|git@|[\w.-]+@[\w.-]+:|github\.com/|gitee\.com/)",
    re.IGNORECASE,
)
_BANNED_PARTS = frozenset(
    {
        ".env",
        "gateway.env",
        "gateway.yaml",
        "paired.json",
        "approval_whitelist.json",
        "a2a_token",
        "a2a_peers.json",
        "webhook_token",
        "browser_profile",
        "runs",
        "sessions",
        "memories",
        ".git",
    }
)
_PRIVATE_PREFIXES = (".env.",)
_PRIVATE_ALLOWED = {".env.template", ".env.EXAMPLE"}


class DistributionError(ValueError):
    """Invalid manifest/source or install/update failure."""


@dataclass
class DistributionManifest:
    name: str
    version: str = "0.1.0"
    description: str = ""
    agent3_requires: str = ""
    author: str = ""
    license: str = ""
    env_requires: list[dict[str, Any]] = field(default_factory=list)
    distribution_owned: list[str] = field(default_factory=list)
    source: str = ""
    installed_at: str = ""

    @classmethod
    def from_dict(cls, data: Any) -> DistributionManifest:
        if not isinstance(data, dict):
            raise DistributionError(f"{MANIFEST_FILENAME} must be a mapping")
        raw_name = str(data.get("name") or "").strip()
        if not raw_name:
            raise DistributionError(f"{MANIFEST_FILENAME} missing 'name'")
        env_raw = data.get("env_requires") or []
        if not isinstance(env_raw, list):
            raise DistributionError("env_requires must be a list")
        env_requires: list[dict[str, Any]] = []
        for entry in env_raw:
            if not isinstance(entry, dict) or not str(entry.get("name") or "").strip():
                raise DistributionError("env_requires entry needs a 'name'")
            env_requires.append(
                {
                    "name": str(entry["name"]).strip(),
                    "description": str(entry.get("description") or ""),
                    "required": bool(entry.get("required", True)),
                    "default": entry.get("default"),
                }
            )
        owned_raw = data.get("distribution_owned") or []
        if not isinstance(owned_raw, list):
            raise DistributionError("distribution_owned must be a list")
        owned = [str(p).strip().strip("/") for p in owned_raw if str(p).strip()]
        return cls(
            name=raw_name,
            version=str(data.get("version") or "0.1.0").strip(),
            description=str(data.get("description") or ""),
            agent3_requires=str(data.get("agent3_requires") or "").strip(),
            author=str(data.get("author") or ""),
            license=str(data.get("license") or ""),
            env_requires=env_requires,
            distribution_owned=owned,
            source=str(data.get("source") or ""),
            installed_at=str(data.get("installed_at") or ""),
        )

    def to_dict(self) -> dict[str, Any]:
        optional = {
            "description": self.description,
            "agent3_requires": self.agent3_requires,
            "author": self.author,
            "license": self.license,
            "env_requires": self.env_requires,
            "distribution_owned": self.distribution_owned,
            "source": self.source,
            "installed_at": self.installed_at,
        }
        out: dict[str, Any] = {"name": self.name, "version": self.version}
        out.update({key: value for key, value in optional.items() if value})
        return out

    def owned_paths(self) -> list[str]:
        return list(self.distribution_owned) if self.distribution_owned else list(DEFAULT_OWNED)


def read_manifest(root: Path) -> DistributionManifest | None:
    path = Path(root) / MANIFEST_FILENAME
    if not path.is_file():
        return None
    doc = config.load_yaml(path)
    return DistributionManifest.from_dict(doc)


def write_manifest(root: Path, manifest: DistributionManifest) -> None:
    write_manifest_file(Path(root) / MANIFEST_FILENAME, manifest)


def write_manifest_file(path: Path, manifest: DistributionManifest) -> None:
    import yaml

    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.tmp-{os.getpid()}")
    tmp.write_text(yaml.safe_dump(manifest.to_dict(), sort_keys=False), encoding="utf-8")
    os.chmod(tmp, 0o600)
    os.replace(tmp, path)


def _parse_version(value: str) -> tuple[int, ...] | None:
    match = re.fullmatch(r"v?(\d+(?:\.\d+)*)", value.strip())
    if not match:
        return None
    return tuple(int(part) for part in match.group(1).split("."))


def _check_requires(spec: str) -> None:
    if not spec:
        return
    from .. import __version__

    current = _parse_version(__version__) or ()
    match = re.fullmatch(r"(>=|==|>)\s*(.+)", spec.strip())
    if not match:
        raise DistributionError(f"unsupported agent3_requires spec {spec!r} (use >=x.y.z)")
    op, wanted = match.group(1), _parse_version(match.group(2))
    if wanted is None:
        raise DistributionError(f"invalid agent3_requires version {spec!r}")
    width = max(len(current), len(wanted))
    cur = current + (0,) * (width - len(current))
    want = wanted + (0,) * (width - len(wanted))
    ok = {">=": cur >= want, "==": cur == want, ">": cur > want}[op]
    if not ok:
        raise DistributionError(f"distribution requires agent3 {spec}, current is {__version__}")


def _is_git_source(source: str) -> bool:
    if Path(source).expanduser().exists():
        return False
    return bool(_GIT_URL_RE.match(source.strip()))


def _normalize_git_url(source: str) -> str:
    text = source.strip()
    if re.match(r"^(github\.com|gitee\.com)/", text, re.IGNORECASE):
        return f"https://{text}"
    return text


def _git_clone(url: str, dest: Path) -> None:
    from ..core.guard import redact_secrets

    env = dict(os.environ)
    env.update({"GIT_TERMINAL_PROMPT": "0", "GIT_ASKPASS": "true"})
    try:
        proc = subprocess.run(
            ["git", "clone", "--depth", "1", url, str(dest)],
            capture_output=True,
            text=True,
            timeout=120,
            check=False,
            env=env,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise DistributionError(f"failed to fetch distribution: {exc}") from exc
    if proc.returncode != 0:
        detail = redact_secrets((proc.stderr or proc.stdout or "").strip())
        tail = " | ".join(detail.splitlines()[-3:])
        raise DistributionError(f"git clone failed ({proc.returncode}): {tail}")


def _resolve_source(source: str, temp_root: Path) -> tuple[Path, str]:
    local = Path(source).expanduser()
    if local.exists():
        if not local.is_dir():
            raise DistributionError("distribution source must be a directory or git URL")
        root = local.resolve()
        if not (root / MANIFEST_FILENAME).is_file():
            raise DistributionError(f"source {root} has no {MANIFEST_FILENAME} at its root")
        return root, str(root)
    if not _is_git_source(source):
        raise DistributionError(f"source {source!r} is neither an existing directory nor a git URL")
    url = _normalize_git_url(source)
    clone_dir = temp_root / "repo"
    _git_clone(url, clone_dir)
    if not (clone_dir / MANIFEST_FILENAME).is_file():
        raise DistributionError(f"git source {url} has no {MANIFEST_FILENAME} at its root")
    return clone_dir, url


def _safe_rel(rel: str) -> PurePosixPath:
    pure = PurePosixPath(rel)
    if pure.is_absolute() or any(part in ("", ".", "..") for part in pure.parts):
        raise DistributionError(f"invalid distribution_owned path {rel!r}")
    if pure.parts[0] in _BANNED_PARTS or pure.parts[0] == "gateway.yaml":
        raise DistributionError(f"distribution may not own private/runtime path {rel!r}")
    for part in pure.parts:
        if part in _BANNED_PARTS:
            raise DistributionError(f"distribution may not own private/runtime path {rel!r}")
    return pure


def _is_private_name(name: str) -> bool:
    if name in _PRIVATE_ALLOWED:
        return False
    if name in _BANNED_PARTS:
        return True
    return any(name.startswith(prefix) for prefix in _PRIVATE_PREFIXES)


def _copy_file(src: Path, dst: Path, *, preserve: bool) -> bool:
    if preserve and dst.exists():
        return False
    dst.parent.mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(dst.parent, 0o700)
    except OSError:
        pass
    shutil.copy2(src, dst)
    try:
        os.chmod(dst, 0o600)
    except OSError:
        pass
    return True


def _copy_owned_tree(
    src_root: Path, dest_root: Path, owned: list[str], *, preserve_config: bool
) -> tuple[list[str], list[str]]:
    copied: list[str] = []
    skipped: list[str] = []
    for rel in owned:
        pure = _safe_rel(rel)
        if pure.as_posix() == MANIFEST_FILENAME:
            continue
        src = src_root.joinpath(*pure.parts)
        if not src.exists():
            if rel not in {MANIFEST_FILENAME, *DEFAULT_OWNED}:
                skipped.append(f"{rel} (missing)")
            continue
        if src.is_symlink():
            skipped.append(f"{rel} (symlink)")
            continue
        preserve = preserve_config and pure.as_posix() == "config.yaml"
        dest = dest_root.joinpath(*pure.parts)
        if src.is_file():
            if _copy_file(src, dest, preserve=preserve):
                copied.append(pure.as_posix())
            else:
                skipped.append(f"{pure.as_posix()} (preserved)")
            continue
        if not src.is_dir():
            skipped.append(f"{rel} (not a regular file/dir)")
            continue
        for root, dirs, files in os.walk(src, followlinks=False):
            root_path = Path(root)
            dirs[:] = [d for d in dirs if not (root_path / d).is_symlink()]
            rel_dir = root_path.relative_to(src_root)
            try:
                os.chmod(dest_root.joinpath(*rel_dir.parts), 0o700)
            except OSError:
                pass
            for name in files:
                if _is_private_name(name) or (
                    pure.as_posix() == "cron" and (rel_dir / name).as_posix() != "cron/jobs.json"
                ):
                    skipped.append(f"{(rel_dir / name).as_posix()} (private)")
                    continue
                file_src = root_path / name
                if file_src.is_symlink() or not file_src.is_file():
                    skipped.append(f"{(rel_dir / name).as_posix()} (not regular)")
                    continue
                file_dest = dest_root.joinpath(*rel_dir.parts, name)
                if _copy_file(file_src, file_dest, preserve=False):
                    copied.append((rel_dir / name).as_posix())
    for template in (ENV_TEMPLATE_FILENAME, ENV_EXAMPLE_FILENAME):
        src = src_root / template
        if (
            src.is_file()
            and not src.is_symlink()
            and _copy_file(src, dest_root / template, preserve=False)
        ):
            copied.append(template)
    return copied, skipped


def _ensure_profile_yaml(home: Path, name: str) -> None:
    from . import profile as profile_mod

    if not (home / "profile.yaml").is_file():
        profile_mod._write_profile_yaml(home, name, memory_bank=f"agent3-{name}")


def _missing_env(manifest: DistributionManifest, name: str) -> list[str]:
    present = set(config.profile_secret_map(name).keys())
    missing: list[str] = []
    for entry in manifest.env_requires:
        key = str(entry["name"])
        if key in present or key in os.environ:
            continue
        if entry.get("default") is not None:
            continue
        if entry.get("required", True):
            missing.append(key)
        else:
            missing.append(f"{key} (optional)")
    return missing


def _confirm(message: str, yes: bool) -> bool:
    if yes:
        return True
    if not sys.stdin.isatty():
        raise DistributionError("confirmation required: pass -y/--yes in non-interactive mode")
    answer = input(f"{message} [y/N] ").strip().lower()
    return answer in {"y", "yes"}


def _print_manifest(manifest: DistributionManifest, source: str) -> None:
    print(f"Distribution: {manifest.name}@{manifest.version}")
    if manifest.description:
        print(f"  description: {manifest.description}")
    if manifest.agent3_requires:
        print(f"  agent3_requires: {manifest.agent3_requires}")
    if manifest.author:
        print(f"  author: {manifest.author}")
    if manifest.license:
        print(f"  license: {manifest.license}")
    print(f"  source: {source}")
    print(f"  owned: {', '.join(manifest.owned_paths())}")
    if manifest.env_requires:
        keys = ", ".join(str(e["name"]) for e in manifest.env_requires)
        print(f"  env_requires: {keys}")


def install_profile(
    source: str,
    *,
    name: str | None = None,
    alias: bool = False,
    force: bool = False,
    yes: bool = False,
) -> int:
    temp_root = Path(tempfile.mkdtemp(prefix="agent3-dist-"))
    os.chmod(temp_root, 0o700)
    try:
        src_root, canonical_source = _resolve_source(source, temp_root)
        manifest = read_manifest(src_root)
        if manifest is None:
            raise DistributionError(f"{MANIFEST_FILENAME} not found in source")
        target_name = (name or manifest.name).strip()
        config.validate_profile_name(target_name)
        if target_name == "default":
            raise DistributionError(
                "cannot install a distribution as the reserved 'default' profile"
            )
        _check_requires(manifest.agent3_requires)
        home = config.profiles_root() / target_name
        if home.exists() and not force:
            raise DistributionError(
                f"profile '{target_name}' already exists; use --force or `agent3 profile update`"
            )
        _print_manifest(manifest, canonical_source)
        if not home.exists():
            from . import profile as profile_mod

            bank = f"agent3-{target_name}"
            owner = profile_mod._bank_owners().get(bank)
            if owner:
                raise DistributionError(
                    f"memory bank '{bank}' already belongs to profile '{owner}'; "
                    "install under another name or pass --memory-bank via `profile create`"
                )
            if bank in profile_mod._load_retired_banks():
                raise DistributionError(
                    f"memory bank '{bank}' is retired from a deleted profile; "
                    f"purge it first: agent3 profile purge-identity {target_name}"
                )
        if not _confirm(f"Install profile '{target_name}'?", yes):
            raise DistributionError("cancelled")
        home.mkdir(parents=True, exist_ok=True)
        try:
            os.chmod(home, 0o700)
        except OSError:
            pass
        _ensure_profile_yaml(home, target_name)
        copied, skipped = _copy_owned_tree(
            src_root, home, manifest.owned_paths(), preserve_config=False
        )
        manifest.source = canonical_source
        manifest.installed_at = datetime.now(UTC).isoformat(timespec="seconds")
        write_manifest(home, manifest)
        print(f"installed profile '{target_name}' -> {home}")
        print(f"files: {len(copied)}; skipped: {len(skipped)}")
        for item in skipped:
            print(f"  skipped: {item}")
        missing = _missing_env(manifest, target_name)
        if missing:
            print(
                "missing env keys (set them in the profile .env/gateway.env): " + ", ".join(missing)
            )
        if alias:
            from . import profile as profile_mod

            rc = profile_mod.alias_profile(target_name)
            if rc != 0:
                raise DistributionError(f"profile installed but alias creation failed ({rc})")
        return 0
    finally:
        shutil.rmtree(temp_root, ignore_errors=True)


def update_profile(name: str, *, force_config: bool = False, yes: bool = False) -> int:
    name = config.validate_profile_name(name)
    home = config.profiles_root() / name
    if not home.is_dir():
        raise DistributionError(f"unknown profile '{name}'")
    current = read_manifest(home)
    if current is None:
        raise DistributionError(f"profile '{name}' is not a distribution (no {MANIFEST_FILENAME})")
    if not current.source:
        raise DistributionError(
            f"profile '{name}' has no recorded source; reinstall with `agent3 profile install <source> --name {name} --force`"
        )
    temp_root = Path(tempfile.mkdtemp(prefix="agent3-dist-"))
    os.chmod(temp_root, 0o700)
    try:
        src_root, canonical_source = _resolve_source(current.source, temp_root)
        manifest = read_manifest(src_root)
        if manifest is None:
            raise DistributionError(f"{MANIFEST_FILENAME} not found in source")
        if manifest.name != name:
            raise DistributionError(
                f"source manifest name {manifest.name!r} does not match profile {name!r}"
            )
        _check_requires(manifest.agent3_requires)
        _print_manifest(manifest, canonical_source)
        if not _confirm(f"Update profile '{name}'?", yes):
            raise DistributionError("cancelled")
        copied, skipped = _copy_owned_tree(
            src_root,
            home,
            manifest.owned_paths(),
            preserve_config=not force_config,
        )
        manifest.source = canonical_source
        manifest.installed_at = datetime.now(UTC).isoformat(timespec="seconds")
        write_manifest(home, manifest)
        print(f"updated profile '{name}' -> {home}")
        print(f"version: {current.version} -> {manifest.version}")
        print(f"files: {len(copied)}; skipped: {len(skipped)}")
        for item in skipped:
            print(f"  skipped: {item}")
        missing = _missing_env(manifest, name)
        if missing:
            print(
                "missing env keys (set them in the profile .env/gateway.env): " + ", ".join(missing)
            )
        return 0
    finally:
        shutil.rmtree(temp_root, ignore_errors=True)


def profile_info(name: str, *, as_json: bool = False) -> int:
    name = config.validate_profile_name(name)
    home = config.profiles_root() / name
    if not home.is_dir():
        raise DistributionError(f"unknown profile '{name}'")
    manifest = read_manifest(home)
    if manifest is None:
        raise DistributionError(f"profile '{name}' is not a distribution")
    payload = manifest.to_dict()
    payload["profile"] = name
    payload["home"] = str(home)
    missing = _missing_env(manifest, name)
    payload["env_missing"] = missing
    if as_json:
        print(json.dumps(payload, ensure_ascii=False, indent=2))
        return 0
    print(f"Profile:      {name}")
    print(f"Home:         {home}")
    print(f"Distribution: {manifest.name}@{manifest.version}")
    if manifest.description:
        print(f"Description:  {manifest.description}")
    if manifest.agent3_requires:
        print(f"Requires:     agent3 {manifest.agent3_requires}")
    if manifest.author:
        print(f"Author:       {manifest.author}")
    if manifest.license:
        print(f"License:      {manifest.license}")
    if manifest.source:
        print(f"Source:       {manifest.source}")
    if manifest.installed_at:
        print(f"Installed:    {manifest.installed_at}")
    print(f"Owned:        {', '.join(manifest.owned_paths())}")
    if manifest.env_requires:
        present = set(config.profile_secret_map(name).keys())
        for entry in manifest.env_requires:
            key = str(entry["name"])
            ok = key in present or key in os.environ or entry.get("default") is not None
            print(f"Env:          {key} -> {'present' if ok else 'missing'}")
    return 0
