"""CLI exit codes for `agent3 cron rm`."""

from __future__ import annotations

from pathlib import Path

from agent3.cli.serve import cmd_cron
from agent3.tools.cron import CronStore


def test_cron_rm_exit_code(tmp_path: Path, monkeypatch, capsys) -> None:
    monkeypatch.setenv("AGENT3_CRON_FILE", str(tmp_path.joinpath("cron.json")))
    store = CronStore(tmp_path.joinpath("cron.json"))
    job = store.add("every 30m", "ping", "chat:1")

    assert cmd_cron(["rm", job.id]) == 0
    assert capsys.readouterr().out.strip() == "removed"
    assert CronStore(tmp_path.joinpath("cron.json")).list() == []

    assert cmd_cron(["rm", job.id]) == 1
    assert capsys.readouterr().out.strip() == f"no such task: {job.id}"

