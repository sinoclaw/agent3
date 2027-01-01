"""Lifecycle chat notices — "gateway restarting" and "gateway back online".

Hermes tells its home chat when the gateway is going down for a restart and posts one
"back online" message after the next boot.  agent³'s IM gateway has no single home
chat, so we remember the most recently active chat destinations under the output dir
(atomic JSON) and broadcast the two lifecycle messages there:

* shutdown (SIGTERM/SIGINT in ``run_gateway``): ``⚠️ agent³ 网关正在重启…`` to recently
  active chats, then write a marker with the chats that were actually notified;
* boot: read the marker (only exists when a goodbye was delivered) → ``♻️ agent³ 网关已
  重新上线…`` → clear it.

Nothing here is sent for a crash (no shutdown message ⇒ no online notice) — a crashed
turn is reported by :func:`send_interrupted_notices` from the leftover inflight markers.
"""

from __future__ import annotations

import asyncio
import json
import logging
import time
from pathlib import Path
from typing import Any

from ..infra import store

log = logging.getLogger("agent3.notices")

CHATS_FILE = "lifecycle_chats.json"
MARKER_FILE = "restart_pending.json"
MAX_CHATS = 20
RECENT_MAX_AGE_S = 3 * 86400.0
DEFAULT_LIMIT = 3

SHUTDOWN_TEXT = "⚠️ agent³ 网关正在重启——如当前有任务会被中断。重启完成后我会再通知你。"
INTERRUPTED_TEXT = "⚠️ 上一回合在执行中被中断（进程退出/崩溃），没有产生回复。要接着做请再发一次。"
ONLINE_TEXT = "♻️ agent³ 网关已重新上线，你的会话继续有效。"


def _chats_path(output_dir: Path | str) -> Path:
    return Path(output_dir) / CHATS_FILE


def _marker_path(output_dir: Path | str) -> Path:
    return Path(output_dir) / MARKER_FILE


def _read_list(path: Path) -> list[dict[str, Any]]:
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return []
    if isinstance(doc, dict):
        doc = doc.get("chats")
    return [x for x in doc if isinstance(x, dict)] if isinstance(doc, list) else []


def record_chat(
    output_dir: Path | str,
    channel_id: str,
    subject: Any,
    session_key: str = "",
    *,
    now: float | None = None,
) -> None:
    """Remember one reachable IM destination (last writer wins per subject)."""
    if not channel_id or subject is None:
        return
    from dataclasses import asdict

    if isinstance(subject, dict):
        subj = dict(subject)
    else:
        try:
            subj = asdict(subject)
        except Exception:
            return
    sid = str(subj.get("subject_id") or "")
    if not sid:
        return
    ts = time.time() if now is None else now
    entry = {
        "channel_id": str(channel_id),
        "subject": subj,
        "session": session_key,
        "updated_at": ts,
    }
    path = _chats_path(output_dir)
    rows = [
        r
        for r in _read_list(path)
        if not (
            r.get("channel_id") == entry["channel_id"]
            and str((r.get("subject") or {}).get("subject_id") or "") == sid
        )
    ]
    rows.append(entry)
    rows.sort(key=lambda r: float(r.get("updated_at") or 0), reverse=True)
    try:
        store.atomic_write_json(path, rows[:MAX_CHATS])
    except Exception:
        log.debug("record_chat failed", exc_info=True)


def recent_chats(
    output_dir: Path | str,
    *,
    max_age_s: float = RECENT_MAX_AGE_S,
    limit: int = DEFAULT_LIMIT,
    now: float | None = None,
) -> list[dict[str, Any]]:
    """Most recently active chat destinations within ``max_age_s`` (newest first)."""
    ts = time.time() if now is None else now
    rows = [
        r
        for r in _read_list(_chats_path(output_dir))
        if ts - float(r.get("updated_at") or 0) <= max_age_s
    ]
    rows.sort(key=lambda r: float(r.get("updated_at") or 0), reverse=True)
    return rows[:limit]


def write_restart_marker(output_dir: Path | str, chats: list[dict[str, Any]]) -> None:
    try:
        store.atomic_write_json(_marker_path(output_dir), {"chats": chats, "ts": time.time()})
    except Exception:
        log.debug("write_restart_marker failed", exc_info=True)


def read_restart_marker(output_dir: Path | str) -> list[dict[str, Any]]:
    return _read_list(_marker_path(output_dir))


def clear_restart_marker(output_dir: Path | str) -> None:
    try:
        _marker_path(output_dir).unlink(missing_ok=True)
    except OSError:
        pass


def _is_expected_delivery_failure(exc: BaseException) -> bool:
    """Stale WeChat iLink context tokens reject proactive pushes with ret=-2/-14.

    That is a normal lifecycle outcome (the next inbound message refreshes the
    token), not a gateway fault — log it without a traceback.
    """
    if type(exc).__name__ != "WeixinAPIError":
        return False
    ret = getattr(exc, "ret", None)
    errmsg = str(getattr(exc, "errmsg", "") or "").lower()
    return ret in {-2, -14} or "prepare failed" in errmsg


async def broadcast(
    output_dir: Path | str,
    manager: Any,
    text: str,
    *,
    chats: list[dict[str, Any]] | None = None,
    limit: int = DEFAULT_LIMIT,
    timeout: float = 5.0,
) -> list[dict[str, Any]]:
    """Push ``text`` to recent chats; returns the destinations that were delivered."""
    if manager is None:
        return []
    targets = chats if chats is not None else recent_chats(output_dir, limit=limit)
    from octop_gateway.models import ChannelSubject

    delivered: list[dict[str, Any]] = []
    for row in targets[:limit]:
        channel_id = str(row.get("channel_id") or "")
        channel = manager.get_channel(channel_id) if hasattr(manager, "get_channel") else None
        if channel is None:
            continue
        try:
            subject = ChannelSubject(**dict(row.get("subject") or {}))
            await asyncio.wait_for(channel.push_text(subject, text), timeout=timeout)
            delivered.append(row)
        except Exception as exc:
            if _is_expected_delivery_failure(exc):
                log.info(
                    "lifecycle notice to %s skipped (stale channel session/token): %s",
                    channel_id,
                    exc,
                )
            else:
                log.warning(
                    "lifecycle notice to %s failed: %s: %s",
                    channel_id,
                    type(exc).__name__,
                    exc,
                    exc_info=True,
                )
    return delivered


async def send_shutdown_notice(output_dir: Path | str, manager: Any) -> int:
    """Notify recent chats that the gateway is restarting; write the online-notice marker."""
    delivered = await broadcast(output_dir, manager, SHUTDOWN_TEXT)
    if delivered:
        write_restart_marker(output_dir, delivered)
    return len(delivered)


async def send_interrupted_notices(
    output_dir: Path | str, manager: Any, recovered: list[dict[str, Any]]
) -> int:
    """Tell the chats whose turn was killed mid-flight (crash recovery) that it died."""
    if manager is None or not recovered:
        return 0
    from octop_gateway.models import ChannelSubject

    chats = recent_chats(output_dir, max_age_s=RECENT_MAX_AGE_S, limit=MAX_CHATS)
    delivered = 0
    for rec in recovered:
        session = str(rec.get("session") or "")
        row = next((c for c in chats if str(c.get("session") or "") == session), None)
        if row is None:
            continue
        channel = (
            manager.get_channel(str(row.get("channel_id") or ""))
            if hasattr(manager, "get_channel")
            else None
        )
        if channel is None:
            continue
        try:
            await asyncio.wait_for(
                channel.push_text(
                    ChannelSubject(**dict(row.get("subject") or {})), INTERRUPTED_TEXT
                ),
                timeout=5.0,
            )
            delivered += 1
        except Exception as exc:
            if _is_expected_delivery_failure(exc):
                log.info(
                    "interrupted-turn notice to %s skipped (stale channel session/token): %s",
                    row.get("channel_id"),
                    exc,
                )
            else:
                log.warning(
                    "interrupted-turn notice to %s failed: %s: %s",
                    row.get("channel_id"),
                    type(exc).__name__,
                    exc,
                    exc_info=True,
                )
    return delivered


async def send_online_notice(output_dir: Path | str, manager: Any) -> int:
    """If the last shutdown delivered a goodbye, tell those chats the gateway is back."""
    chats = read_restart_marker(output_dir)
    if not chats:
        return 0
    delivered = await broadcast(output_dir, manager, ONLINE_TEXT, chats=chats, limit=len(chats))
    clear_restart_marker(output_dir)
    return len(delivered)
