"""Smoke tests for scripts/install.sh (syntax, help, dry-run has no side effects)."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "install.sh"


def test_install_script_is_executable_and_valid_bash() -> None:
    assert SCRIPT.is_file()
    assert SCRIPT.stat().st_mode & 0o111
    r = subprocess.run(["bash", "-n", str(SCRIPT)], capture_output=True, text=True, check=False)
    assert r.returncode == 0, r.stderr


def test_install_script_help() -> None:
    r = subprocess.run([str(SCRIPT), "--help"], capture_output=True, text=True, check=False)
    assert r.returncode == 0
    assert "--minimal" in r.stdout and "--dry-run" in r.stdout


def test_install_script_dry_run_has_no_side_effects(tmp_path: Path) -> None:
    venv = tmp_path / "venv"
    home = tmp_path / "home"
    r = subprocess.run(
        [
            str(SCRIPT),
            "--dry-run",
            "--minimal",
            "--no-browser",
            "--no-hindsight",
            "--venv",
            str(venv),
            "--home",
            str(home),
            "--python",
            sys.executable,
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert r.returncode == 0, r.stderr
    assert "[dry-run]" in r.stdout and "pip install -e" in r.stdout
    assert not venv.exists()
    assert not home.exists()
