"""Tests for the cron store and schedule maths (no network, no sleeping)."""

from __future__ import annotations

from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from agent3.tools.cron import CronStore, _next_run, make_cron_tools, validate_schedule

TZ = ZoneInfo("Asia/Shanghai")


def _ts(s: str) -> float:
    return datetime.strptime(s, "%Y-%m-%d %H:%M").replace(tzinfo=TZ).timestamp()


def test_interval_schedule() -> None:
    base = _ts("2026-12-30 10:00")
    assert _next_run("every 30m", base) == base + 1800
    assert _next_run("every 2h", base) == base + 7200


def test_daily_schedule_rolls_to_next_day() -> None:
    assert _next_run("daily 09:00", _ts("2026-12-30 08:00")) == _ts("2026-12-30 09:00")
    assert _next_run("daily 09:00", _ts("2026-12-30 09:00")) == _ts("2026-12-31 09:00")


def test_once_and_cron5() -> None:
    base = _ts("2026-12-30 10:00")
    assert _next_run("once 2026-12-31 09:00", base) == _ts("2026-12-31 09:00")
    # every weekday at 09:00 → next from Wed 10:00 is Thu 09:00
    assert _next_run("0 9 * * 1-5", base) == _ts("2026-12-31 09:00")
    with pytest.raises(ValueError):
        validate_schedule("sometime tomorrow")


def test_store_add_due_mark_run(tmp_path: Path) -> None:
    store = CronStore(tmp_path / "cron.json")
    job = store.add("every 30m", "ping the user", "chat:1", now=_ts("2026-12-30 10:00"))
    assert job.next_run == _ts("2026-12-30 10:30")
    assert store.due(now=_ts("2026-12-30 10:29")) == []
    assert [j.id for j in store.due(now=_ts("2026-12-30 10:30"))] == [job.id]
    store.mark_run(job, now=_ts("2026-12-30 10:30"))
    assert job.runs == 1
    assert job.next_run == _ts("2026-12-30 11:00")
    # reload from disk sees the same state
    again = CronStore(tmp_path / "cron.json")
    assert len(again.list()) == 1 and again.list()[0].next_run == job.next_run
    assert again.remove(job.id) and again.list() == []


def test_once_job_disables_after_run(tmp_path: Path) -> None:
    store = CronStore(tmp_path / "cron.json")
    job = store.add("once 2026-12-31 09:00", "say hi", "chat:1", now=_ts("2026-12-30 10:00"))
    store.mark_run(job, now=_ts("2026-12-31 09:00"))
    assert job.enabled is False and job.next_run == 0.0
    assert store.due(now=_ts("2027-01-01 00:00")) == []


def test_cron_tools_bound_to_session(tmp_path: Path) -> None:
    store = CronStore(tmp_path / "cron.json")
    tools = {t.name: t for t in make_cron_tools(store, "chat:1", channel_id="qq-main")}
    assert set(tools) == {"cron_add", "cron_list", "cron_remove"}
    out = tools["cron_add"].invoke({"schedule": "every 30m", "prompt": "water plants"})
    assert "scheduled" in out
    job = store.list()[0]
    assert job.session_key == "chat:1" and job.channel_id == "qq-main"
    assert "water plants" in tools["cron_list"].invoke({})
    # another session cannot see or remove it
    other = {t.name: t for t in make_cron_tools(store, "chat:2")}
    assert other["cron_list"].invoke({}) == "(no scheduled tasks)"
    assert "no such task" in other["cron_remove"].invoke({"job_id": job.id})
    assert "removed" in tools["cron_remove"].invoke({"job_id": job.id})


def test_cron_job_runs_turn_and_pushes_to_channel(tmp_path: Path) -> None:
    import asyncio

    from agent3.channels.gateway import Agent3Processor, _run_cron_job
    from agent3.tools.cron import CronStore

    store = CronStore(tmp_path / "cron.json")
    proc = Agent3Processor(model="deepseek-flash", output_dir=tmp_path / "out", cron_store=store)
    proc._run_turn = lambda key, text: f"done: {text}"  # type: ignore[method-assign]

    class FakeChannel:
        def __init__(self) -> None:
            self.sent: list[tuple[str, str]] = []

        async def push_text(self, subject, text):  # noqa: ANN001
            self.sent.append((subject.subject_id, text))

    class FakeManager:
        def __init__(self) -> None:
            self.channel = FakeChannel()

        def get_channel(self, cid):  # noqa: ANN001
            return self.channel

    job = store.add(
        "every 30m",
        "ping",
        "qq-main:u1",
        channel_id="qq-main",
        subject={"subject_id": "u1", "chat_type": "direct"},
    )
    mgr = FakeManager()
    asyncio.run(_run_cron_job(proc, mgr, job))
    assert mgr.channel.sent and mgr.channel.sent[0][0] == "u1"
    assert "done: ping" in mgr.channel.sent[0][1]
