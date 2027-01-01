"""CLI smoke tests + gateway config validation wiring."""

from __future__ import annotations

from pathlib import Path

import pytest

from agent3 import cli


def test_cli_version_exits_zero(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as ei:
        cli.main(["--version"])
    assert ei.value.code == 0
    assert "agent3" in capsys.readouterr().out


def test_cli_no_command_prints_help(capsys: pytest.CaptureFixture[str]) -> None:
    assert cli.main([]) == 0
    assert "usage" in capsys.readouterr().out.lower()


def test_gateway_config_load_rejects_bad_yaml(tmp_path: Path) -> None:
    from agent3.infra import config

    bad = tmp_path / "gw.yaml"
    bad.write_text("channels: []\n", encoding="utf-8")
    with pytest.raises(ValueError):
        config.GatewayConfig.load(bad)
    good = tmp_path / "good.yaml"
    good.write_text("channels:\n  - type: qq\n    id: qq-main\n", encoding="utf-8")
    cfg = config.GatewayConfig.load(good)
    assert cfg.channels[0].type == "qq" and cfg.channels[0].id == "qq-main"


def test_cli_cron_list_and_memory_dispatch(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys
) -> None:
    from agent3.tools import cron as cron_mod
    from agent3.tools import memory as memory_mod

    monkeypatch.setenv("AGENT3_CRON_FILE", str(tmp_path / "cron.json"))
    assert cli.main(["cron", "list"]) == 0
    assert "(no scheduled tasks)" in capsys.readouterr().out

    monkeypatch.setattr(memory_mod, "recall_text", lambda *a, **kw: "memory-hit")
    assert cli.main(["memory", "recall", "hello"]) == 0
    assert "memory-hit" in capsys.readouterr().out

    store = cron_mod.CronStore(tmp_path / "cron.json")
    store.add("every 30m", "ping", "cli:local")
    assert cli.main(["cron", "list"]) == 0
    assert "ping" in capsys.readouterr().out


def test_cli_gateway_requires_config(tmp_path: Path) -> None:
    with pytest.raises(SystemExit):
        cli.main(["gateway", "--output", str(tmp_path)])


def test_cli_gateway_dry_run(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys) -> None:
    from agent3.channels.gateway import Agent3Processor

    monkeypatch.setattr(Agent3Processor, "_run_turn", lambda self, key, text: f"echo:{key}:{text}")
    assert cli.main(["gateway", "--dry-run", "hi", "--output", str(tmp_path)]) == 0
    assert "echo:dryrun:dryrun-user:hi" in capsys.readouterr().out


def test_subcommand_help_reaches_the_real_parser(capsys: pytest.CaptureFixture[str]) -> None:
    """`agent3 optimize --help` must print that subcommand's own options, not a stub usage."""
    with pytest.raises(SystemExit) as ei:
        cli.main(["optimize", "--help"])
    assert ei.value.code == 0
    out = capsys.readouterr().out
    assert "--base-harness" in out and "--repeat" in out
