"""Dependency vulnerability scan via OSV (online batch query + local cache/offline).

Only the package name + version are sent to ``api.osv.dev`` (no source code, no
credentials).  Results are cached in ``~/.agent3/cache/osv.json`` so repeat scans and
``--offline`` runs work without network.  In offline mode, packages missing from the
cache are reported as **unscanned** (never silently treated as clean).
"""

from __future__ import annotations

import importlib.metadata
import json
import os
import re
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from ..infra import config, store

OSV_BASE = "https://api.osv.dev"
CACHE_VERSION = 1
SEVERITY_ORDER = {"critical": 4, "high": 3, "medium": 2, "low": 1, "unknown": 0}
_SEV_MAP = {
    "CRITICAL": "critical",
    "HIGH": "high",
    "MODERATE": "medium",
    "MEDIUM": "medium",
    "LOW": "low",
}
SEP_RE = re.compile(r"[-_.]+")


@dataclass(frozen=True)
class Package:
    name: str
    version: str

    @property
    def key(self) -> str:
        return f"{normalize_name(self.name)}=={self.version.strip()}"


@dataclass
class Finding:
    package: str
    version: str
    vuln_id: str
    summary: str = ""
    severity: str = "unknown"
    aliases: tuple[str, ...] = ()
    fixed: tuple[str, ...] = ()


@dataclass
class ScanReport:
    packages: list[Package] = field(default_factory=list)
    scanned: list[str] = field(default_factory=list)
    unscanned: list[Package] = field(default_factory=list)
    findings: list[Finding] = field(default_factory=list)
    cache_path: str = ""
    cache_used: bool = False
    network_requests: int = 0


def normalize_name(name: str) -> str:
    return SEP_RE.sub("-", str(name or "").strip().lower())


def osv_base_url() -> str:
    return (os.environ.get("AGENT3_OSV_BASE_URL") or OSV_BASE).strip().rstrip("/")


def default_cache_path() -> Path:
    raw = config.env("AGENT3_OSV_CACHE")
    return Path(raw).expanduser() if raw else config.agent3_home() / "cache" / "osv.json"


def installed_packages() -> list[Package]:
    out: list[Package] = []
    for dist in importlib.metadata.distributions():
        try:
            name = dist.metadata.get("Name") or ""
            version = dist.version or ""
        except Exception:  # noqa: S112  (broken dist metadata: skip it)
            continue
        if name and version:
            out.append(Package(str(name), str(version)))
    out.sort(key=lambda p: normalize_name(p.name))
    return out


_REQ_RE = re.compile(r"^\s*([A-Za-z0-9._-]+)(?:\[[^\]]*\])?\s*==\s*([^\s;#,]+)")


def parse_requirements(path: Path | str) -> tuple[list[Package], list[str]]:
    """Parse pinned ``name==version`` lines; returns ``(packages, warnings)``."""
    p = Path(path).expanduser()
    packages: list[Package] = []
    warnings: list[str] = []
    seen: set[str] = set()
    for i, raw in enumerate(p.read_text(encoding="utf-8", errors="replace").splitlines(), 1):
        line = raw.split("#", 1)[0].strip()
        if not line or line.startswith(("-", "git+", "http:", "https:", "file:")):
            continue
        m = _REQ_RE.match(line)
        if not m:
            warnings.append(f"{p}:{i}: skipped unpinned/unparseable requirement: {line[:80]}")
            continue
        pkg = Package(m.group(1), m.group(2))
        if pkg.key in seen:
            continue
        seen.add(pkg.key)
        packages.append(pkg)
    return packages, warnings


def load_cache(path: Path | str) -> dict[str, Any]:
    p = Path(path)
    empty = {"version": CACHE_VERSION, "queries": {}, "details": {}}
    if not p.is_file():
        return empty
    try:
        raw = json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        return empty
    if not isinstance(raw, dict):
        return empty
    raw.setdefault("queries", {})
    raw.setdefault("details", {})
    raw["version"] = CACHE_VERSION
    if not isinstance(raw["queries"], dict):
        raw["queries"] = {}
    if not isinstance(raw["details"], dict):
        raw["details"] = {}
    return raw


def save_cache(path: Path | str, data: dict[str, Any]) -> None:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    data["version"] = CACHE_VERSION
    data["updated_at"] = round(time.time(), 3)
    store.atomic_write_text(p, json.dumps(data, ensure_ascii=False, sort_keys=True))
    try:
        os.chmod(p, 0o600)
    except OSError:
        pass


def _severity(vuln: dict[str, Any]) -> str:
    ds = vuln.get("database_specific") if isinstance(vuln.get("database_specific"), dict) else {}
    raw = str((ds or {}).get("severity") or "").strip().upper()
    if raw in _SEV_MAP:
        return _SEV_MAP[raw]
    for item in vuln.get("severity") or []:
        if isinstance(item, dict):
            score = str(item.get("score") or "")  # CVSS vector: not scored here
            if score and ":" in score:
                pass
    return "unknown"


def _detail_summary(vuln: dict[str, Any]) -> dict[str, Any]:
    fixed: dict[str, list[str]] = {}
    for aff in vuln.get("affected") or []:
        if not isinstance(aff, dict):
            continue
        pkg = aff.get("package") if isinstance(aff.get("package"), dict) else {}
        name = normalize_name(str((pkg or {}).get("name") or ""))
        if not name:
            continue
        versions = fixed.setdefault(name, [])
        for rng in aff.get("ranges") or []:
            if not isinstance(rng, dict):
                continue
            for ev in rng.get("events") or []:
                if isinstance(ev, dict) and ev.get("fixed"):
                    v = str(ev["fixed"])
                    if v not in versions:
                        versions.append(v)
    return {
        "id": str(vuln.get("id") or ""),
        "summary": str(vuln.get("summary") or vuln.get("details") or "")[:500],
        "severity": _severity(vuln),
        "aliases": [str(a) for a in vuln.get("aliases") or []],
        "fixed": fixed,
    }


def scan_packages(
    packages: list[Package],
    *,
    offline: bool = False,
    refresh: bool = False,
    cache_path: Path | str | None = None,
    base_url: str | None = None,
    client: Any | None = None,
) -> ScanReport:
    """Query OSV for ``packages`` (chunked querybatch + vuln detail fetch, cached)."""
    cache_file = Path(cache_path) if cache_path else default_cache_path()
    cache = load_cache(cache_file)
    queries: dict[str, Any] = cache["queries"]
    details: dict[str, Any] = cache["details"]
    report = ScanReport(packages=list(packages), cache_path=str(cache_file))

    pending: list[Package] = []
    vuln_ids: set[str] = set()
    scanned_ids: dict[str, list[str]] = {}
    for pkg in packages:
        key = pkg.key
        cached = queries.get(key)
        if cached is not None and not refresh:
            ids = [str(v) for v in cached.get("vulns") or []]
            scanned_ids[key] = ids
            report.scanned.append(key)
            report.cache_used = True
            vuln_ids.update(ids)
            continue
        if offline:
            report.unscanned.append(pkg)
            continue
        pending.append(pkg)

    base = (base_url or osv_base_url()).rstrip("/")
    own_client = client is None and pending
    if pending:
        if own_client:
            import httpx

            cli = httpx.Client(timeout=30.0)
        else:
            assert client is not None  # own_client is False only when a client was given
            cli = client
        try:
            for start in range(0, len(pending), 500):
                chunk = pending[start : start + 500]
                body = {
                    "queries": [
                        {
                            "package": {"name": p.name, "ecosystem": "PyPI"},
                            "version": p.version,
                        }
                        for p in chunk
                    ]
                }
                resp = cli.post(f"{base}/v1/querybatch", json=body)
                report.network_requests += 1
                resp.raise_for_status()
                results = resp.json().get("results") or []
                now = round(time.time(), 3)
                for pkg, result in zip(chunk, results, strict=False):
                    ids = [
                        str(v.get("id"))
                        for v in (result or {}).get("vulns") or []
                        if isinstance(v, dict) and v.get("id")
                    ]
                    queries[pkg.key] = {"vulns": ids, "ts": now}
                    scanned_ids[pkg.key] = ids
                    report.scanned.append(pkg.key)
                    vuln_ids.update(ids)
            for vid in sorted(v for v in vuln_ids if v not in details):
                resp = cli.get(f"{base}/v1/vulns/{vid}")
                report.network_requests += 1
                if resp.status_code == 404:
                    details[vid] = {
                        "id": vid,
                        "summary": "",
                        "severity": "unknown",
                        "aliases": [],
                        "fixed": {},
                    }
                    continue
                resp.raise_for_status()
                details[vid] = _detail_summary(resp.json())
            save_cache(cache_file, cache)
        finally:
            if own_client:
                cli.close()

    for pkg in packages:
        key = pkg.key
        for vid in scanned_ids.get(key, []):
            det = details.get(vid) or {
                "id": vid,
                "summary": "",
                "severity": "unknown",
                "aliases": [],
                "fixed": {},
            }
            fixed = tuple((det.get("fixed") or {}).get(normalize_name(pkg.name)) or ())
            report.findings.append(
                Finding(
                    package=normalize_name(pkg.name),
                    version=pkg.version,
                    vuln_id=vid,
                    summary=str(det.get("summary") or ""),
                    severity=str(det.get("severity") or "unknown"),
                    aliases=tuple(str(a) for a in det.get("aliases") or []),
                    fixed=fixed,
                )
            )
    report.findings.sort(key=lambda f: (-SEVERITY_ORDER.get(f.severity, 0), f.package, f.vuln_id))
    return report


def meets_fail_threshold(severity: str, threshold: str) -> bool:
    threshold = (threshold or "any").lower()
    if threshold == "none":
        return False
    if threshold == "any":
        return True
    return SEVERITY_ORDER.get(severity, 0) >= SEVERITY_ORDER.get(threshold, 0)


__all__ = [
    "Finding",
    "Package",
    "ScanReport",
    "default_cache_path",
    "installed_packages",
    "load_cache",
    "meets_fail_threshold",
    "normalize_name",
    "osv_base_url",
    "parse_requirements",
    "save_cache",
    "scan_packages",
]
