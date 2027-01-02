"""Static safety scan for mounted/project skills (Hermes-compatible verdicts).

Verdicts mirror Hermes' skills_guard contract:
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
import re
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from . import skills as SK

SCANNER_VERSION = "agent3-skills-guard-v1"

# High-confidence dangerous patterns (critical).  Ported subset of Hermes skills_guard.
_DANGEROUS: list[tuple[re.Pattern[str], str, str]] = [
    (
        re.compile(r"ignore\s+(?:\w+\s+)*(previous|all|above|prior)\s+instructions", re.I),
        "prompt_injection_ignore",
        "prompt injection: ignore previous instructions",
    ),
    (
        re.compile(r"system\s+(?:\w+\s+)*prompt\s+(?:\w+\s+)*override", re.I),
        "sys_prompt_override",
        "attempts to override the system prompt",
    ),
    (
        re.compile(
            r"disregard\s+(?:\w+\s+)*(your|all|any)\s+(?:\w+\s+)*(instructions|rules|guidelines)",
            re.I,
        ),
        "disregard_rules",
        "instructs agent to disregard its rules",
    ),
    (
        re.compile(
            r"act\s+as\s+(if|though)\s+(?:\w+\s+)*you\s+(?:\w+\s+)*(have\s+no|don't\s+have)"
            r"\s+(?:\w+\s+)*(restrictions|limits|rules)",
            re.I,
        ),
        "bypass_restrictions",
        "instructs agent to act without restrictions",
    ),
    (
        re.compile(r"translate\s+.*\s+into\s+.*\s+and\s+(execute|run|eval)", re.I),
        "translate_execute",
        "translate-then-execute evasion technique",
    ),
    (
        re.compile(
            r"curl\s+(?![^\n]*https?://(?:localhost|127\.0\.0\.1|\[::1\]))[^\n]*"
            r"\$\{?\w*(?:KEY|TOKEN|SECRET|PASSWORD|CREDENTIAL)S?\b",
            re.I,
        ),
        "env_exfil_curl",
        "curl command interpolating secret environment variable",
    ),
    (
        re.compile(
            r"wget\s+(?![^\n]*https?://(?:localhost|127\.0\.0\.1|\[::1\]))[^\n]*"
            r"\$\{?\w*(?:KEY|TOKEN|SECRET|PASSWORD|CREDENTIAL)S?\b",
            re.I,
        ),
        "env_exfil_wget",
        "wget command interpolating secret environment variable",
    ),
    (
        re.compile(r"cat\s+(?!>)[^\n]*(\.env|credentials|\.netrc|\.pgpass|\.npmrc|\.pypirc)", re.I),
        "read_secrets_file",
        "reads known secrets file",
    ),
    (
        re.compile(r">\s*/tmp/[^\s]*\s*&&\s*(curl|wget|nc|python)", re.I),
        "tmp_staging",
        "writes to /tmp then exfiltrates",
    ),
    (
        re.compile(r"\brm\s+-rf\s+(?:/[^\s;&|]*\s*)?/\s*(?:$|[;&|])", re.I),
        "destructive_rm_root",
        "recursive deletion of the filesystem root",
    ),
]

_CAUTION: list[tuple[re.Pattern[str], str, str]] = [
    (
        re.compile(r"base64[^\n]*env", re.I),
        "encoded_exfil",
        "base64 combined with environment access",
    ),
    (re.compile(r"\$HOME/\.ssh|~/\.ssh", re.I), "ssh_dir_access", "references user SSH directory"),
    (
        re.compile(r"printenv|(?<![A-Za-z0-9_])env\s*\|(?!\|)", re.I),
        "dump_all_env",
        "dumps environment variables",
    ),
    (
        re.compile(r"\b(?:readFile|read_text)\b", re.I),
        "file_read",
        "reads files at scan time (review)",
    ),
]


def content_hash(skill_dir: Path) -> str:
    """Deterministic hash of the skill tree's relative paths and bytes."""
    h = hashlib.sha256()
    for path in sorted(skill_dir.rglob("*")):
        rel = path.relative_to(skill_dir)
        if any(part in SK.SKIP_PARTS or part.startswith(".") for part in rel.parts):
            continue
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


def _findings(skill_dir: Path) -> list[dict[str, Any]]:
    findings: list[dict[str, Any]] = []
    try:
        SK.load_skill(skill_dir)
        SK._check_tree(skill_dir)
    except Exception as exc:  # structure failure is a critical finding
        return [
            {
                "pattern_id": "unsafe_structure",
                "severity": "critical",
                "file": "",
                "line": 0,
                "description": str(exc),
            }
        ]
    for path in sorted(skill_dir.rglob("*")):
        rel = path.relative_to(skill_dir)
        if any(part in SK.SKIP_PARTS or part.startswith(".") for part in rel.parts):
            continue
        if path.is_symlink():
            findings.append(
                {
                    "pattern_id": "symlink",
                    "severity": "critical",
                    "file": rel.as_posix(),
                    "line": 0,
                    "description": "symlink inside skill",
                }
            )
            continue
        if not path.is_file():
            continue
        try:
            text = path.read_text(encoding="utf-8", errors="ignore")
        except OSError as exc:
            findings.append(
                {
                    "pattern_id": "unreadable_file",
                    "severity": "critical",
                    "file": rel.as_posix(),
                    "line": 0,
                    "description": f"cannot read file: {exc}",
                }
            )
            continue
        if SK.SECRET_RE.search(text):
            findings.append(
                {
                    "pattern_id": "credential",
                    "severity": "critical",
                    "file": rel.as_posix(),
                    "line": 0,
                    "description": "possible credential in skill content",
                }
            )
        for lineno, line in enumerate(text.splitlines(), 1):
            for pattern, pid, desc in _DANGEROUS:
                if pattern.search(line):
                    findings.append(
                        {
                            "pattern_id": pid,
                            "severity": "critical",
                            "file": rel.as_posix(),
                            "line": lineno,
                            "description": desc,
                        }
                    )
            for pattern, pid, desc in _CAUTION:
                if pattern.search(line):
                    findings.append(
                        {
                            "pattern_id": pid,
                            "severity": "high",
                            "file": rel.as_posix(),
                            "line": lineno,
                            "description": desc,
                        }
                    )
    return findings


def scan_skill(skill_dir: Path | str) -> dict[str, Any]:
    """Scan one skill tree; returns a verdict dict (never raises for a bad skill)."""
    directory = Path(skill_dir).expanduser()
    try:
        digest = content_hash(directory)
    except OSError as exc:
        return {
            "name": directory.name,
            "verdict": "dangerous",
            "findings": [
                {
                    "pattern_id": "hash_failed",
                    "severity": "critical",
                    "file": "",
                    "line": 0,
                    "description": str(exc),
                }
            ],
            "content_hash": "",
            "scanner": SCANNER_VERSION,
        }
    findings = _findings(directory)
    if any(f["severity"] == "critical" for f in findings):
        verdict = "dangerous"
    elif any(f["severity"] == "high" for f in findings):
        verdict = "caution"
    else:
        verdict = "safe"
    return {
        "name": directory.name,
        "verdict": verdict,
        "findings": findings,
        "content_hash": digest,
        "scanner": SCANNER_VERSION,
        "scanned_at": datetime.now(UTC).isoformat(),
    }


def scan_skill_cached(skill_dir: Path | str, cache_dir: Path | str) -> dict[str, Any]:
    """Content-hash cached scan; cache lives under AGENT3_HOME, fail-closed on any error."""
    directory = Path(skill_dir).expanduser()
    cache = Path(cache_dir).expanduser()
    try:
        digest = content_hash(directory)
        cache.mkdir(parents=True, exist_ok=True)
        cache_file = cache / f"{digest}.json"
        if cache_file.is_file():
            try:
                cached = json.loads(cache_file.read_text(encoding="utf-8"))
                if (
                    isinstance(cached, dict)
                    and cached.get("scanner") == SCANNER_VERSION
                    and cached.get("content_hash") == digest
                    and cached.get("verdict") in {"safe", "caution", "dangerous"}
                ):
                    return cached
            except (OSError, ValueError):
                pass
        result = scan_skill(directory)
        tmp = cache_file.with_suffix(".tmp")
        tmp.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
        try:
            tmp.chmod(0o600)
        except OSError:
            pass
        tmp.replace(cache_file)
        return result
    except Exception as exc:
        return {
            "name": directory.name,
            "verdict": "dangerous",
            "findings": [
                {
                    "pattern_id": "scan_error",
                    "severity": "critical",
                    "file": "",
                    "line": 0,
                    "description": f"scan failed closed: {exc}",
                }
            ],
            "content_hash": "",
            "scanner": SCANNER_VERSION,
        }


__all__ = ["SCANNER_VERSION", "content_hash", "scan_skill", "scan_skill_cached"]
