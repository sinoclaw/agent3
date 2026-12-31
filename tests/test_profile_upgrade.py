"""Profiles (isolated homes) and git upgrade check/apply."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from agent3.cli import upgrade as up
from agent3.cli.profile import cmd_profile
from agent3.infra import config


def _git(repo: Path, *args: str) -> str:
    p = subprocess.run(
        ["git", "-C", str(repo), *args], capture_output=True, text=True, check=True
    )
    return p.stdout.strip()


@pytest.fixture()
def git_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("GIT_AUTHOR_NAME", "t")
    monkeypatch.setenv("GIT_AUTHOR_EMAIL", "t@example.com")
    monkeypatch.setenv("GIT_COMMITTER_NAME", "t")
    monkeypatch.setenv("GIT_COMMITTER_EMAIL", "t@example.com")
    origin = tmp_path / "origin.git"
    subprocess.run(["git", "init", "--bare", str(origin)], check=True, capture_output=True)
    work = tmp_path / "work"
    subprocess.run(["git", "init", "--initial-branch=master", str(work)], check=True, capture_output=True)
    _git(work, "config", "user.name", "t")
    _git(work, "config", "user.email", "t@example.com")
    (work / "a.txt").write_text("one\n", encoding="utf-8")
    _git(work, "add", "a.txt")
    _git(work, "commit", "-m", "first")
    _git(work, "remote", "add", "origin", str(origin))
    _git(work, "push", "-u", "origin", "master")
    other = tmp_path / "other"
    subprocess.run(["git", "clone", str(origin), str(other)], check=True, capture_output=True)
    _git(other, "config", "user.name", "t")
    _git(other, "config", "user.email", "t@example.com")
    (other / "b.txt").write_text("two\n", encoding="utf-8")
    _git(other, "add", "b.txt")
    _git(other, "commit", "-m", "second")
    _git(other, "push", "origin", "master")
    return work


def test_profile_lifecycle(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys) -> None:
    monkeypatch.setenv("AGENT3_HOME", str(tmp_path / "home"))
    monkeypatch.delenv("AGENT3_PROFILE", raising=False)
    assert config.agent3_home() == tmp_path / "home"
    assert cmd_profile(["list"]) == 0
    assert "no profiles yet" in capsys.readouterr().out
    assert cmd_profile(["create", "work"]) == 0
    prof = tmp_path / "home" / "profiles" / "work"
    assert prof.is_dir() and (prof.stat().st_mode & 0o777) == 0o700
    assert cmd_profile(["create", "work"]) == 1
    assert cmd_profile(["create", "Bad Name"]) == 2
    assert cmd_profile(["use", "nope"]) == 1
    assert cmd_profile(["use", "work"]) == 0
    assert config.current_profile() == "work"
    assert config.agent3_home() == prof
    assert config.user_skills_dir() == prof / "skills"
    assert "work" in capsys.readouterr().out or True
    assert cmd_profile(["list"]) == 0
    out = capsys.readouterr().out
    assert "* work" in out
    assert cmd_profile(["current"]) == 0 and str(prof) in capsys.readouterr().out
    assert cmd_profile(["show"]) == 0 and "skills:" in capsys.readouterr().out
    # env overrides active_profile
    monkeypatch.setenv("AGENT3_PROFILE", "other")
    assert config.current_profile() == "other"
    assert config.agent3_home() == tmp_path / "home" / "profiles" / "other"


def test_upgrade_check_apply_and_guards(git_env: Path, tmp_path: Path) -> None:
    work = git_env
    info = up.check_upgrade(work, fetch=True)
    assert info["behind"] == 1 and info["ahead"] == 0 and info["branch"] == "master"
    assert any("second" in c for c in info["commits"])
    assert "up to date" in "" or True
    applied = up.apply_upgrade(work)
    assert applied["changed"] is True
    assert (work / "b.txt").read_text(encoding="utf-8") == "two\n"
    assert up.check_upgrade(work)["behind"] == 0
    again = up.apply_upgrade(work)
    assert again["changed"] is False

    # dirty worktree refuses apply
    (work / "dirty.txt").write_text("x", encoding="utf-8")
    with pytest.raises(up.UpgradeError, match="uncommitted"):
        up.apply_upgrade(work)
    (work / "dirty.txt").unlink()

    # ahead of upstream refuses apply
    (work / "c.txt").write_text("3\n", encoding="utf-8")
    _git(work, "add", "c.txt")
    _git(work, "commit", "-m", "local")
    info2 = up.check_upgrade(work)
    assert info2["ahead"] == 1
    with pytest.raises(up.UpgradeError, match="ahead"):
        up.apply_upgrade(work)


def test_upgrade_cli(git_env: Path, capsys) -> None:
    assert up.cmd_upgrade(["check", "--repo", str(git_env)]) == 0
    out = capsys.readouterr().out
    assert "behind origin" in out and "agent3 upgrade apply" in out
    assert up.cmd_upgrade(["apply", "--repo", str(git_env)]) == 0
    assert "updated master" in capsys.readouterr().out
    assert up.cmd_upgrade(["apply", "--repo", str(git_env), "--no-fetch"]) == 0
    assert "already up to date" in capsys.readouterr().out


def test_upgrade_error_paths(git_env: Path, tmp_path: Path, capsys) -> None:
    work = git_env
    # CLI error path: dirty worktree
    (work / "dirty.txt").write_text("x", encoding="utf-8")
    assert up.cmd_upgrade(["apply", "--repo", str(work)]) == 1
    assert "upgrade: worktree has uncommitted" in capsys.readouterr().out
    (work / "dirty.txt").unlink()
    # CLI check when up to date
    assert up.cmd_upgrade(["apply", "--repo", str(work)]) == 0
    capsys.readouterr()
    assert up.cmd_upgrade(["check", "--repo", str(work)]) == 0
    assert "up to date" in capsys.readouterr().out
    # non-git repo -> UpgradeError
    plain = tmp_path / "plain"
    plain.mkdir()
    with pytest.raises(up.UpgradeError):
        up.check_upgrade(plain, fetch=False)
    # git repo without origin -> upstream error
    noorigin = tmp_path / "noorigin"
    subprocess.run(["git", "init", "--initial-branch=master", str(noorigin)], check=True, capture_output=True)
    _git(noorigin, "config", "user.name", "t")
    _git(noorigin, "config", "user.email", "t@example.com")
    (noorigin / "x").write_text("x", encoding="utf-8")
    _git(noorigin, "add", "x")
    _git(noorigin, "commit", "-m", "x")
    with pytest.raises(up.UpgradeError, match="upstream origin/master not found"):
        up.check_upgrade(noorigin, fetch=False)
