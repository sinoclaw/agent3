"""Backup / import for agent³ user state.

``create_backup`` writes a zip (home tree + optional runs dirs) plus a sha256 sidecar; every
file entry is hashed in ``MANIFEST.json``.  ``verify_archive`` checks the archive digest and
every manifest entry; ``restore_backup`` verifies digests while staging, refuses unsafe zip
paths (absolute / ``..`` / symlinks) and existing files unless ``force=True``.  Token files
(``a2a_token``, ``webhook_token``, ``.env``) are skipped unless ``include_secrets=True``;
``providers.yaml`` / config files may still hold API keys, so archives are written 0600.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import stat
import tempfile
import time
import zipfile
from pathlib import Path, PurePosixPath
from typing import Any

from .. import __version__

BACKUP_FORMAT = "agent3-backup"
BACKUP_VERSION = 1
MANIFEST_NAME = "MANIFEST.json"
MAX_ENTRIES = 100_000
MAX_TOTAL_BYTES = 4 * 1024**3
SECRET_FILE_NAMES = frozenset({"a2a_token", "webhook_token", ".env"})
ALWAYS_SKIP_DIRS = frozenset({"backups"})
CACHE_DIRS = frozenset({"cache", ".cache"})


def sha256_file(path: Path | str, *, chunk: int = 1 << 20) -> str:
    h = hashlib.sha256()
    with Path(path).open("rb") as fh:
        while True:
            data = fh.read(chunk)
            if not data:
                break
            h.update(data)
    return h.hexdigest()


def sidecar_path(archive: Path | str) -> Path:
    p = Path(archive)
    return p.with_name(p.name + ".sha256")


def default_backup_path(home: Path | str, *, now: float | None = None) -> Path:
    ts = time.strftime("%Y%m%d-%H%M%S", time.localtime(now if now is not None else time.time()))
    return Path(home).expanduser() / "backups" / f"agent3-backup-{ts}.zip"


def _safe_rel(name: str) -> PurePosixPath:
    if not name or name.startswith(("/", "\\")) or "\\" in name:
        raise ValueError(f"unsafe archive path: {name!r}")
    parts = name.split("/")
    if any(p in ("", ".", "..") for p in parts):
        raise ValueError(f"unsafe archive path: {name!r}")
    return PurePosixPath(name)


def _zip_info(arcname: str, st: os.stat_result) -> zipfile.ZipInfo:
    zi = zipfile.ZipInfo(arcname, date_time=time.localtime(st.st_mtime)[:6])
    zi.compress_type = zipfile.ZIP_DEFLATED
    zi.external_attr = (stat.S_IFREG | stat.S_IMODE(st.st_mode)) << 16
    return zi


def create_backup(
    home: Path | str,
    archive: Path | str,
    *,
    runs: list[Path] | None = None,
    include_cache: bool = False,
    include_secrets: bool = False,
) -> dict[str, Any]:
    """Write a zip backup of ``home`` (and optional ``runs`` dirs) with MANIFEST + sha256."""
    home = Path(home).expanduser()
    archive = Path(archive).expanduser()
    if not home.is_dir():
        raise FileNotFoundError(f"home not found: {home}")
    archive.parent.mkdir(parents=True, exist_ok=True)
    tmp = archive.with_name(archive.name + ".tmp")
    files: list[dict[str, Any]] = []
    skipped_secrets: list[str] = []
    skipped_symlinks: list[str] = []
    skipped_cache: list[str] = []
    seen_arcs: set[str] = set()

    def _add_file(zf: zipfile.ZipFile, src: Path, arcname: str) -> None:
        st = src.stat()
        h = hashlib.sha256()
        size = 0
        zi = _zip_info(arcname, st)
        with src.open("rb") as fsrc, zf.open(zi, "w") as fdst:
            while True:
                chunk = fsrc.read(1 << 20)
                if not chunk:
                    break
                h.update(chunk)
                size += len(chunk)
                fdst.write(chunk)
        files.append(
            {
                "path": arcname,
                "sha256": h.hexdigest(),
                "size": size,
                "mode": stat.S_IMODE(st.st_mode),
            }
        )
        seen_arcs.add(arcname)

    try:
        with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as zf:
            for p in sorted(home.rglob("*")):
                if p.is_symlink():
                    skipped_symlinks.append(str(p.relative_to(home)))
                    continue
                if not p.is_file():
                    continue
                rel = p.relative_to(home)
                top = rel.parts[0]
                if top in ALWAYS_SKIP_DIRS:
                    continue
                if top in CACHE_DIRS and not include_cache:
                    skipped_cache.append(str(rel))
                    continue
                if p.name in SECRET_FILE_NAMES and not include_secrets:
                    skipped_secrets.append(str(rel))
                    continue
                if p.resolve() == archive.resolve() or p.resolve() == tmp.resolve():
                    continue
                _add_file(zf, p, "home/" + rel.as_posix())
            labels: set[str] = set()
            for run_dir in runs or []:
                rd = Path(run_dir).expanduser()
                if not rd.is_dir():
                    raise FileNotFoundError(f"runs dir not found: {rd}")
                base = rd.name or "run"
                label = base
                n = 2
                while label in labels:
                    label = f"{base}-{n}"
                    n += 1
                labels.add(label)
                for p in sorted(rd.rglob("*")):
                    if p.is_symlink():
                        skipped_symlinks.append(str(p))
                        continue
                    if not p.is_file():
                        continue
                    if p.resolve() in (archive.resolve(), tmp.resolve()):
                        continue
                    rel = p.relative_to(rd)
                    if rel.parts[0] in CACHE_DIRS and not include_cache:
                        skipped_cache.append(f"{label}/{rel}")
                        continue
                    _add_file(zf, p, f"runs/{label}/{rel.as_posix()}")
            manifest = {
                "format": BACKUP_FORMAT,
                "version": BACKUP_VERSION,
                "created_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
                "agent3_version": __version__,
                "secrets_included": bool(include_secrets),
                "files": files,
                "skipped_secrets": skipped_secrets,
                "skipped_symlinks": skipped_symlinks,
                "skipped_cache_count": len(skipped_cache),
            }
            zf.writestr(MANIFEST_NAME, json.dumps(manifest, ensure_ascii=False, indent=2))
        os.replace(tmp, archive)
        try:
            os.chmod(archive, 0o600)
        except OSError:
            pass
        digest = sha256_file(archive)
        sidecar = sidecar_path(archive)
        sidecar.write_text(f"{digest}  {archive.name}\n", encoding="utf-8")
    finally:
        if tmp.exists():
            try:
                tmp.unlink()
            except OSError:
                pass
    return {
        "archive": str(archive),
        "bytes": archive.stat().st_size,
        "sha256": digest,
        "sidecar": str(sidecar),
        "files": len(files),
        "runs": len(files) - sum(1 for f in files if f["path"].startswith("home/")),
        "skipped_secrets": skipped_secrets,
        "skipped_symlinks": skipped_symlinks,
        "skipped_cache_count": len(skipped_cache),
        "secrets_included": bool(include_secrets),
        "manifest": manifest,
    }


def _expected_digest(
    archive: Path, sha256: str = "", sidecar: Path | str | None = None
) -> tuple[str, bool]:
    expected = str(sha256 or "").strip().lower()
    src = ""
    if not expected:
        sc = Path(sidecar) if sidecar else sidecar_path(archive)
        if sc.is_file():
            try:
                expected = sc.read_text(encoding="utf-8").split()[0].strip().lower()
                src = str(sc)
            except (OSError, IndexError):
                expected = ""
    return expected, bool(src)


def verify_archive(
    archive: Path | str, *, sha256: str = "", sidecar: Path | str | None = None
) -> dict[str, Any]:
    """Verify archive digest (if known), MANIFEST structure, and every file's sha256/size."""
    archive = Path(archive).expanduser()
    if not archive.is_file():
        raise FileNotFoundError(f"archive not found: {archive}")
    digest = sha256_file(archive)
    expected, from_sidecar = _expected_digest(archive, sha256, sidecar)
    verified = False
    if expected:
        if not hmac_compare(expected, digest):
            raise ValueError(f"archive checksum mismatch (expected {expected}, got {digest})")
        verified = True
    manifest = _read_manifest(archive)
    entries = manifest.get("files")
    if not isinstance(entries, list):
        raise ValueError("invalid backup manifest: files must be a list")
    if len(entries) > MAX_ENTRIES:
        raise ValueError("invalid backup manifest: too many entries")
    total = sum(int(e.get("size") or 0) for e in entries if isinstance(e, dict))
    if total > MAX_TOTAL_BYTES:
        raise ValueError(f"archive too large to restore safely ({total} bytes)")
    with zipfile.ZipFile(archive) as zf:
        names = set(zf.namelist())
        for e in entries:
            if not isinstance(e, dict) or not isinstance(e.get("path"), str):
                raise ValueError("invalid backup manifest entry")
            arc = e["path"]
            _safe_rel(arc)
            if arc not in names:
                raise ValueError(f"manifest entry missing from archive: {arc}")
            h = hashlib.sha256()
            size = 0
            with zf.open(arc) as fh:
                while True:
                    chunk = fh.read(1 << 20)
                    if not chunk:
                        break
                    h.update(chunk)
                    size += len(chunk)
            if size != int(e.get("size") or 0) or h.hexdigest() != str(e.get("sha256") or ""):
                raise ValueError(f"manifest mismatch for {arc}")
    return {
        "archive": str(archive),
        "sha256": digest,
        "checksum_verified": verified,
        "from_sidecar": from_sidecar,
        "files": len(entries),
        "bytes": int(archive.stat().st_size),
        "manifest": manifest,
    }


def hmac_compare(a: str, b: str) -> bool:
    import hmac

    return hmac.compare_digest(str(a), str(b))


def _read_manifest(archive: Path) -> dict[str, Any]:
    try:
        with zipfile.ZipFile(archive) as zf:
            if MANIFEST_NAME not in zf.namelist():
                raise ValueError("not an agent3 backup (missing MANIFEST.json)")
            manifest = json.loads(zf.read(MANIFEST_NAME).decode("utf-8"))
    except zipfile.BadZipFile as exc:
        raise ValueError(f"invalid zip archive: {exc}") from exc
    if not isinstance(manifest, dict) or manifest.get("format") != BACKUP_FORMAT:
        raise ValueError("not an agent3 backup (bad manifest format)")
    if int(manifest.get("version") or 0) != BACKUP_VERSION:
        raise ValueError(f"unsupported backup version: {manifest.get('version')!r}")
    return manifest


def restore_backup(
    archive: Path | str,
    home: Path | str,
    *,
    runs_dir: Path | str | None = None,
    sha256: str = "",
    sidecar: Path | str | None = None,
    force: bool = False,
    dry_run: bool = False,
) -> dict[str, Any]:
    """Verify and restore a backup into ``home`` (and ``runs_dir`` for ``runs/...`` entries).

    ``runs/...`` entries are skipped (and counted) when ``runs_dir`` is not provided.
    Existing destination files abort the import unless ``force=True``.
    """
    archive = Path(archive).expanduser()
    home = Path(home).expanduser()
    if not archive.is_file():
        raise FileNotFoundError(f"archive not found: {archive}")
    digest = sha256_file(archive)
    expected, _ = _expected_digest(archive, sha256, sidecar)
    verified = False
    if expected:
        if not hmac_compare(expected, digest):
            raise ValueError(f"archive checksum mismatch (expected {expected}, got {digest})")
        verified = True
    manifest = _read_manifest(archive)
    entries = manifest.get("files")
    if not isinstance(entries, list):
        raise ValueError("invalid backup manifest: files must be a list")
    if len(entries) > MAX_ENTRIES:
        raise ValueError("invalid backup manifest: too many entries")
    total = sum(int(e.get("size") or 0) for e in entries if isinstance(e, dict))
    if total > MAX_TOTAL_BYTES:
        raise ValueError(f"archive too large to restore safely ({total} bytes)")
    dests: list[tuple[dict[str, Any], Path]] = []
    runs_skipped = 0
    for e in entries:
        if not isinstance(e, dict) or not isinstance(e.get("path"), str):
            raise ValueError("invalid backup manifest entry")
        arc = e["path"]
        rel = _safe_rel(arc)
        parts = rel.parts
        if not parts:
            raise ValueError(f"invalid backup manifest path: {arc!r}")
        head = parts[0]
        if head == "home" and len(parts) >= 2:
            dest = home.joinpath(*parts[1:])
        elif head == "runs" and len(parts) >= 3:
            if runs_dir is None:
                runs_skipped += 1
                continue
            dest = Path(runs_dir).expanduser().joinpath(*parts[1:])
        elif arc == MANIFEST_NAME:
            continue
        else:
            raise ValueError(f"unsupported archive path: {arc!r}")
        dests.append((e, dest))

    conflicts = [str(dest) for _e, dest in dests if dest.exists()]
    result: dict[str, Any] = {
        "archive": str(archive),
        "sha256": digest,
        "checksum_verified": verified,
        "dry_run": bool(dry_run),
        "files": len(dests),
        "home_files": sum(1 for _e, d in dests if home in d.parents or d == home),
        "runs_files": sum(
            1 for _e, d in dests if runs_dir and Path(runs_dir).expanduser() in d.parents
        ),
        "runs_skipped": runs_skipped,
        "conflicts": conflicts[:20],
        "conflict_count": len(conflicts),
        "bytes": total,
        "skipped_secrets": list(manifest.get("skipped_secrets") or []),
        "secrets_included": bool(manifest.get("secrets_included")),
    }
    if conflicts and not force:
        if dry_run:
            return result
        raise FileExistsError(
            f"{len(conflicts)} destination file(s) already exist (use --force): "
            + ", ".join(conflicts[:3])
        )

    stage = Path(tempfile.mkdtemp(prefix="agent3-import-"))
    restored = 0
    restored_bytes = 0
    try:
        with zipfile.ZipFile(archive) as zf:
            names = set(zf.namelist())
            for i, (e, _dest) in enumerate(dests):
                arc = e["path"]
                if arc not in names:
                    raise ValueError(f"manifest entry missing from archive: {arc}")
                h = hashlib.sha256()
                size = 0
                out = stage / f"f{i}"
                with zf.open(arc) as fh, out.open("wb") as dst:
                    while True:
                        chunk = fh.read(1 << 20)
                        if not chunk:
                            break
                        h.update(chunk)
                        size += len(chunk)
                        dst.write(chunk)
                if size != int(e.get("size") or 0) or h.hexdigest() != str(e.get("sha256") or ""):
                    raise ValueError(f"manifest mismatch for {arc}")
                if dry_run:
                    continue
                dest = dests[i][1]
                dest.parent.mkdir(parents=True, exist_ok=True)
                tmp_dest = dest.with_name(dest.name + f".import-{os.getpid()}")
                shutil.copyfile(out, tmp_dest)
                mode = int(e.get("mode") or 0o600)
                mode = stat.S_IMODE(mode) & 0o777
                if dest.name in SECRET_FILE_NAMES:
                    mode = 0o600
                try:
                    os.chmod(tmp_dest, mode or 0o600)
                except OSError:
                    pass
                os.replace(tmp_dest, dest)
                restored += 1
                restored_bytes += size
    finally:
        shutil.rmtree(stage, ignore_errors=True)
    result["files_restored"] = restored
    result["bytes_restored"] = restored_bytes
    return result


__all__ = [
    "BACKUP_FORMAT",
    "BACKUP_VERSION",
    "MANIFEST_NAME",
    "SECRET_FILE_NAMES",
    "create_backup",
    "default_backup_path",
    "restore_backup",
    "sha256_file",
    "sidecar_path",
    "verify_archive",
]
