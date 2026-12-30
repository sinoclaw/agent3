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
    from agent3 import config

    bad = tmp_path / "gw.yaml"
    bad.write_text("channels: []\n", encoding="utf-8")
    with pytest.raises(ValueError):
        config.GatewayConfig.load(bad)
    good = tmp_path / "good.yaml"
    good.write_text("channels:\n  - type: qq\n    id: qq-main\n", encoding="utf-8")
    cfg = config.GatewayConfig.load(good)
    assert cfg.channels[0].type == "qq" and cfg.channels[0].id == "qq-main"
