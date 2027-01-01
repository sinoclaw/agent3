"""Scheduled tasks (cron) for agent³ — no external dependency.

Jobs live in a small JSON store (``~/.agent3/cron.json`` or ``$AGENT3_CRON_FILE``).
Schedules understood:

* ``every 30m`` / ``every 2h`` / ``every 1d``      — fixed interval
* ``daily 09:00`` / ``每天 09:00``                — every day at HH:MM (Asia/Shanghai)
* ``once 2026-12-31 09:00`` / ``at 09:00``        — one-shot (date optional → next occurrence)
* ``0 9 * * 1-5``                                 — standard 5-field cron (min hour dom mon dow)

When a job fires, its ``prompt`` is sent to the originating chat/session and the
agent's answer is pushed back to that conversation.
"""

from __future__ import annotations

import fcntl
import json
import os
import re
import secrets
import tempfile
import time
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import asdict, dataclass, field
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

TZ = ZoneInfo("Asia/Shanghai")
DEFAULT_FILE = "~/.agent3/cron.json"

_INTERVAL_RE = re.compile(r"^every\s+(\d+)\s*(s|m|h|d)$", re.I)
_DAILY_RE = re.compile(r"^(?:daily|每天)\s+(\d{1,2}):(\d{2})$", re.I)
_ONCE_RE = re.compile(r"^(?:once|at)\s+(.+)$", re.I)


def store_path() -> Path:
    from ..infra import config

    return config.cron_file()


def _cron_field_match(spec: str, value: int) -> bool:
    for raw_part in spec.split(","):
        part = raw_part.strip()
        if not part:
            continue
        step = 1
        if "/" in part:
            part, step_s = part.split("/", 1)
            step = max(int(step_s), 1)
        if part == "*":
            if value % step == 0:
                return True
        elif "-" in part:
            a, b = part.split("-", 1)
            if int(a) <= value <= int(b) and (value - int(a)) % step == 0:
                return True
        elif value == int(part):
            return True
    return False


def _cron5_match(minute: str, hour: str, dom: str, month: str, dow: str, dt: datetime) -> bool:
    # cron weekdays: 0/7 = Sunday, python: 0 = Monday → convert
    py_dow = (dt.weekday() + 1) % 7
    return (
        _cron_field_match(minute, dt.minute)
        and _cron_field_match(hour, dt.hour)
        and _cron_field_match(dom, dt.day)
        and _cron_field_match(month, dt.month)
        and _cron_field_match(dow, py_dow)
    )


def validate_schedule(schedule: str) -> str:
    """Normalise/validate a schedule string; raises ValueError if unsupported."""
    s = " ".join(str(schedule).split())
    if _INTERVAL_RE.match(s) or _DAILY_RE.match(s) or _ONCE_RE.match(s):
        _next_run(s, time.time())  # parse check
        return s
    if len(s.split()) == 5 and all(re.match(r"^[\d*/,\-]+$", f) for f in s.split()):
        return s
    raise ValueError(
        "unsupported schedule (use 'every 30m', 'daily 09:00', 'once 2026-12-31 09:00' or 'm h dom mon dow')"
    )


def _next_run(schedule: str, after: float) -> float:
    """Epoch seconds of the next fire time strictly after ``after``."""
    s = " ".join(schedule.split())
    m = _INTERVAL_RE.match(s)
    if m:
        n, unit = int(m.group(1)), m.group(2).lower()
        secs = n * {"s": 1, "m": 60, "h": 3600, "d": 86400}[unit]
        return after + secs
    dt = datetime.fromtimestamp(after, TZ)
    m = _DAILY_RE.match(s)
    if m:
        hh, mm = int(m.group(1)), int(m.group(2))
        target = dt.replace(hour=hh, minute=mm, second=0, microsecond=0)
        if target.timestamp() <= after:
            target += timedelta(days=1)
        return target.timestamp()
    m = _ONCE_RE.match(s)
    if m:
        raw = m.group(1).strip()
        for fmt in ("%Y-%m-%d %H:%M", "%Y-%m-%d %H:%M:%S", "%Y-%m-%d", "%H:%M"):
            try:
                t = datetime.strptime(raw, fmt)
            except ValueError:
                continue
            if t.year == 1900:  # %H:%M only → today or tomorrow
                cand = dt.replace(hour=t.hour, minute=t.minute, second=0, microsecond=0)
                if cand.timestamp() <= after:
                    cand += timedelta(days=1)
                return cand.timestamp()
            return t.replace(tzinfo=TZ).timestamp()
        raise ValueError(f"cannot parse time: {raw!r}")
    fields = s.split()
    if len(fields) == 5:
        start = (datetime.fromtimestamp(after, TZ) + timedelta(minutes=1)).replace(
            second=0, microsecond=0
        )
        for i in range(0, 366 * 24 * 60):
            cand = start + timedelta(minutes=i)
            if _cron5_match(fields[0], fields[1], fields[2], fields[3], fields[4], cand):
                return cand.timestamp()
        raise ValueError(f"cron expression never fires: {s!r}")
    raise ValueError(f"unsupported schedule: {schedule!r}")


def fmt_time(ts: float) -> str:
    return datetime.fromtimestamp(ts, TZ).strftime("%Y-%m-%d %H:%M")


@dataclass
class CronJob:
    id: str
    schedule: str
    prompt: str
    session_key: str
    channel_id: str = ""
    subject: dict[str, Any] | None = None
    created_at: float = field(default_factory=time.time)
    next_run: float = 0.0
    last_run: float | None = None
    runs: int = 0
    enabled: bool = True
    label: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> CronJob:
        known = set(cls.__dataclass_fields__)  # type: ignore[attr-defined]
        return cls(**{k: v for k, v in data.items() if k in known})


@contextmanager
def _file_lock(path: Path) -> Iterator[None]:
    """Exclusive advisory lock on ``<store>.lock`` so load→mutate→save is serialised."""
    lock_path = path.with_name(path.name + ".lock")
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    with open(lock_path, "a+") as fh:
        fcntl.flock(fh.fileno(), fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(fh.fileno(), fcntl.LOCK_UN)


class CronStore:
    """Tiny JSON-backed cron store (read-modify-write on every change)."""

    def __init__(self, path: Path | str | None = None) -> None:
        self.path = Path(path) if path else store_path()
        self._jobs: list[CronJob] = []
        self._mtime = 0.0
        self.load()

    def load(self) -> None:
        self._jobs = []
        try:
            self._mtime = self.path.stat().st_mtime
        except OSError:
            self._mtime = 0.0
            return
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return
        for row in data.get("jobs", []):
            try:
                self._jobs.append(CronJob.from_dict(row))
            except TypeError:
                continue

    def refresh(self) -> None:
        """Reload from disk when another process (CLI / agent tool) changed the file."""
        try:
            mtime = self.path.stat().st_mtime
        except OSError:
            mtime = 0.0
        if mtime != self._mtime:
            self.load()

    def save(self) -> None:
        """Write the store atomically (unique temp file + fsync + rename).

        The temp name is unique per save: two processes saving at once used to
        collide on a fixed ``cron.tmp`` and one of them died with ``FileNotFoundError``.
        """
        self.path.parent.mkdir(parents=True, exist_ok=True)
        payload = json.dumps(
            {"jobs": [j.to_dict() for j in self._jobs]}, ensure_ascii=False, indent=2
        )
        fd, tmp_name = tempfile.mkstemp(
            dir=self.path.parent, prefix=self.path.name + ".", suffix=".tmp"
        )
        tmp = Path(tmp_name)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                fh.write(payload)
                fh.flush()
                os.fsync(fh.fileno())
            try:
                os.chmod(tmp, 0o600)
            except OSError:
                pass
            os.replace(tmp, self.path)
        except BaseException:
            tmp.unlink(missing_ok=True)
            raise
        try:
            self._mtime = self.path.stat().st_mtime
        except OSError:
            pass

    def add(
        self,
        schedule: str,
        prompt: str,
        session_key: str,
        channel_id: str = "",
        subject: dict[str, Any] | None = None,
        now: float | None = None,
        label: str = "",
    ) -> CronJob:
        sched = validate_schedule(schedule)
        now = time.time() if now is None else now
        job = CronJob(
            id=secrets.token_hex(4),
            schedule=sched,
            prompt=str(prompt).strip(),
            session_key=session_key,
            channel_id=channel_id,
            subject=subject,
            created_at=now,
            next_run=_next_run(sched, now),
            label=label,
        )
        with _file_lock(self.path):
            self.refresh()
            self._jobs.append(job)
            self.save()
        return job

    def list(self) -> list[CronJob]:
        return list(self._jobs)

    def get(self, job_id: str) -> CronJob | None:
        return next((j for j in self._jobs if j.id == job_id), None)

    def remove(self, job_id: str) -> bool:
        with _file_lock(self.path):
            self.refresh()
            before = len(self._jobs)
            self._jobs = [j for j in self._jobs if j.id != job_id]
            if len(self._jobs) == before:
                return False
            self.save()
            return True

    def due(self, now: float | None = None) -> list[CronJob]:
        now = time.time() if now is None else now
        return [j for j in self._jobs if j.enabled and j.next_run and j.next_run <= now]

    def mark_run(self, job: CronJob, now: float | None = None) -> None:
        """Record a fire: bump counters and compute the next fire time."""
        now = time.time() if now is None else now
        with _file_lock(self.path):
            self.refresh()
            _advance(job, now)
            for i, existing in enumerate(self._jobs):
                if existing.id == job.id:
                    self._jobs[i] = job
                    break
            else:
                self._jobs.append(job)
            self.save()


def _advance(job: CronJob, now: float) -> None:
    """Copy a fire onto the job: bump counters and compute the next fire time."""
    job.last_run = now
    job.runs += 1
    sched = " ".join(job.schedule.split())
    if sched.lower().startswith(("once ", "at ")):
        job.enabled = False
        job.next_run = 0.0
        return
    try:
        job.next_run = _next_run(job.schedule, now)
    except ValueError:
        job.next_run = 0.0


def fmt_job(job: CronJob) -> str:
    state = "on" if job.enabled else "off"
    return (
        f"{job.id} [{state}] {job.schedule} · runs={job.runs} · next={fmt_time(job.next_run) if job.next_run else '-'} "
        f"· {job.prompt[:60]!r}"
    )


def make_cron_tools(
    store: CronStore,
    session_key: str,
    channel_id: str = "",
    subject: dict[str, Any] | None = None,
    label: str = "",
) -> list[Any]:
    """LangChain tools bound to one conversation (``cron_add`` / ``cron_list`` / ``cron_remove``)."""
    from langchain_core.tools import tool

    default_label = label

    @tool
    def cron_add(schedule: str, prompt: str, label: str = "") -> str:
        """Schedule a task for later in this chat. When it fires, `prompt` is sent to you and your reply is delivered here.
        schedule: 'every 30m' | 'every 2h' | 'daily 09:00' | 'once 2026-12-31 09:00' | '0 9 * * 1-5'."""
        try:
            job = store.add(
                schedule, prompt, session_key, channel_id, subject, label=label or default_label
            )
        except ValueError as exc:
            return f"failed: {exc}"
        return f"scheduled {job.id} ({job.schedule}) next at {fmt_time(job.next_run)}"

    @tool
    def cron_list() -> str:
        """List scheduled tasks of this chat."""
        jobs = [j for j in store.list() if j.session_key == session_key]
        if not jobs:
            return "(no scheduled tasks)"
        return "\n".join(fmt_job(j) for j in jobs)

    @tool
    def cron_remove(job_id: str) -> str:
        """Remove a scheduled task by its id."""
        job = store.get(job_id)
        if job is None or job.session_key != session_key:
            return f"no such task: {job_id}"
        store.remove(job_id)
        return f"removed {job_id}"

    return [cron_add, cron_list, cron_remove]
