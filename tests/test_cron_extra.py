"""Cron parser/store edge branches + tool error text."""

from __future__ import annotations

import json
import time
from datetime import datetime
from pathlib import Path

import pytest

from agent3.tools import cron as cron_mod
from agent3.tools.cron import (
    TZ,
    CronJob,
    CronStore,
    _cron_field_match,
    _next_run,
    make_cron_tools,
    validate_schedule,
)


def test_cron_field_and_schedule_validation() -> None:
    assert _cron_field_match("", 5) is False
    assert _cron_field_match("*/15", 30) is True and _cron_field_match("*/15", 31) is False
    assert _cron_field_match("5/10", 5) is True and _cron_field_match("5/10", 15) is False
    assert _cron_field_match("1-5", 3) is True and _cron_field_match("1-5", 6) is False
    assert _cron_field_match("7", 7) is True

    assert validate_schedule("0 9 * * 1-5") == "0 9 * * 1-5"
    assert validate_schedule("  daily   09:00 ") == "daily 09:00"
    assert validate_schedule("every  30m") == "every 30m"
    with pytest.raises(ValueError, match="unsupported schedule"):
        validate_schedule("every banana")
    with pytest.raises(ValueError, match="unsupported schedule"):
        validate_schedule("5 4 * *")
    with pytest.raises(ValueError, match="unsupported schedule"):
        validate_schedule("0 9 * * mon")  # weekday names not supported


def test_next_run_variants() -> None:
    base = datetime(2026, 12, 31, 9, 0, 0, tzinfo=TZ).timestamp()
    # daily at exactly the current minute → tomorrow
    nxt = _next_run("daily 09:00", base)
    assert datetime.fromtimestamp(nxt, TZ) == datetime(2027, 1, 1, 9, 0, tzinfo=TZ)

    # once with absolute date / date-time
    ts = _next_run("once 2027-01-02", base)
    assert datetime.fromtimestamp(ts, TZ).strftime("%Y-%m-%d %H:%M") == "2027-01-02 00:00"
    ts2 = _next_run("once 2027-01-02 03:04:05", base)
    assert datetime.fromtimestamp(ts2, TZ).strftime("%H:%M:%S") == "03:04:05"

    # once with %H:%M only: already passed today → tomorrow
    late = datetime(2026, 12, 31, 23, 0, 0, tzinfo=TZ).timestamp()
    ts3 = _next_run("once 09:30", late)
    assert datetime.fromtimestamp(ts3, TZ) == datetime(2027, 1, 1, 9, 30, tzinfo=TZ)
    # but still ahead today → today
    early = datetime(2026, 12, 31, 8, 0, 0, tzinfo=TZ).timestamp()
    ts4 = _next_run("once 09:30", early)
    assert datetime.fromtimestamp(ts4, TZ) == datetime(2026, 12, 31, 9, 30, tzinfo=TZ)

    with pytest.raises(ValueError, match="cannot parse time"):
        _next_run("once not-a-time", base)
    with pytest.raises(ValueError, match="never fires"):
        _next_run("0 0 31 2 *", base)
    with pytest.raises(ValueError, match="unsupported schedule"):
        _next_run("bogus", base)
    # 5-field expression next minute
    ts5 = _next_run("30 4 * * *", base)
    assert datetime.fromtimestamp(ts5, TZ) == datetime(2027, 1, 1, 4, 30, tzinfo=TZ)


def test_store_load_invalid_and_refresh(tmp_path: Path, monkeypatch) -> None:
    p = tmp_path / "cron.json"
    p.write_text("{not json", encoding="utf-8")
    st = CronStore(p)
    assert st.list() == []

    st2 = CronStore(tmp_path / "missing.json")
    assert st2.list() == []
    st2.refresh()  # missing file → mtime 0.0 still (no reload crash)

    p2 = tmp_path / "ok.json"
    p2.write_text(
        json.dumps(
            {
                "jobs": [
                    {},  # missing required fields → TypeError skipped
                    {
                        "id": "j1",
                        "schedule": "every 1h",
                        "prompt": "hi",
                        "session_key": "s1",
                        "unknown": 1,
                    },
                ]
            }
        ),
        encoding="utf-8",
    )
    st3 = CronStore(p2)
    assert [j.id for j in st3.list()] == ["j1"]

    # external edit → refresh reloads
    time.sleep(0.01)
    data = json.loads(p2.read_text(encoding="utf-8"))
    data["jobs"].append({"id": "j2", "schedule": "every 2h", "prompt": "p2", "session_key": "s1"})
    p2.write_text(json.dumps(data), encoding="utf-8")
    import os

    os.utime(p2, (time.time() + 5, time.time() + 5))
    st3.refresh()
    assert {j.id for j in st3.list()} == {"j1", "j2"}


def test_store_save_chmod_error_and_mark_run_invalid(tmp_path: Path, monkeypatch) -> None:
    st = CronStore(tmp_path / "cron.json")
    real_chmod = cron_mod.os.chmod
    monkeypatch.setattr(
        cron_mod.os, "chmod", lambda *a, **k: (_ for _ in ()).throw(OSError("no chmod"))
    )
    job = st.add("every 1m", "hello", "sess")
    assert st.get(job.id) is job
    monkeypatch.setattr(cron_mod.os, "chmod", real_chmod)

    # job with a now-invalid schedule: mark_run must not raise, next_run resets to 0
    bad = CronJob(id="jbad", schedule="every ???", prompt="p", session_key="s")
    bad.next_run = time.time()
    st._jobs.append(bad)  # noqa: SLF001
    st.mark_run(bad)
    assert bad.next_run == 0.0 and bad.runs == 1

    once = CronJob(id="jonce", schedule="once 2026-01-01 00:00", prompt="p", session_key="s")
    st.mark_run(once)
    assert once.enabled is False and once.next_run == 0.0


def test_cron_tools_error_text(tmp_path: Path) -> None:
    st = CronStore(tmp_path / "cron.json")
    tools = {
        t.name: t for t in make_cron_tools(st, "sess", channel_id="c", subject={"a": 1}, label="L")
    }
    out = tools["cron_add"].invoke({"schedule": "not a schedule", "prompt": "x"})
    assert out.startswith("failed: unsupported schedule")
    ok = tools["cron_add"].invoke({"schedule": "every 5m", "prompt": "ping"})
    assert ok.startswith("scheduled ") and st.list()[0].label == "L"
