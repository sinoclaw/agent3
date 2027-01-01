"""Hindsight bank lifecycle helpers for profile identity (purge deleted profiles)."""

from __future__ import annotations

import logging

log = logging.getLogger(__name__)


def delete_bank(bank_id: str) -> tuple[bool, str]:
    """Delete a Hindsight bank and all its memories/sessions.

    Best-effort: returns (ok, detail) instead of raising so callers can report a
    retry command and keep the local tombstone until the service accepts it.
    """
    bank = str(bank_id or "").strip()
    if not bank:
        return False, "empty bank id"
    try:
        from ..tools import memory

        client = memory._client()
    except Exception as exc:
        return False, f"{type(exc).__name__}: {exc}"
    try:
        result = client.delete_bank(bank_id=bank)
        ok = bool(getattr(result, "success", True))
        detail = str(getattr(result, "message", "") or "")
        return ok, detail
    except Exception as exc:
        log.warning("Hindsight delete_bank failed bank=%s", bank, exc_info=True)
        return False, f"{type(exc).__name__}: {exc}"
    finally:
        for closer in ("close", "aclose"):
            fn = getattr(client, closer, None)
            if callable(fn):
                try:
                    fn()
                except Exception:
                    pass
                break
