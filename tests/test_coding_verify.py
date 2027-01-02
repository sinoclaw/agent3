"""Tests for detected verify command execution (opt-in coding loop)."""

from __future__ import annotations

from pathlib import Path

from agent3.core import coding_context as CC


def test_run_verify_detects_and_runs_make_target(tmp_path: Path) -> None:
    (tmp_path / "Makefile").write_text("test:\n\t@echo verified-ok\n", encoding="utf-8")
    info = CC.collect_coding_context(tmp_path)
    assert info and info["verify_commands"] == ["make test"]
    res = CC.run_verify(tmp_path)
    assert res["ok"] is True and res["command"] == "make test"
    assert "verified-ok" in res["output"]
    assert res["returncode"] == 0


def test_run_verify_rejects_arbitrary_command(tmp_path: Path) -> None:
    (tmp_path / "Makefile").write_text("test:\n\t@true\n", encoding="utf-8")
    res = CC.run_verify(tmp_path, command="rm -rf /")
    assert res["ok"] is False and "not allowed" in res["error"]


def test_run_verify_no_project(tmp_path: Path) -> None:
    res = CC.run_verify(tmp_path)
    assert res["ok"] is False and "no verify commands" in res["error"]
