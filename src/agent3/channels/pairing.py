"""IM admission control — pairing codes for unknown chats.

An unauthorised direct message never reaches the model: the gateway replies with a
short pairing hint and a one-time code; the operator approves it on the server with
``agent3 pairing approve <code>``.  The allow-list lives in
``<output_dir>/paired.json`` (mode 0600) and is read fresh on every inbound message so
approval/revocation takes effect immediately without restarting the gateway.

Security properties:
* default deny for every chat that is not in ``paired`` (or ``AGENT3_PAIRING_ALLOW``);
* pending codes are random (``secrets``), expire (default 10 min), are reused for repeat
  messages from the same chat, and are capped in number;
* group/channel chats cannot self-pair with a code — the operator must ``pairing add``;
* unreadable/corrupt store fails closed (treats as no paired peers), never open;
* the unpaired message text is never stored or logged.
"""

from __future__ import annotations

import fcntl
import json
import logging
import os
import secrets
import tempfile
import threading
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator

log = logging.getLogger("agent3.pairing")

PAIRING_FILE = "paired.json"
CODE_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"  # no 0/O/1/I
CODE_LEN = 8
DEFAULT_TTL_SECONDS = 600.0
MAX_PENDING = 50
GROUP_CHAT_TYPES = {"group", "guild", "channel", "room"}


def ttl_seconds() -> float:
    raw = os.environ.get("AGENT3_PAIRING_TTL_SECONDS", "").strip()
    if raw:
        try:
            v = float(raw)
            if v > 0:
                return v
        except ValueError:
            pass
    return DEFAULT_TTL_SECONDS


def identity(channel_id: str, subject_id: str) -> str:
    return f"{str(channel_id or 'im')}:{str(subject_id)}"


def parse_identity(value: str) -> tuple[str, str]:
    """``channel:subject`` → (channel, subject); a bare subject requires ``channel``."""
    cleaned = str(value or "").strip()
    if ":" in cleaned:
        channel, _, subject = cleaned.partition(":")
        if channel.strip() and subject.strip():
            return channel.strip(), subject.strip()
    raise ValueError("identity must be '<channel_id>:<subject_id>' (e.g. qq-main:CF...)")


def is_group_chat(chat_type: str) -> bool:
    return str(chat_type or "").strip().lower() in GROUP_CHAT_TYPES


def normalize_code(code: str) -> str:
    return "".join(ch for ch in str(code or "").upper() if ch.isalnum())


def _format_code(raw: str) -> str:
    return f"{raw[:4]}-{raw[4:]}"


def deny_text(code: str | None, *, ttl: float | None = None) -> str:
    if code:
        minutes = max(1, int(round((ttl or ttl_seconds()) / 60)))
        return (
            "🔒 你还没有获得授权，我不会执行任何消息、命令或工具。\n"
            f"配对码：`{code}`（{minutes} 分钟内有效）\n"
            f"请管理员在服务器上执行：`agent3 pairing approve {code}` 完成授权。"
        )
    return (
        "🔒 这个会话还没有获得授权，我不会执行任何消息、命令或工具。\n"
        "请管理员在服务器上执行 `agent3 pairing add <channel_id:subject_id>` 把本会话加入白名单。"
    )


class PairingStore:
    """File-backed admission list + pending pairing codes (multi-process safe)."""

    def __init__(self, path: Path | str, *, allow: list[str] | None = None) -> None:
        self.path = Path(path)
        self.ttl = ttl_seconds()
        extra = list(allow or [])
        env_allow = os.environ.get("AGENT3_PAIRING_ALLOW", "")
        if env_allow:
            extra.extend(x.strip() for x in env_allow.split(",") if x.strip())
        self.allow = frozenset(extra)
        self._thread_lock = threading.RLock()

    # -- storage ---------------------------------------------------------------
    @contextmanager
    def _locked(self) -> Iterator[dict[str, Any]]:
        with self._thread_lock:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            lock_path = self.path.with_name(self.path.name + ".lock")
            with open(lock_path, "a+") as lf:
                try:
                    os.chmod(lock_path, 0o600)
                except OSError:
                    pass
                fcntl.flock(lf.fileno(), fcntl.LOCK_EX)
                try:
                    data = self._read()
                    yield data
                finally:
                    fcntl.flock(lf.fileno(), fcntl.LOCK_UN)

    def _read(self) -> dict[str, Any]:
        empty = {"version": 1, "paired": {}, "pending": {}}
        if not self.path.exists():
            return empty
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001  (corrupt store ⇒ fail closed = no paired peers)
            log.warning("pairing store %s unreadable/corrupt — treating as empty", self.path)
            return empty
        if not isinstance(raw, dict):
            return empty
        paired = raw.get("paired") if isinstance(raw.get("paired"), dict) else {}
        pending = raw.get("pending") if isinstance(raw.get("pending"), dict) else {}
        return {"version": 1, "paired": paired, "pending": pending}

    def _write(self, data: dict[str, Any]) -> None:
        payload = json.dumps(data, ensure_ascii=False, indent=2, sort_keys=True)
        fd, tmp_name = tempfile.mkstemp(prefix=f".{self.path.name}.", dir=str(self.path.parent))
        try:
            os.fchmod(fd, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                fh.write(payload)
            os.replace(tmp_name, self.path)
            os.chmod(self.path, 0o600)
        finally:
            try:
                if os.path.exists(tmp_name):
                    os.unlink(tmp_name)
            except OSError:
                pass

    # -- queries ---------------------------------------------------------------
    def _prune(self, data: dict[str, Any], now: float) -> bool:
        before = len(data["pending"])
        expired = [
            code
            for code, entry in list(data["pending"].items())
            if float(entry.get("expires_at") or 0) <= now
        ]
        for code in expired:
            data["pending"].pop(code, None)
        return len(data["pending"]) != before

    def is_paired(self, channel_id: str, subject_id: str) -> bool:
        key = identity(channel_id, subject_id)
        if key in self.allow or f"*:{subject_id}" in self.allow:
            return True
        with self._locked() as data:
            return key in data["paired"]

    def pending_code(
        self,
        channel_id: str,
        subject_id: str,
        *,
        display_name: str = "",
        chat_type: str = "direct",
        now: float | None = None,
    ) -> str:
        """Return a pairing code for an unpaired chat (reusing an unexpired one)."""
        now = time.time() if now is None else now
        key = identity(channel_id, subject_id)
        with self._locked() as data:
            if key in data["paired"]:
                return ""
            self._prune(data, now)
            for code, entry in data["pending"].items():
                if entry.get("key") == key or (
                    entry.get("channel_id") == channel_id and entry.get("subject_id") == subject_id
                ):
                    entry["display_name"] = display_name or entry.get("display_name", "")
                    entry["last_seen"] = now
                    self._write(data)
                    return code
            if len(data["pending"]) >= MAX_PENDING:
                oldest = min(data["pending"].items(), key=lambda kv: float(kv[1].get("created_at") or 0))
                data["pending"].pop(oldest[0], None)
            raw = "".join(secrets.choice(CODE_ALPHABET) for _ in range(CODE_LEN))
            code = _format_code(raw)
            while normalize_code(code) in {normalize_code(c) for c in data["pending"]}:
                raw = "".join(secrets.choice(CODE_ALPHABET) for _ in range(CODE_LEN))
                code = _format_code(raw)
            data["pending"][code] = {
                "key": key,
                "channel_id": channel_id,
                "subject_id": subject_id,
                "display_name": display_name,
                "chat_type": chat_type,
                "created_at": now,
                "expires_at": now + self.ttl,
                "last_seen": now,
            }
            self._write(data)
            return code

    # -- mutations -------------------------------------------------------------
    def approve(self, code: str, *, now: float | None = None) -> dict[str, Any] | None:
        now = time.time() if now is None else now
        want = normalize_code(code)
        if not want:
            return None
        with self._locked() as data:
            match = None
            for stored, entry in data["pending"].items():
                if normalize_code(stored) == want:
                    match = (stored, entry)
                    break
            if match is None:
                return None
            stored, entry = match
            if float(entry.get("expires_at") or 0) <= now:
                data["pending"].pop(stored, None)
                self._write(data)
                return None
            key = str(entry.get("key") or identity(entry.get("channel_id", ""), entry.get("subject_id", "")))
            paired = {
                "channel_id": str(entry.get("channel_id") or ""),
                "subject_id": str(entry.get("subject_id") or ""),
                "display_name": str(entry.get("display_name") or ""),
                "chat_type": str(entry.get("chat_type") or "direct"),
                "paired_at": now,
                "code": stored,
            }
            data["paired"][key] = paired
            data["pending"].pop(stored, None)
            self._write(data)
            return {"identity": key, **paired}

    def add(
        self,
        value: str,
        *,
        display_name: str = "",
        note: str = "",
        chat_type: str = "direct",
        now: float | None = None,
    ) -> dict[str, Any]:
        channel_id, subject_id = parse_identity(value)
        now = time.time() if now is None else now
        key = identity(channel_id, subject_id)
        with self._locked() as data:
            for code in [
                c
                for c, e in data["pending"].items()
                if e.get("key") == key
                or (e.get("channel_id") == channel_id and e.get("subject_id") == subject_id)
            ]:
                data["pending"].pop(code, None)
            entry = {
                "channel_id": channel_id,
                "subject_id": subject_id,
                "display_name": display_name,
                "chat_type": chat_type,
                "paired_at": now,
                "note": note,
                "source": "cli",
            }
            data["paired"][key] = entry
            self._write(data)
            return {"identity": key, **entry}

    def revoke(self, value: str) -> list[str]:
        target = str(value or "").strip()
        if not target:
            return []
        with self._locked() as data:
            removed: list[str] = []
            if ":" in target:
                if target in data["paired"]:
                    data["paired"].pop(target)
                    removed.append(target)
                for code, e in list(data["pending"].items()):
                    if e.get("key") == target:
                        data["pending"].pop(code, None)
            else:
                for key, entry in list(data["paired"].items()):
                    if str(entry.get("subject_id") or "") == target:
                        data["paired"].pop(key)
                        removed.append(key)
                for code, e in list(data["pending"].items()):
                    if str(e.get("subject_id") or "") == target:
                        data["pending"].pop(code, None)
            if removed:
                self._write(data)
            elif data["pending"]:
                self._write(data)
            return removed

    def list_paired(self) -> dict[str, dict[str, Any]]:
        with self._locked() as data:
            return {k: dict(v) for k, v in data["paired"].items()}

    def list_pending(self, *, now: float | None = None) -> dict[str, dict[str, Any]]:
        now = time.time() if now is None else now
        with self._locked() as data:
            if self._prune(data, now):
                self._write(data)
            return {k: dict(v) for k, v in data["pending"].items()}


__all__ = [
    "PAIRING_FILE",
    "PairingStore",
    "deny_text",
    "identity",
    "is_group_chat",
    "normalize_code",
    "parse_identity",
    "ttl_seconds",
]
