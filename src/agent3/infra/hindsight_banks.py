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


def migrate_bank(old_bank: str, new_bank: str, *, timeout: float = 60.0) -> tuple[bool, str]:
    """Clone a bank (memories + sessions) to a new id and delete the old one.

    Used by `profile migrate-identity` to settle a legacy rename whose bank id
    changed (before rename preserved the bank). Idempotent when the source is
    already absent; refuses when the target already exists.
    """
    old = str(old_bank or "").strip()
    new = str(new_bank or "").strip()
    if not old or not new or old == new:
        return False, "old and new bank ids must be non-empty and different"
    try:
        from ..tools import memory
    except Exception as exc:
        return False, f"{type(exc).__name__}: {exc}"
    try:
        from .hindsight_sessions import _run
    except Exception as exc:
        return False, f"{type(exc).__name__}: {exc}"

    async def _go() -> tuple[bool, str]:
        import asyncio
        import time as _time

        client = memory._client()
        try:
            listing = await client.banks.list_banks(q=old, limit=1000)
            ids = {
                str(getattr(b, "bank_id", "") or "")
                for b in (getattr(listing, "banks", None) or [])
            }
            if old not in ids:
                return True, f"source bank '{old}' not found (nothing to migrate)"
            if new in ids:
                return False, f"target bank '{new}' already exists"
            op = await client.aclone_bank(
                bank_id=old,
                target_bank_id=new,
                include_data=True,
                include_bank_config=True,
                include_history=True,
            )
            deadline = _time.monotonic() + max(1.0, float(timeout))
            while True:
                st = await client.operations.get_operation_status(bank_id=old, operation_id=op)
                status = str(getattr(st, "status", "") or "").lower()
                if status in {"completed", "succeeded", "success", "done"}:
                    break
                if status in {"failed", "error", "cancelled", "canceled"}:
                    err = str(getattr(st, "error_message", "") or "")
                    return False, f"clone failed ({status}){': ' + err if err else ''}"
                if _time.monotonic() > deadline:
                    return False, "clone timed out; check Hindsight operations"
                await asyncio.sleep(0.5)
            await client.adelete_bank(bank_id=old)
            return True, f"migrated bank '{old}' -> '{new}' (old deleted)"
        finally:
            closer = getattr(client, "aclose", None)
            if callable(closer):
                try:
                    await closer()
                except Exception:
                    pass
            else:
                fn = getattr(client, "close", None)
                if callable(fn):
                    try:
                        fn()
                    except Exception:
                        pass

    try:
        return _run(_go)
    except Exception as exc:
        log.warning("Hindsight migrate_bank failed %s -> %s", old, new, exc_info=True)
        return False, f"{type(exc).__name__}: {exc}"
