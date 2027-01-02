"""Vendored Hermes skills_guard (scanner rules + structure checks).

Source: Hermes Agent ``tools/skills_guard.py`` (v19), ``tools/skills_guard_credentials.py``
and ``approval/threat_patterns.py``; imports rewritten to package-relative paths.
"""

from .skills_guard import (
    SCANNER_VERSION,
    INSTALL_POLICY,
    TRUSTED_REPOS,
    VERDICT_INDEX,
    Finding,
    ScanResult,
    content_hash,
    scan_file,
    scan_skill,
    scan_skill_cached,
    should_allow_install,
)

__all__ = [
    "SCANNER_VERSION",
    "INSTALL_POLICY",
    "TRUSTED_REPOS",
    "VERDICT_INDEX",
    "Finding",
    "ScanResult",
    "content_hash",
    "scan_file",
    "scan_skill",
    "scan_skill_cached",
    "should_allow_install",
]
