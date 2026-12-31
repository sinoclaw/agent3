"""Secret / PII guard: redact credentials and mask personal data when text leaves
the live turn (logs, events, chat approval prompts, long-term memory).

Two levels:

* :func:`redact_secrets` — always safe: API keys, tokens, private keys, passwords,
  bearer headers and URL credentials are replaced by ``[REDACTED:<kind>]``.
* :func:`scrub` — secrets **plus** PII (e-mail, phone, Chinese ID card number,
  Luhn-valid bank card) replaced by ``[EMAIL]`` / ``[PHONE]` / ``[ID_CARD]`` /
  ``[BANK_CARD]``.

:func:`findings` returns only the kinds (never the values) so audit code can count
what was hidden without storing it.
"""

from __future__ import annotations

import re
from typing import Any

# -- secrets --------------------------------------------------------------------

_PEM = re.compile(
    r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----.*?-----END [A-Z0-9 ]*PRIVATE KEY-----",
    re.S,
)

# (kind, pattern, replacement) — replacement ``None`` means "callable below"
_SECRETS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("private_key", _PEM),
    ("api_key", re.compile(r"\b(?:sk|rk|pk)-(?:ant-)?[A-Za-z0-9_\-]{16,}\b")),
    (
        "github_token",
        re.compile(
            r"\b(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{20,}\b|\bgithub_pat_[A-Za-z0-9_]{20,}\b"
        ),
    ),
    ("aws_key", re.compile(r"\bAKIA[0-9A-Z]{16}\b")),
    ("slack_token", re.compile(r"\bxox[baprs]-[A-Za-z0-9\-]{10,}\b")),
    ("google_api_key", re.compile(r"\bAIza[0-9A-Za-z_\-]{30,}\b")),
    ("jwt", re.compile(r"\beyJ[A-Za-z0-9_\-]{8,}\.[A-Za-z0-9_\-]{8,}\.[A-Za-z0-9_\-]{8,}\b")),
)

_BEARER = re.compile(r"(?i)\bBearer\s+[A-Za-z0-9._\-]{16,}")
_URL_PASSWORD = re.compile(r"([a-z][a-z0-9+.\-]*://[^/\s:@]+:)([^@\s/]+)(@)", re.I)
_ASSIGN_SECRET = re.compile(
    r"(?i)(\b[A-Za-z0-9_.\-]*(?:api[_\-]?key|access[_\-]?token|auth[_\-]?token|secret[_\-]?key|"
    r"client[_\-]?secret|refresh[_\-]?token|password|passwd)\s*[:=]\s*['\"]?)[^\s'\",;]{6,}"
)

# -- PII ------------------------------------------------------------------------

_EMAIL = re.compile(r"\b[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}\b")
_PHONE = re.compile(r"(?<!\d)(?:\+?86[\s\-]?)?1[3-9]\d{9}(?!\d)")
_ID_CARD = re.compile(
    r"(?<!\d)[1-9]\d{5}(?:19|20)\d{2}(?:0[1-9]|1[0-2])(?:0[1-9]|[12]\d|3[01])\d{3}[\dXx](?!\d)"
)
_CARD_CANDIDATE = re.compile(r"(?<!\d)(?:\d[ \-]?){15,18}\d(?!\d)")


def luhn_ok(digits: str) -> bool:
    nums = [int(c) for c in digits if c.isdigit()]
    if len(nums) < 12:
        return False
    total = 0
    for i, digit in enumerate(reversed(nums)):
        n = digit * 2 if i % 2 == 1 else digit
        if n > 9:
            n -= 9
        total += n
    return total % 10 == 0


def redact_secrets(text: str) -> str:
    """Replace credentials in ``text`` with ``[REDACTED:<kind>]``."""
    if not text:
        return text
    out = text
    for kind, pat in _SECRETS:
        out = pat.sub(f"[REDACTED:{kind}]", out)
    out = _BEARER.sub("Bearer [REDACTED]", out)
    out = _URL_PASSWORD.sub(lambda m: f"{m.group(1)}[REDACTED]{m.group(3)}", out)
    out = _ASSIGN_SECRET.sub(lambda m: f"{m.group(1)}[REDACTED]", out)
    return out


def mask_pii(text: str) -> str:
    """Mask e-mail / phone / ID card / bank card numbers in ``text``."""
    if not text:
        return text
    out = _EMAIL.sub("[EMAIL]", text)
    out = _PHONE.sub("[PHONE]", out)
    out = _ID_CARD.sub("[ID_CARD]", out)

    def _card(m: re.Match[str]) -> str:
        return "[BANK_CARD]" if luhn_ok(m.group(0)) else m.group(0)

    out = _CARD_CANDIDATE.sub(_card, out)
    return out


def scrub(text: str, *, pii: bool = True) -> str:
    """Secrets always; PII when ``pii`` (default)."""
    out = redact_secrets(text)
    return mask_pii(out) if pii else out


def scrub_value(value: Any, *, pii: bool = True) -> Any:
    """Recursively scrub every string inside dicts/lists/tuples."""
    if isinstance(value, str):
        return scrub(value, pii=pii)
    if isinstance(value, dict):
        return {k: scrub_value(v, pii=pii) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return type(value)(scrub_value(v, pii=pii) for v in value)
    return value


def findings(text: str) -> list[str]:
    """Kinds of secrets/PII present in ``text`` (names only, never the values)."""
    if not text:
        return []
    kinds: list[str] = []
    for kind, pat in _SECRETS:
        if pat.search(text):
            kinds.append(kind)
    if _BEARER.search(text):
        kinds.append("bearer")
    if _URL_PASSWORD.search(text):
        kinds.append("url_password")
    if _ASSIGN_SECRET.search(text):
        kinds.append("assign_secret")
    for kind, pat in (("email", _EMAIL), ("phone", _PHONE), ("id_card", _ID_CARD)):
        if pat.search(text):
            kinds.append(kind)
    if any(luhn_ok(m.group(0)) for m in _CARD_CANDIDATE.finditer(text)):
        kinds.append("bank_card")
    return kinds
