"""Kill switch: pause / resume + an automatic circuit breaker for the gateway.

One JSON file (``$AGENT3_HOME/switch.json``, overridable with ``AGENT3_SWITCH_FILE``) is
the single source of truth, so the gateway, the cron loop, the A2A server and the CLI
all agree without talking to each other:

.. code-block:: json

    {"paused": true, "since": 1798..., "until": null, "reason": "紧急停止",
     "by": "chat", "failures": 0, "last_failure": 0.0, "last_error": ""}

* ``pause()``   — stop handling chat messages / cron jobs / A2A tasks; ``until`` (epoch
  seconds or ``None``) auto-resumes when reached, otherwise ``/pause off`` / ``/unpause`` is required.
* ``resume()``  — back to normal and clears the failure counter.
* ``note_failure()`` / ``note_success()`` — consecutive-turn failure counter; at
  ``AGENT3_BREAKER_FAILURES`` (default 5, ``0`` disables) failures inside the window the
  switch trips itself (``by="breaker"``) so a broken model/key cannot burn every message.

Pausing is advisory for one-off local CLI runs (``agent3 ask``) — it governs the
gateway-managed surfaces (IM chat, cron, A2A), which is where an unattended runaway
costs money.
"""

from __future__ import annotations

import json
import os
import time
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

from ..infra import config

SWITCH_FILE = "switch.json"
DEFAULT_BREAKER_FAILURES = 5
DEFAULT_BREAKER_WINDOW_SECONDS = 1800.0


@dataclass
class SwitchState:
    """Persisted kill-switch state (``paused`` is the only thing that blocks work)."""

    paused: bool = False
    since: float = 0.0
    until: float | None = None
    reason: str = ""
    by: str = ""
    failures: int = 0
    last_failure: float = 0.0
    last_error: str = ""

    def expired(self, now: float | None = None) -> bool:
        return bool(
            self.paused and self.until and (time.time() if now is None else now) >= self.until
        )


def switch_file() -> Path:
    """``AGENT3_SWITCH_FILE`` or ``$AGENT3_HOME/switch.json``."""
    raw = os.environ.get("AGENT3_SWITCH_FILE", "").strip()
    return Path(raw).expanduser() if raw else config.agent3_home() / SWITCH_FILE


def _load(path: Path) -> SwitchState:
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return SwitchState()
    if not isinstance(doc, dict):
        return SwitchState()
    known = {f for f in SwitchState().__dataclass_fields__}
    try:
        state = SwitchState(**{k: v for k, v in doc.items() if k in known})
    except TypeError:
        return SwitchState()
    state.failures = int(state.failures or 0)
    state.last_failure = float(state.last_failure or 0.0)
    return state


def _save(state: SwitchState, path: Path) -> None:
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(asdict(state), ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp, path)
        try:
            os.chmod(path, 0o600)
        except OSError:
            pass
    except OSError:
        pass  # a broken state file must never break the turn loop


def state(now: float | None = None) -> SwitchState:
    """Current state, auto-resuming when a timed pause has run out."""
    path = switch_file()
    st = _load(path)
    if st.expired(now):
        log_auto_resume(st)
        st.paused = False
        st.until = None
        _save(st, path)
    return st


def log_auto_resume(st: SwitchState) -> None:
    try:
        import logging

        logging.getLogger("agent3.switch").info("auto-resuming: pause until %s reached", st.until)
    except Exception:  # noqa: BLE001  (logging must never break the check)
        pass


def paused(now: float | None = None) -> SwitchState | None:
    """The paused state, or ``None`` when work is allowed."""
    st = state(now)
    return st if st.paused else None


def pause(
    reason: str = "",
    minutes: float | None = None,
    by: str = "chat",
    now: float | None = None,
) -> SwitchState:
    """Pause gateway work.  ``minutes`` ⇒ auto-resume after that many minutes."""
    ts = time.time() if now is None else now
    st = state(ts)
    st.paused = True
    st.since = ts
    st.until = (ts + float(minutes) * 60.0) if minutes and float(minutes) > 0 else None
    st.reason = str(reason or "").strip()
    st.by = str(by or "").strip() or "chat"
    st.failures = 0
    _save(st, switch_file())
    return st


def resume(by: str = "", now: float | None = None) -> bool:
    """Resume.  Returns ``True`` when it actually lifted a pause."""
    ts = time.time() if now is None else now
    st = state(ts)
    was_paused = st.paused
    st.paused = False
    st.since = 0.0
    st.until = None
    st.reason = ""
    st.by = str(by or "").strip()
    st.failures = 0
    _save(st, switch_file())
    return was_paused


# -- circuit breaker ------------------------------------------------------------
def failure_threshold() -> int:
    """``AGENT3_BREAKER_FAILURES`` (default 5; ``0`` disables the breaker)."""
    raw = str(os.environ.get("AGENT3_BREAKER_FAILURES", "") or "").strip()
    if not raw:
        return DEFAULT_BREAKER_FAILURES
    try:
        return max(0, int(float(raw)))
    except ValueError:
        return DEFAULT_BREAKER_FAILURES


def breaker_window_seconds() -> float:
    """``AGENT3_BREAKER_WINDOW_SECONDS`` (default 1800; failures older than that are stale)."""
    raw = str(os.environ.get("AGENT3_BREAKER_WINDOW_SECONDS", "") or "").strip()
    if not raw:
        return DEFAULT_BREAKER_WINDOW_SECONDS
    try:
        return max(0.0, float(raw))
    except ValueError:
        return DEFAULT_BREAKER_WINDOW_SECONDS


def note_failure(reason: str = "", now: float | None = None) -> SwitchState:
    """Count one failed turn; trip the breaker when the threshold is reached."""
    ts = time.time() if now is None else now
    path = switch_file()
    st = state(ts)
    if st.paused:
        return st
    window = breaker_window_seconds()
    if st.last_failure and window > 0 and (ts - st.last_failure) > window:
        st.failures = 0  # stale streak
    st.failures += 1
    st.last_failure = ts
    st.last_error = str(reason or "")[:300]
    threshold = failure_threshold()
    _save(st, path)
    if threshold and st.failures >= threshold:
        trip_reason = f"连续 {st.failures} 次回合失败，已熔断：{st.last_error[:120]}"
        return pause(reason=trip_reason, minutes=None, by="breaker", now=ts)
    return st


def note_success(now: float | None = None) -> None:
    """A turn succeeded — clear the failure streak (no-op when already zero)."""
    st = state(now)
    if st.failures:
        st.failures = 0
        st.last_error = ""
        _save(st, switch_file())


# -- human text -------------------------------------------------------------------
def _clock(ts: float) -> str:
    return time.strftime("%H:%M", time.localtime(ts))


def describe(st: SwitchState, now: float | None = None) -> str:
    """One-line status such as ``⏸ 已暂停（原因：…，自 05:20，30 分钟后自动恢复）``."""
    ts = time.time() if now is None else now
    if not st.paused:
        return "▶ 运行中（未暂停）"
    bits = [f"自 {_clock(st.since)}" if st.since else ""]
    if st.by:
        bits.append(f"由 {st.by} 设置")
    if st.until:
        left = max(0.0, st.until - ts)
        bits.append(f"{int(left // 60) + 1} 分钟后自动恢复" if left >= 60 else "1 分钟内自动恢复")
    else:
        bits.append("需手动恢复 /pause off 或 /unpause")
    reason = f"（原因：{st.reason}）" if st.reason else ""
    return f"⏸ 已暂停{reason}，{'，'.join(b for b in bits if b)}"


def paused_notice(st: SwitchState, now: float | None = None) -> str:
    """What a chat gets when a message arrives while the switch is off."""
    return f"{describe(st, now)}\n这条消息没有执行。发送 /pause off 或 /unpause 恢复，或 /status 查看状态。"


def status_text(now: float | None = None) -> str:
    """Full status for ``/status`` and ``agent3 resume --status``."""
    st = state(now)
    lines = [describe(st, now)]
    if st.failures:
        lines.append(
            f"连续失败计数：{st.failures}/{failure_threshold()}（最近：{st.last_error[:120]}）"
        )
    if st.paused:
        lines.append(
            "暂停期间：聊天消息不执行、定时任务跳过、A2A 任务直接拒绝。/pause off 或 /unpause 恢复；/stop 同时中止正在跑的回合。"
        )
    return "\n".join(lines)


def as_dict(st: SwitchState) -> dict[str, Any]:
    return asdict(st)


__all__ = [
    "SwitchState",
    "as_dict",
    "switch_file",
    "state",
    "paused",
    "pause",
    "resume",
    "note_failure",
    "note_success",
    "failure_threshold",
    "breaker_window_seconds",
    "describe",
    "paused_notice",
    "status_text",
]
