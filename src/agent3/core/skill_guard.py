"""Static safety scan for mounted/project skills.

Hermes-compatible verdict contract (vendored ``skills_guard`` v19 rules):
- ``dangerous`` (a critical finding / structure failure / scanner error) -> quarantined;
- ``caution`` (a high finding) -> loads, but stays visible to the user;
- ``safe`` -> no high/critical findings.

The scanner is read-only and cached by content hash under the caller-provided cache
directory (never inside a repository).  Any scanner exception is reported as
``dangerous`` so the caller fails closed.
"""

from __future__ import annotations

import hashlib
import json
import os
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from ..vendor import hermes_guard as _guard

SCANNER_VERSION = _guard.SCANNER_VERSION
_PROJECT_SCAN_SOURCE = "project-local"


def content_hash(skill_dir: Path) -> str:
    """Deterministic hash of the skill tree's relative paths and bytes (symlink targets included)."""
    h = hashlib.sha256()
    for path in sorted(skill_dir.rglob("*")):
        rel = path.relative_to(skill_dir)
        if path.is_symlink():
            h.update(rel.as_posix().encode("utf-8", "replace"))
            h.update(b"\0symlink\0")
            try:
                h.update(os.readlink(path).encode("utf-8", "replace"))
            except OSError:
                h.update(b"?")
            h.update(b"\0")
            continue
        if not path.is_file():
            continue
        h.update(rel.as_posix().encode("utf-8", "replace"))
        h.update(b"\0")
        h.update(path.read_bytes())
        h.update(b"\0")
    return h.hexdigest()


def _dangerous_result(directory: Path, pattern_id: str, description: str) -> dict[str, Any]:
    return {
        "name": directory.name,
        "source": "",
        "trust_level": "unknown",
        "verdict": "dangerous",
        "findings": [
            {
                "pattern_id": pattern_id,
                "severity": "critical",
                "file": "",
                "line": 0,
                "description": description,
            }
        ],
        "content_hash": "",
        "scanner": SCANNER_VERSION,
        "scanned_at": datetime.now(UTC).isoformat(),
    }


def scan_skill(
    skill_dir: Path | str,
    *,
    source: str = _PROJECT_SCAN_SOURCE,
    trust_level: str | None = None,
) -> dict[str, Any]:
    """Scan one skill tree with the vendored Hermes skills_guard rules."""
    directory = Path(skill_dir).expanduser()
    try:
        digest = content_hash(directory)
        result = _guard.scan_skill(directory, source=source, trust_level=trust_level)
        findings = [
            {
                "pattern_id": f.pattern_id,
                "severity": f.severity,
                "file": f.file,
                "line": f.line,
                "description": f.description,
            }
            for f in result.findings
        ]
        return {
            "name": result.skill_name or directory.name,
            "source": result.source,
            "trust_level": result.trust_level,
            "verdict": result.verdict,
            "findings": findings,
            "content_hash": digest,
            "scanner": SCANNER_VERSION,
            "scanned_at": result.scanned_at or datetime.now(UTC).isoformat(),
        }
    except Exception as exc:
        return _dangerous_result(directory, "scan_error", f"scan failed closed: {exc}")


def scan_skill_cached(
    skill_dir: Path | str,
    cache_dir: Path | str,
    *,
    source: str = _PROJECT_SCAN_SOURCE,
    trust_level: str | None = None,
) -> dict[str, Any]:
    """Content-hash cached scan; cache lives under AGENT3_HOME, fail-closed on any error."""
    directory = Path(skill_dir).expanduser()
    cache = Path(cache_dir).expanduser()
    try:
        digest = content_hash(directory)
        cache.mkdir(parents=True, exist_ok=True)
        source_key = hashlib.sha256(f"{source}|{trust_level or ''}".encode()).hexdigest()[:12]
        cache_file = cache / f"{digest}-{source_key}.json"
        if cache_file.is_file():
            try:
                cached = json.loads(cache_file.read_text(encoding="utf-8"))
                if (
                    isinstance(cached, dict)
                    and cached.get("scanner") == SCANNER_VERSION
                    and cached.get("content_hash") == digest
                    and cached.get("source") == source
                    and (trust_level is None or cached.get("trust_level") == trust_level)
                    and cached.get("verdict") in {"safe", "caution", "dangerous"}
                ):
                    return cached
            except (OSError, ValueError):
                pass
        result = scan_skill(directory, source=source, trust_level=trust_level)
        tmp = cache_file.with_suffix(".tmp")
        tmp.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
        try:
            tmp.chmod(0o600)
        except OSError:
            pass
        tmp.replace(cache_file)
        return result
    except Exception as exc:
        return _dangerous_result(directory, "scan_error", f"scan failed closed: {exc}")


def finding_keys(findings: list[dict[str, Any]], content: str) -> list[tuple[str, str, str, str]]:
    """Stable identity of a finding independent of its line number.

    Matches Hermes ``skill_manager_scan._finding_keys``: file + pattern +
    severity + hash of the stripped source line (so moving a line does not
    count as a new finding).
    """
    lines = content.splitlines()
    keys: list[tuple[str, str, str, str]] = []
    for finding in findings:
        line = int(finding.get("line") or 0)
        if 0 < line <= len(lines):
            text = lines[line - 1].strip()
        else:
            text = str(finding.get("description") or finding.get("match") or "")
        keys.append(
            (
                str(finding.get("file") or ""),
                str(finding.get("pattern_id") or ""),
                str(finding.get("severity") or ""),
                hashlib.sha256(text.encode("utf-8")).hexdigest(),
            )
        )
    return keys


def introduced_findings(
    before_scan: dict[str, Any] | None,
    after_scan: dict[str, Any],
    before_content: str,
    after_content: str,
) -> list[dict[str, Any]]:
    """Findings present after a write that were not present before it."""
    baseline = Counter(finding_keys((before_scan or {}).get("findings") or [], before_content))
    after = after_scan.get("findings") or []
    new: list[dict[str, Any]] = []
    for finding, key in zip(after, finding_keys(after, after_content), strict=True):
        if baseline[key] > 0:
            baseline[key] -= 1
        else:
            new.append(finding)
    return new


def install_allowed(
    result: dict[str, Any], *, trust_level: str = "community", force: bool = False
) -> tuple[bool, str]:
    """Apply the vendored Hermes INSTALL_POLICY to a wrapper scan result.

    ``force`` may override a caution block for community/trusted sources, but
    never a dangerous verdict on those sources.
    """
    verdict = str(result.get("verdict") or "dangerous")
    trust = trust_level if trust_level in _guard.INSTALL_POLICY else "community"
    decision = _guard.INSTALL_POLICY[trust][_guard.VERDICT_INDEX.get(verdict, 2)]
    if decision == "allow":
        return True, f"Allowed ({trust} source, {verdict} verdict)"
    hard_block = verdict == "dangerous" and trust in {"community", "trusted"}
    if force and not hard_block:
        return True, f"Force-installed despite {verdict} verdict"
    if decision == "ask":
        return False, f"Requires confirmation ({trust} source + {verdict} verdict); use --force"
    return False, (
        f"Blocked ({trust} source + {verdict} verdict); --force does not override dangerous"
        if hard_block
        else f"Blocked ({trust} source + {verdict} verdict); use --force to override"
    )


def scan_skill_content(name: str, content: str, *, source: str = "agent-created") -> dict[str, Any]:
    """Scan in-memory SKILL.md content via a throwaway directory (agent-created guard)."""
    import tempfile

    with tempfile.TemporaryDirectory(prefix="agent3-skill-scan-") as td:
        directory = Path(td) / name
        directory.mkdir(parents=True, exist_ok=True)
        (directory / "SKILL.md").write_text(content, encoding="utf-8")
        result = scan_skill(directory, source=source)
        result["name"] = name
        return result


__all__ = [
    "SCANNER_VERSION",
    "content_hash",
    "finding_keys",
    "install_allowed",
    "introduced_findings",
    "scan_skill",
    "scan_skill_cached",
    "scan_skill_content",
]
