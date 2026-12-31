"""Outbound egress policy for agent³.

Two rules, applied by :func:`agent3.infra.http.request` (and the browser tool)
before any outbound call:

1. **Cloud metadata endpoints are always blocked** (AWS/GCP/Azure/Alibaba link-local
   addresses and ``metadata.google.internal``) — SSRF-to-credentials is never OK.
2. **Optional host allowlist**: set ``AGENT3_EGRESS_ALLOW`` to a comma-separated list
   of hosts (``api.deepseek.com``, ``*.sensenova.cn``) and any other host is refused.
   When the variable is unset only rule 1 applies.  Loopback (``127.0.0.1`` /
   ``localhost`` / ``::1``) is always allowed so local services (Hindsight, MCP,
   A2A peer) keep working.

Shell egress is handled separately by :mod:`agent3.core.security` (network
binaries require approval in ``system`` mode and are denied in ``standard``).
"""

from __future__ import annotations

import ipaddress
import os
from urllib.parse import urlparse

#: link-local / metadata hosts that are always refused
METADATA_HOSTS = frozenset(
    {
        "169.254.169.254",  # AWS / GCP / Azure / OpenStack
        "169.254.170.2",  # AWS ECS task metadata
        "169.254.169.253",  # AWS DNS
        "100.100.100.200",  # Alibaba Cloud metadata
        "fd00:ec2::254",  # AWS IPv6 metadata
        "metadata.google.internal",
        "metadata.goog",
    }
)

ENV_ALLOW = "AGENT3_EGRESS_ALLOW"


class EgressBlocked(RuntimeError):
    """Raised when an outbound request violates the egress policy."""


def allowlist() -> list[str]:
    """Parsed ``AGENT3_EGRESS_ALLOW`` (lower-case patterns)."""
    raw = (os.environ.get(ENV_ALLOW) or "").strip()
    return [p.strip().lower().rstrip(".") for p in raw.split(",") if p.strip()]


def host_of(url: str) -> str:
    """Hostname of ``url`` (lower-case, no port). Accepts schemeless input."""
    u = str(url or "").strip()
    if "://" not in u:
        u = "http://" + u
    try:
        host = (urlparse(u).hostname or "").lower().rstrip(".")
    except ValueError:
        host = ""
    return host


def _is_loopback(host: str) -> bool:
    if host in ("localhost", "0.0.0.0", "::1"):  # noqa: S104  (loopback check, not a bind)  # noqa: S104  (loopback check, not a bind)
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def _is_metadata(host: str) -> bool:
    if host in METADATA_HOSTS:
        return True
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        return False
    # link-local range (169.254.0.0/16, fe80::/10) is metadata/instance territory
    return ip.is_link_local


def _matches(host: str, pattern: str) -> bool:
    """``pattern`` is an exact host or a wildcard like ``*.example.com``."""
    if pattern.startswith("*."):
        suffix = pattern[1:]  # ".example.com"
        return host.endswith(suffix) and host != suffix[1:]
    return host == pattern


def check(url: str) -> None:
    """Raise :class:`EgressBlocked` when ``url`` is not allowed by policy."""
    host = host_of(url)
    if not host:
        return
    if _is_metadata(host):
        raise EgressBlocked(f"cloud metadata endpoint blocked: {host}")
    if _is_loopback(host):
        return
    allow = allowlist()
    if allow and not any(_matches(host, p) for p in allow):
        raise EgressBlocked(f"host not in {ENV_ALLOW}: {host}")


def is_allowed(url: str) -> bool:
    try:
        check(url)
        return True
    except EgressBlocked:
        return False
