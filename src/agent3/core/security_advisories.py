"""Offline security advisories: compromised package versions + local acks.

The check is cheap (one ``importlib.metadata.version()`` per package) and never
calls the network.  Acks live in ``$AGENT3_HOME/security_acks.json`` (0600), so
a host-local acknowledgement does not leak into shared config.
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path

from ..infra import config as C

ACK_FILE = "security_acks.json"


@dataclass(frozen=True)
class Advisory:
    id: str
    title: str
    summary: str
    url: str
    compromised: tuple[tuple[str, frozenset[str]], ...]
    remediation: tuple[str, ...]
    published: str = ""
    severity: str = "high"


ADVISORIES: tuple[Advisory, ...] = (
    Advisory(
        id="shai-hulud-2026-05",
        title="Mini Shai-Hulud worm — mistralai 2.4.6 compromised on PyPI",
        summary=(
            "PyPI quarantined mistralai 2.4.6 after a malicious release that "
            "harvested environment variables and credential files. Only fires "
            "when the compromised version is still installed."
        ),
        url="https://socket.dev/blog/mini-shai-hulud-worm-pypi",
        compromised=(("mistralai", frozenset({"2.4.6"})),),
        remediation=(
            "Run: pip uninstall -y mistralai",
            "Rotate API keys / tokens that the process environment or credential files exposed.",
            "Audit ~/.npmrc, ~/.pypirc, ~/.aws/credentials and GitHub tokens.",
            "Dismiss with: agent3 doctor --ack shai-hulud-2026-05",
        ),
        published="2026-05-12",
        severity="critical",
    ),
)


@dataclass(frozen=True)
class AdvisoryHit:
    advisory: Advisory
    package: str
    installed_version: str


def _installed_version(pkg_name: str) -> str | None:
    try:
        return version(pkg_name)
    except PackageNotFoundError:
        return None
    except Exception:
        return None


def detect_compromised(
    advisories: tuple[Advisory, ...] | list[Advisory] | None = None,
) -> list[AdvisoryHit]:
    catalog = ADVISORIES if advisories is None else advisories
    hits: list[AdvisoryHit] = []
    for advisory in catalog:
        for pkg_name, bad_versions in advisory.compromised:
            installed = _installed_version(pkg_name)
            if installed is not None and (not bad_versions or installed in bad_versions):
                hits.append(AdvisoryHit(advisory, pkg_name, installed))
    return hits


def _acks_path(home: Path | str | None = None) -> Path:
    return (Path(home) if home is not None else C.agent3_home()) / ACK_FILE


def get_acked_ids(home: Path | str | None = None) -> set[str]:
    path = _acks_path(home)
    if not path.is_file():
        return set()
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return set()
    raw = doc.get("acked") if isinstance(doc, dict) else doc
    if not isinstance(raw, list):
        return set()
    return {str(x).strip() for x in raw if str(x).strip()}


def ack_advisory(advisory_id: str, home: Path | str | None = None) -> bool:
    clean = str(advisory_id or "").strip()
    if not clean:
        return False
    try:
        path = _acks_path(home)
        ids = sorted(get_acked_ids(home) | {clean})
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(
            json.dumps({"acked": ids}, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
        try:
            os.chmod(tmp, 0o600)
        except OSError:
            pass
        tmp.replace(path)
        return True
    except Exception:
        return False


def filter_unacked(hits: list[AdvisoryHit], home: Path | str | None = None) -> list[AdvisoryHit]:
    acked = get_acked_ids(home) if hits else set()
    return [h for h in hits if h.advisory.id not in acked]
