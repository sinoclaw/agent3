"""Tests for the bundled env_guard plugin (blocks pip mutations of the running env)."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

from agent3.core.hooks import load_plugins

SELF = Path(__file__).resolve().parents[1] / "self"


def _handler():
    hooks = [
        h
        for h in load_plugins(SELF, kinds=("builtin",))
        if h.event == "PreToolUse" and "env_guard" in h.source
    ]
    assert hooks, "builtin env_guard plugin must register a PreToolUse handler"
    return hooks[0].fn


def _run(command: str, tool: str = "execute") -> dict | None:
    return _handler()({"tool_name": tool, "tool_input": {"command": command}, "cwd": str(SELF)})


@pytest.fixture(autouse=True)
def _no_override(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("AGENT3_ALLOW_ENV_MUTATION", raising=False)


def test_blocks_pip_into_the_running_env() -> None:
    bin_dir = Path(sys.executable).parent
    for cmd in (
        f"{sys.executable} -m pip install -e .",
        f"{bin_dir / 'pip'} install -e . --no-deps",
        f"{sys.executable} -m pip uninstall -y agent3",
        f"cd /tmp && FOO=1 {sys.executable} -m pip install requests",
        f"/opt/other/bin/pip install --prefix {sys.prefix} foo",
    ):
        out = _run(cmd)
        assert out and out["decision"] == "block", cmd
        assert "203/EXEC" in out["reason"]


def test_allows_other_envs_and_read_only_pip() -> None:
    for cmd in (
        "/opt/other/venv/bin/python -m pip install requests",
        "/opt/other/venv/bin/pip install foo",
        f"{sys.executable} -m pip list",
        f"{sys.executable} -m pip download foo -d /tmp/x",
        f"{sys.executable} -m pytest -q",
        "echo 'pip install foo'",
        "",
    ):
        assert _run(cmd) is None, cmd


def test_only_the_execute_tool_is_checked() -> None:
    assert _run(f"{sys.executable} -m pip install -e .", tool="write_file") is None


def test_override_env_var_lets_it_through(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("AGENT3_ALLOW_ENV_MUTATION", "1")
    assert _run(f"{sys.executable} -m pip install -e .") is None
