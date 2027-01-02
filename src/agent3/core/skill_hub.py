"""Skill hub: configurable taps (local dirs / git repos), search, install, publish."""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import tempfile
import time
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

from . import skills as SK

TAPS_FILE = "skill_taps.json"
HUB_DIR = "skill_hub"
_TAP_NAME_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")
_REPO_SHORTHAND_RE = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")
_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
MAX_REGISTRY_BYTES = 512_000
_REGISTRY_TIMEOUT_SECONDS = 15


def _is_registry_url(raw: str) -> bool:
    parsed = urllib.parse.urlparse(raw)
    return parsed.scheme in {"http", "https"} and parsed.path.lower().endswith(".json")


def _check_registry_url(url: str) -> None:
    parsed = urllib.parse.urlparse(url)
    if parsed.scheme == "https":
        return
    if parsed.scheme == "http" and parsed.hostname in {"localhost", "127.0.0.1", "::1"}:
        return
    raise ValueError("registry tap URL must be https (http allowed only for localhost)")


def _taps_path(home: Path) -> Path:
    return home / TAPS_FILE


def load_taps(home: Path | str) -> dict[str, dict[str, Any]]:
    path = _taps_path(Path(home).expanduser())
    if not path.is_file():
        return {}
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    raw = doc.get("taps") if isinstance(doc, dict) else None
    if not isinstance(raw, dict):
        return {}
    return {str(k): dict(v) for k, v in raw.items() if isinstance(v, dict)}


def save_taps(home: Path | str, taps: dict[str, dict[str, Any]]) -> None:
    base = Path(home).expanduser()
    base.mkdir(parents=True, exist_ok=True)
    path = _taps_path(base)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(
        json.dumps({"version": 1, "taps": taps}, ensure_ascii=False, indent=2, sort_keys=True)
        + "\n",
        encoding="utf-8",
    )
    try:
        tmp.chmod(0o600)
    except OSError:
        pass
    tmp.replace(path)


def _default_tap_name(source: str, kind: str) -> str:
    if kind == "dir":
        name = Path(source).name
    elif _REPO_SHORTHAND_RE.fullmatch(source):
        name = source.replace("/", "-")
    else:
        parsed = urllib.parse.urlparse(source)
        name = Path(parsed.path.rstrip("/")).stem if parsed.path else parsed.netloc
    name = re.sub(r"[^a-zA-Z0-9_-]+", "-", name).strip("-_").lower()
    return name[:64] or "tap"


def add_tap(home: Path | str, source: str, *, name: str | None = None) -> dict[str, Any]:
    raw = str(source or "").strip()
    if not raw:
        raise ValueError("tap source is required")
    p = Path(raw).expanduser()
    if p.is_dir() and not p.is_symlink():
        resolved = p.resolve()
        entry: dict[str, Any] = {"type": "dir", "path": str(resolved)}
        kind = "dir"
    elif _REPO_SHORTHAND_RE.fullmatch(raw):
        entry = {"type": "git", "url": f"https://github.com/{raw}.git"}
        kind = "git"
    elif _is_registry_url(raw):
        _check_registry_url(raw)
        entry = {"type": "registry", "url": raw}
        kind = "registry"
    elif raw.startswith(
        ("git@", "ssh://", "http://", "https://", "git://", "file://")
    ) or raw.endswith(".git"):
        entry = {"type": "git", "url": raw}
        kind = "git"
    else:
        raise ValueError(f"unsupported tap source: {raw} (local dir, owner/repo, or git URL)")
    tap_name = (name or _default_tap_name(raw, kind)).strip().lower()
    if not _TAP_NAME_RE.match(tap_name):
        raise ValueError(f"invalid tap name: {tap_name!r}")
    taps = load_taps(home)
    existing = taps.get(tap_name)
    if existing is not None:
        if kind == "dir":
            same = existing.get("type") == "dir" and existing.get("path") == entry.get("path")
        else:
            same = existing.get("type") == kind and existing.get("url") == entry.get("url")
        if same:
            return {"name": tap_name, **existing}
        raise ValueError(f"tap {tap_name!r} already exists with a different source")
    entry["added_at"] = round(time.time(), 3)
    taps[tap_name] = entry
    save_taps(home, taps)
    return {"name": tap_name, **entry}


def remove_tap(home: Path | str, name: str) -> bool:
    taps = load_taps(home)
    existed = name in taps
    if existed:
        del taps[name]
        save_taps(home, taps)
        cache = Path(home).expanduser() / HUB_DIR / "taps" / name
        if cache.is_dir():
            shutil.rmtree(cache, ignore_errors=True)
    return existed


def list_taps(home: Path | str) -> list[dict[str, Any]]:
    return [{"name": name, **entry} for name, entry in sorted(load_taps(home).items())]


def _sync_git_tap(home: Path, name: str, entry: dict[str, Any], refresh: bool) -> Path:
    cache = home / HUB_DIR / "taps" / name
    url = str(entry.get("url") or "")
    if not url:
        raise ValueError(f"tap {name!r} has no git url")
    if (cache / ".git").is_dir():
        if refresh:
            proc = subprocess.run(
                ["git", "-C", str(cache), "pull", "--ff-only"],
                capture_output=True,
                check=False,
                text=True,
                timeout=120,
            )
            if proc.returncode != 0:
                raise ValueError(
                    f"tap {name!r} refresh failed: {(proc.stderr or proc.stdout).strip()[:300]}"
                )
        return cache
    if cache.exists():
        shutil.rmtree(cache, ignore_errors=True)
    cache.parent.mkdir(parents=True, exist_ok=True)
    proc = subprocess.run(
        ["git", "clone", "--depth", "1", "--no-tags", "--single-branch", url, str(cache)],
        capture_output=True,
        check=False,
        text=True,
        timeout=120,
    )
    if proc.returncode != 0:
        shutil.rmtree(cache, ignore_errors=True)
        raise ValueError(f"tap {name!r} clone failed: {(proc.stderr or proc.stdout).strip()[:300]}")
    return cache


def _load_registry(
    home: Path, name: str, entry: dict[str, Any], refresh: bool
) -> list[dict[str, Any]]:
    url = str(entry.get("url") or "")
    if not url:
        raise ValueError(f"tap {name!r} has no registry url")
    _check_registry_url(url)
    cache = home / HUB_DIR / "taps" / name / "registry.json"
    if refresh or not cache.is_file():
        try:
            with urllib.request.urlopen(url, timeout=_REGISTRY_TIMEOUT_SECONDS) as resp:  # noqa: S310
                data = resp.read(MAX_REGISTRY_BYTES + 1)
        except Exception as exc:
            raise ValueError(f"tap {name!r} registry fetch failed: {str(exc)[:200]}") from exc
        if len(data) > MAX_REGISTRY_BYTES:
            raise ValueError(f"tap {name!r} registry too large (max {MAX_REGISTRY_BYTES} bytes)")
        try:
            doc = json.loads(data.decode("utf-8"))
        except (UnicodeDecodeError, ValueError) as exc:
            raise ValueError(f"tap {name!r} registry JSON invalid: {str(exc)[:200]}") from exc
        rows = doc.get("skills") if isinstance(doc, dict) else doc
        if not isinstance(rows, list):
            raise ValueError(f"tap {name!r} registry must be a list or {{'skills': [...]}}")
        cache.parent.mkdir(parents=True, exist_ok=True)
        tmp = cache.with_suffix(".json.tmp")
        tmp.write_bytes(data)
        try:
            tmp.chmod(0o600)
        except OSError:
            pass
        tmp.replace(cache)
    try:
        doc = json.loads(cache.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    rows = doc.get("skills") if isinstance(doc, dict) else doc
    out: list[dict[str, Any]] = []
    if not isinstance(rows, list):
        return out
    for item in rows:
        if not isinstance(item, dict):
            continue
        name_value = str(item.get("name") or "").strip()
        source = str(item.get("source") or "").strip()
        if not SK.NAME_RE.match(name_value) or not source:
            continue
        if source.startswith("file://"):
            continue
        digest = str(item.get("digest") or item.get("sha256") or "").strip().lower()
        out.append(
            {
                "name": name_value,
                "description": str(item.get("description") or ""),
                "tags": [str(t) for t in item.get("tags", []) if isinstance(t, str)]
                if isinstance(item.get("tags"), list)
                else [],
                "source": source,
                "digest": digest if _SHA256_RE.fullmatch(digest) else "",
            }
        )
    return out


def _tap_root(home: Path, name: str, entry: dict[str, Any], refresh: bool) -> Path:
    kind = entry.get("type")
    if kind == "dir":
        root = Path(str(entry.get("path") or "")).expanduser()
        if not root.is_dir():
            raise ValueError(f"tap {name!r} directory not found: {root}")
        return root
    if kind == "git":
        return _sync_git_tap(home, name, entry, refresh)
    raise ValueError(f"tap {name!r} has unknown type {kind!r}")


def search_hub(
    home: Path | str,
    query: str = "",
    *,
    tap: str | None = None,
    limit: int = 50,
    refresh: bool = False,
) -> dict[str, Any]:
    home_path = Path(home).expanduser()
    taps = load_taps(home_path)
    if tap is not None and tap not in taps:
        raise ValueError(f"unknown tap: {tap}")
    selected = {tap: taps[tap]} if tap is not None else taps
    tokens = [t for t in str(query or "").lower().split() if t]
    results: list[dict[str, Any]] = []
    errors: list[dict[str, str]] = []
    for name, entry in sorted(selected.items()):
        kind = entry.get("type")
        if kind == "registry":
            try:
                rows = _load_registry(home_path, name, entry, refresh)
            except ValueError as exc:
                errors.append({"tap": name, "error": str(exc)[:300]})
                continue
            for row in rows:
                hay = " ".join([row["name"], row["description"], " ".join(row["tags"])]).lower()
                if tokens and not all(tok in hay for tok in tokens):
                    continue
                results.append(
                    {
                        "tap": name,
                        "name": row["name"],
                        "description": row["description"],
                        "tags": row["tags"],
                        "path": "",
                        "source": row["source"],
                        "type": "registry",
                        "digest": row.get("digest", ""),
                    }
                )
            continue
        try:
            root = _tap_root(home_path, name, entry, refresh)
        except ValueError as exc:
            errors.append({"tap": name, "error": str(exc)[:300]})
            continue
        for info in SK.iter_skills(root):
            hay = " ".join([info.name, info.description, " ".join(info.tags), info.body]).lower()
            if tokens and not all(tok in hay for tok in tokens):
                continue
            rel = info.root.relative_to(root).as_posix()
            if kind == "git":
                source = str(entry.get("url") or "")
                if rel and rel != ".":
                    source = f"{source}#subdir={rel}"
            else:
                source = str(info.root)
            results.append(
                {
                    "tap": name,
                    "name": info.name,
                    "description": info.description,
                    "tags": list(info.tags),
                    "path": rel,
                    "source": source,
                    "type": kind,
                }
            )
    results.sort(key=lambda r: (r["tap"], r["name"]))
    return {
        "query": str(query or ""),
        "taps": len(selected),
        "results": results[: max(0, int(limit))],
        "total": len(results),
        "errors": errors,
    }


def resolve_hub_skill(
    home: Path | str,
    identifier: str,
    *,
    tap: str | None = None,
    refresh: bool = False,
) -> dict[str, Any]:
    raw = str(identifier or "").strip()
    if not raw:
        raise ValueError("skill identifier is required")
    skill_name = raw
    tap_name = tap
    if "@" in raw and tap_name is None:
        skill_name, tap_name = raw.rsplit("@", 1)
    elif "/" in raw and tap_name is None:
        left, right = raw.split("/", 1)
        if left in load_taps(home):
            tap_name, skill_name = left, right
    hits = search_hub(home, "", tap=tap_name, limit=10_000, refresh=refresh)
    matches = [
        r
        for r in hits["results"]
        if r["name"] == skill_name or Path(str(r["path"])).name == skill_name
    ]
    if not matches:
        raise ValueError(f"skill {skill_name!r} not found in taps")
    if tap_name is None and len(matches) > 1:
        taps = ", ".join(sorted({r["tap"] for r in matches}))
        raise ValueError(f"skill {skill_name!r} is ambiguous across taps: {taps}")
    return matches[0]


def _verify_registry_digest(source: str, expected: str) -> None:
    with tempfile.TemporaryDirectory(prefix="agent3-registry-verify-") as td:
        local = SK._materialize_skill_source(source, Path(td))
        info = SK.load_skill(local)
        SK._check_tree(info.root)
        actual = SK.skill_digest(info.root)
    if actual != expected:
        raise ValueError(f"registry digest mismatch: expected {expected[:16]}… got {actual[:16]}…")


def install_from_hub(
    home: Path | str,
    identifier: str,
    dest_root: Path | str,
    *,
    force: bool = False,
    tap: str | None = None,
    refresh: bool = False,
) -> SK.InstallResult:
    found = resolve_hub_skill(home, identifier, tap=tap, refresh=refresh)
    digest = str(found.get("digest") or "")
    if digest:
        _verify_registry_digest(found["source"], digest)
    return SK.install_skill(
        found["source"],
        dest_root,
        force=force,
        origin=f"hub:{found['tap']}",
    )


def _copy_skill_tree(info: Any, dest: Path) -> None:
    stage = Path(tempfile.mkdtemp(prefix=f".{info.name}.tmp-", dir=str(dest.parent)))
    try:
        for path in sorted(info.root.rglob("*")):
            rel = path.relative_to(info.root)
            if any(part in SK.SKIP_PARTS or part.startswith(".") for part in rel.parts):
                continue
            if path.is_symlink():
                raise ValueError(f"symlink not allowed: {rel.as_posix()}")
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
        if dest.exists():
            shutil.rmtree(dest)
        os.replace(stage, dest)
        stage = None  # type: ignore[assignment]
    finally:
        if stage is not None and stage.exists():
            shutil.rmtree(stage, ignore_errors=True)


def _git_env() -> dict[str, str]:
    env = dict(os.environ)
    env["GIT_TERMINAL_PROMPT"] = "0"
    return env


def _publish_to_git_tap(
    tap_name: str, entry: dict[str, Any], info: Any, *, force: bool, push: bool
) -> dict[str, Any]:
    if not push:
        raise ValueError(
            "git tap publish requires --push (uses ambient git credentials; no token handling)"
        )
    url = str(entry.get("url") or "")
    if not url:
        raise ValueError(f"tap {tap_name!r} has no git url")
    with tempfile.TemporaryDirectory(prefix="agent3-tap-publish-") as td:
        repo = Path(td) / "repo"
        proc = subprocess.run(
            ["git", "clone", "--depth", "1", "--no-tags", "--single-branch", url, str(repo)],
            capture_output=True,
            check=False,
            text=True,
            timeout=120,
            env=_git_env(),
        )
        if proc.returncode != 0:
            raise ValueError(
                f"tap {tap_name!r} clone failed: {(proc.stderr or proc.stdout).strip()[:300]}"
            )
        existing = next((s for s in SK.iter_skills(repo) if s.name == info.name), None)
        if existing is not None:
            rel = existing.root.relative_to(repo)
        else:
            rel = Path("skills") / info.name
        dest = repo / rel
        if dest.exists() and not force:
            raise FileExistsError(
                f"skill {info.name!r} already exists in tap {tap_name!r} ({rel.as_posix()}); use --force"
            )
        dest.parent.mkdir(parents=True, exist_ok=True)
        _copy_skill_tree(info, dest)
        subprocess.run(
            ["git", "-C", str(repo), "add", "--", rel.as_posix()],
            capture_output=True,
            check=True,
            text=True,
            timeout=60,
            env=_git_env(),
        )
        status = subprocess.run(
            ["git", "-C", str(repo), "status", "--porcelain"],
            capture_output=True,
            check=True,
            text=True,
            timeout=60,
            env=_git_env(),
        )
        if not status.stdout.strip():
            return {
                "tap": tap_name,
                "name": info.name,
                "path": rel.as_posix(),
                "changed": False,
                "pushed": False,
            }
        commit = subprocess.run(
            [
                "git",
                "-C",
                str(repo),
                "-c",
                "user.name=agent3",
                "-c",
                "user.email=agent3@local",
                "commit",
                "-m",
                f"chore(skills): publish {info.name}",
            ],
            capture_output=True,
            check=False,
            text=True,
            timeout=120,
            env=_git_env(),
        )
        if commit.returncode != 0:
            raise ValueError(
                f"tap {tap_name!r} commit failed: {(commit.stderr or commit.stdout).strip()[:300]}"
            )
        pushed = subprocess.run(
            ["git", "-C", str(repo), "push", "origin", "HEAD"],
            capture_output=True,
            check=False,
            text=True,
            timeout=120,
            env=_git_env(),
        )
        if pushed.returncode != 0:
            raise ValueError(
                f"tap {tap_name!r} push failed (check git credentials): "
                f"{(pushed.stderr or pushed.stdout).strip()[:300]}"
            )
        return {
            "tap": tap_name,
            "name": info.name,
            "path": rel.as_posix(),
            "changed": True,
            "pushed": True,
        }


def publish_skill(
    home: Path | str,
    tap_name: str,
    skill_dir: Path | str,
    *,
    force: bool = False,
    push: bool = False,
) -> dict[str, Any]:
    taps = load_taps(home)
    entry = taps.get(tap_name)
    if entry is None:
        raise ValueError(f"unknown tap: {tap_name}")
    src = Path(skill_dir).expanduser()
    info = SK.load_skill(src)
    SK._check_tree(info.root)
    from . import skill_guard

    scan = skill_guard.scan_skill(info.root, source="self")
    if scan.get("verdict") == "dangerous":
        SK.append_skill_audit(
            home,
            "BLOCKED",
            info.name,
            source=str(src),
            trust_level="self",
            verdict="dangerous",
            detail="publish security scan",
        )
        raise ValueError(
            f"skill '{info.name}' blocked by publish security scan (dangerous verdict)"
        )
    if entry.get("type") == "git":
        return _publish_to_git_tap(tap_name, entry, info, force=force, push=push)
    if entry.get("type") == "registry":
        raise ValueError("registry taps are read-only; publish to a local or git tap")
    if entry.get("type") != "dir":
        raise ValueError("publish only supports local directory or git taps")
    tap_root = Path(str(entry.get("path") or "")).expanduser()
    if not tap_root.is_dir():
        raise ValueError(f"tap {tap_name!r} directory not found: {tap_root}")
    dest = tap_root / info.name
    if dest.exists() and not force:
        raise FileExistsError(
            f"skill {info.name!r} already exists in tap {tap_name!r} (use --force)"
        )
    _copy_skill_tree(info, dest)
    SK.append_skill_audit(
        home,
        "PUBLISH",
        info.name,
        source=str(src),
        trust_level="self",
        verdict=str(scan.get("verdict") or ""),
        detail=f"tap={tap_name}",
    )
    return {
        "tap": tap_name,
        "name": info.name,
        "path": str(dest),
        "files": sorted(p.relative_to(dest).as_posix() for p in dest.rglob("*") if p.is_file()),
        "changed": True,
        "pushed": False,
    }


__all__ = [
    "TAPS_FILE",
    "add_tap",
    "install_from_hub",
    "list_taps",
    "load_taps",
    "publish_skill",
    "remove_tap",
    "resolve_hub_skill",
    "save_taps",
    "search_hub",
]
