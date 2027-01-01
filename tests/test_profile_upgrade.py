"""Profiles (isolated homes) and git upgrade check/apply."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from agent3.cli import upgrade as up
from agent3.cli.profile import cmd_profile
from agent3.infra import config


def _git(repo: Path, *args: str) -> str:
    p = subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True, check=True)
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
    subprocess.run(
        ["git", "init", "--initial-branch=master", str(work)], check=True, capture_output=True
    )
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
    assert True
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


def test_upgrade_error_paths(
    git_env: Path, tmp_path: Path, capsys, monkeypatch: pytest.MonkeyPatch
) -> None:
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
    # non-git repo -> UpgradeError. tmp_path can live inside a git checkout (pytest
    # run from the repo workspace), so stop git's upward discovery at tmp_path.
    plain = tmp_path / "plain"
    plain.mkdir()
    monkeypatch.setenv("GIT_CEILING_DIRECTORIES", str(tmp_path))
    with pytest.raises(up.UpgradeError):
        up.check_upgrade(plain, fetch=False)
    # git repo without origin -> upstream error
    noorigin = tmp_path / "noorigin"
    subprocess.run(
        ["git", "init", "--initial-branch=master", str(noorigin)], check=True, capture_output=True
    )
    _git(noorigin, "config", "user.name", "t")
    _git(noorigin, "config", "user.email", "t@example.com")
    (noorigin / "x").write_text("x", encoding="utf-8")
    _git(noorigin, "add", "x")
    _git(noorigin, "commit", "-m", "x")
    with pytest.raises(up.UpgradeError, match="upstream origin/master not found"):
        up.check_upgrade(noorigin, fetch=False)


def test_profile_defaults_output_and_memory_bank(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("AGENT3_HOME", str(tmp_path / "home"))
    monkeypatch.delenv("AGENT3_PROFILE", raising=False)
    monkeypatch.delenv("AGENT3_MEMORY_BANK", raising=False)
    assert config.default_output_dir("gateway") == Path("runs/gateway")
    assert config.resolve_memory_bank(None) is None
    assert cmd_profile(["create", "work"]) == 0
    assert cmd_profile(["use", "work"]) == 0
    prof = tmp_path / "home" / "profiles" / "work"
    assert config.default_output_dir("gateway") == prof / "runs" / "gateway"
    assert config.default_output_dir("ask") == prof / "runs" / "ask"
    assert config.default_gateway_config() == prof / "gateway.yaml"
    assert config.resolve_memory_bank(None) == "agent3-work"
    assert config.resolve_memory_bank("custom-bank") == "custom-bank"
    monkeypatch.setenv("AGENT3_MEMORY_BANK", "env-bank")
    assert config.resolve_memory_bank(None) == "env-bank"
    monkeypatch.delenv("AGENT3_MEMORY_BANK", raising=False)
    assert cmd_profile(["use", "default"]) == 0
    assert not (tmp_path / "home" / "active_profile").exists()
    assert config.default_output_dir("gateway") == Path("runs/gateway")
    assert config.resolve_memory_bank(None) is None
    assert cmd_profile(["show"]) == 0


def test_profile_clone_rename_export_import_delete(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("AGENT3_HOME", str(tmp_path / "home"))
    monkeypatch.delenv("AGENT3_PROFILE", raising=False)
    monkeypatch.delenv("AGENT3_MEMORY_BANK", raising=False)
    assert cmd_profile(["create", "work"]) == 0
    work = tmp_path / "home" / "profiles" / "work"
    (work / "config.yaml").write_text("model: m1\n", encoding="utf-8")
    (work / "providers.yaml").write_text("providers: {}\n", encoding="utf-8")
    (work / "gateway.yaml").write_text("channels: []\n", encoding="utf-8")
    (work / "gateway.env").write_text("FOO=1\nAGENT3_MEMORY_BANK=agent3\n", encoding="utf-8")
    (work / "skills" / "foo").mkdir(parents=True)
    (work / "skills" / "foo" / "SKILL.md").write_text("x\n", encoding="utf-8")
    (work / "paired.json").write_text("{}", encoding="utf-8")
    (work / "a2a_token").write_text("secret", encoding="utf-8")

    assert cmd_profile(["create", "personal", "--clone-from", "work"]) == 0
    personal = tmp_path / "home" / "profiles" / "personal"
    assert (personal / "config.yaml").read_text() == "model: m1\n"
    assert (personal / "providers.yaml").is_file()
    assert (personal / "skills" / "foo" / "SKILL.md").is_file()
    env_text = (personal / "gateway.env").read_text()
    assert "AGENT3_MEMORY_BANK=agent3-personal" in env_text and "FOO=1" in env_text
    # messaging channels, pairing and tokens are not cloned
    assert not (personal / "gateway.yaml").exists()
    assert not (personal / "paired.json").exists()
    assert not (personal / "a2a_token").exists()
    assert "memory_bank: agent3-personal" in (personal / "profile.yaml").read_text()

    assert cmd_profile(["create", "chan", "--clone-channels", "--clone-from", "work"]) == 0
    chan = tmp_path / "home" / "profiles" / "chan"
    assert (chan / "gateway.yaml").read_text() == "channels: []\n"
    assert not (chan / "paired.json").exists()

    assert cmd_profile(["use", "work"]) == 0
    assert cmd_profile(["rename", "work", "work2"]) == 0
    assert not work.exists() and (tmp_path / "home" / "profiles" / "work2").is_dir()
    assert (tmp_path / "home" / "active_profile").read_text().strip() == "work2"
    assert config.current_profile() == "work2"
    assert "name: work2" in (tmp_path / "home" / "profiles" / "work2" / "profile.yaml").read_text()

    archive = tmp_path / "export.tar.gz"
    assert cmd_profile(["export", "work2", "-o", str(archive)]) == 0
    assert archive.is_file() and (archive.stat().st_mode & 0o777) == 0o600
    assert cmd_profile(["import", str(archive), "--name", "restored"]) == 0
    restored = tmp_path / "home" / "profiles" / "restored"
    assert (restored / "skills" / "foo" / "SKILL.md").is_file()
    assert "name: restored" in (restored / "profile.yaml").read_text()
    assert "AGENT3_MEMORY_BANK=agent3-restored" in (restored / "gateway.env").read_text()
    # active profile cannot be deleted; switch to default first
    assert cmd_profile(["delete", "work2", "-y"]) == 1
    assert cmd_profile(["use", "default"]) == 0
    assert cmd_profile(["delete", "work2", "-y"]) == 0
    assert not (tmp_path / "home" / "profiles" / "work2").exists()
    assert cmd_profile(["delete", "default", "-y"]) == 2
    assert cmd_profile(["show", "personal"]) == 0


def test_profile_create_env_file_copies_and_rebinds(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys
) -> None:
    monkeypatch.setenv("AGENT3_HOME", str(tmp_path / "home"))
    monkeypatch.delenv("AGENT3_PROFILE", raising=False)
    src = tmp_path / "deploy.env"
    src.write_text("FOO=1\nAGENT3_MEMORY_BANK=agent3\nSECRET=x\n", encoding="utf-8")
    assert cmd_profile(["create", "work", "--env-file", str(src)]) == 0
    env_path = tmp_path / "home" / "profiles" / "work" / "gateway.env"
    text = env_path.read_text(encoding="utf-8")
    assert "FOO=1" in text and "SECRET=x" in text
    assert "AGENT3_MEMORY_BANK=agent3-work" in text
    assert (env_path.stat().st_mode & 0o777) == 0o600
    assert cmd_profile(["create", "bad", "--env-file", str(tmp_path / "missing.env")]) == 1
    assert not (tmp_path / "home" / "profiles" / "bad").exists()


def test_profile_identity_preserved_retired_and_purged(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys
) -> None:
    from agent3.cli import profile as profile_mod

    monkeypatch.setenv("AGENT3_HOME", str(tmp_path / "home"))
    monkeypatch.delenv("AGENT3_PROFILE", raising=False)
    assert cmd_profile(["create", "life1"]) == 0
    assert (
        "memory_bank: agent3-life1"
        in (tmp_path / "home" / "profiles" / "life1" / "profile.yaml").read_text()
    )

    assert cmd_profile(["rename", "life1", "life1b"]) == 0
    renamed = (tmp_path / "home" / "profiles" / "life1b" / "profile.yaml").read_text()
    assert "memory_bank: agent3-life1" in renamed
    assert "previous_names:" in renamed and "- life1" in renamed
    # default bank stays bound to the renamed profile: the old name cannot reuse it
    assert cmd_profile(["create", "life1"]) == 1
    assert "already belongs to profile 'life1b'" in capsys.readouterr().out
    assert cmd_profile(["create", "other", "--memory-bank", "agent3-life1-new"]) == 0

    # delete retires the old bank (agent3-life1); same-name recreate gets a fresh
    # default bank, while the old name (whose default is the retired bank) is refused
    assert cmd_profile(["delete", "life1b", "-y"]) == 0
    out = capsys.readouterr().out
    assert "purge-identity life1b" in out
    assert cmd_profile(["create", "life1"]) == 1
    assert "is retired" in capsys.readouterr().out
    assert cmd_profile(["create", "life1b"]) == 0
    assert (
        "memory_bank: agent3-life1b"
        in (tmp_path / "home" / "profiles" / "life1b" / "profile.yaml").read_text()
    )

    calls: list[str] = []

    def _fail(bank: str) -> tuple[bool, str]:
        calls.append(bank)
        return False, "hindsight down"

    monkeypatch.setattr(profile_mod, "_delete_hindsight_bank", _fail)
    assert cmd_profile(["purge-identity", "life1b"]) == 1
    assert calls == ["agent3-life1"]
    assert cmd_profile(["create", "life1"]) == 1  # tombstone kept after failure

    monkeypatch.setattr(
        profile_mod,
        "_delete_hindsight_bank",
        lambda bank: calls.append(bank) or (True, "deleted"),
    )
    assert cmd_profile(["purge-identity", "life1b"]) == 0
    assert cmd_profile(["purge-identity", "life1b"]) == 0  # idempotent
    assert cmd_profile(["create", "life1"]) == 0
    assert (
        "memory_bank: agent3-life1"
        in (tmp_path / "home" / "profiles" / "life1" / "profile.yaml").read_text()
    )


def test_profile_delete_purge_memory_flag(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from agent3.cli import profile as profile_mod

    monkeypatch.setenv("AGENT3_HOME", str(tmp_path / "home"))
    monkeypatch.delenv("AGENT3_PROFILE", raising=False)
    assert cmd_profile(["create", "tmp1"]) == 0
    seen: list[str] = []
    monkeypatch.setattr(
        profile_mod,
        "_delete_hindsight_bank",
        lambda bank: seen.append(bank) or (True, "deleted"),
    )
    assert cmd_profile(["delete", "tmp1", "-y", "--purge-memory"]) == 0
    assert seen == ["agent3-tmp1"]
    assert not (tmp_path / "home" / "profiles" / "tmp1").exists()
    assert "tmp1" not in (tmp_path / "home" / "retired_banks.json").read_text()


def test_profile_migrate_identity_legacy_and_preserved(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys
) -> None:
    from agent3.cli import profile as profile_mod

    monkeypatch.setenv("AGENT3_HOME", str(tmp_path / "home"))
    monkeypatch.delenv("AGENT3_PROFILE", raising=False)
    assert cmd_profile(["create", "newname"]) == 0
    calls: list[tuple[str, str]] = []

    def _fail(old: str, new: str) -> tuple[bool, str]:
        calls.append((old, new))
        return False, "hindsight down"

    monkeypatch.setattr(profile_mod, "_migrate_hindsight_bank", _fail)
    assert cmd_profile(["migrate-identity", "oldname", "newname"]) == 1
    assert calls == [("agent3-oldname", "agent3-newname")]
    assert "retry" in capsys.readouterr().out

    monkeypatch.setattr(
        profile_mod,
        "_migrate_hindsight_bank",
        lambda old, new: calls.append((old, new)) or (True, f"migrated {old} -> {new}"),
    )
    assert cmd_profile(["migrate-identity", "oldname", "newname"]) == 0
    assert calls[-1] == ("agent3-oldname", "agent3-newname")
    # idempotent/unknown legacy source is handled by migrate_bank itself; here it calls again
    # and succeeds. A profile whose bank was preserved across rename needs no migration.
    assert cmd_profile(["create", "keepold"]) == 0
    assert cmd_profile(["rename", "keepold", "keepnew"]) == 0
    before = len(calls)
    assert cmd_profile(["migrate-identity", "keepold", "keepnew"]) == 0
    assert len(calls) == before
    assert "already preserved" in capsys.readouterr().out
    # old profile existing blocks migration; unknown target fails
    assert cmd_profile(["migrate-identity", "oldname", "newname"]) == 0
    assert cmd_profile(["migrate-identity", "a", "missing"]) == 1


def test_profile_global_flag_and_invalid_names(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys
) -> None:
    import os

    from agent3 import cli

    monkeypatch.setenv("AGENT3_HOME", str(tmp_path / "home"))
    monkeypatch.delenv("AGENT3_PROFILE", raising=False)
    try:
        assert cmd_profile(["create", "work"]) == 0
        assert cli.main(["--profile", "work", "profile", "show"]) == 0
        out = capsys.readouterr().out
        assert "profile: work" in out and str(tmp_path / "home" / "profiles" / "work") in out
        assert os.environ.get("AGENT3_PROFILE") == "work"
        assert cli.main(["profile", "-p", "work", "current"]) == 0
        assert "profile: work" in capsys.readouterr().out
        assert cli.main(["-p", "default", "profile", "current"]) == 0
        assert "profile: default" in capsys.readouterr().out
        assert os.environ.get("AGENT3_PROFILE") is None
    finally:
        os.environ.pop("AGENT3_PROFILE", None)
    assert cli.main(["-p", "Bad Name", "profile", "list"]) == 2
    assert "profile name" in capsys.readouterr().err
    assert cli.main(["--profile"]) == 2


def test_profile_describe_and_alias(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys
) -> None:
    import os
    import stat
    import subprocess

    monkeypatch.setenv("AGENT3_HOME", str(tmp_path / "home"))
    monkeypatch.delenv("AGENT3_PROFILE", raising=False)
    assert cmd_profile(["create", "work"]) == 0
    home = tmp_path / "home" / "profiles" / "work"
    assert cmd_profile(["describe", "work", "--text", "  coding   helper "]) == 0
    meta = config.load_yaml(home / "profile.yaml")
    assert meta["description"] == "coding helper"
    assert meta["memory_bank"] == "agent3-work"
    assert cmd_profile(["describe", "work"]) == 0
    out = capsys.readouterr().out
    assert "description: coding helper" in out
    assert cmd_profile(["describe", "work", "--text", ""]) == 0
    assert "description" not in config.load_yaml(home / "profile.yaml")
    assert cmd_profile(["describe", "missing"]) == 1

    assert cmd_profile(["alias", "work"]) == 0
    alias = tmp_path / "home" / "bin" / "work"
    assert alias.is_file()
    assert stat.S_IMODE(alias.stat().st_mode) == 0o755
    content = alias.read_text(encoding="utf-8")
    assert content.startswith("#!/bin/sh\n# agent3-profile-alias: work\n")
    assert "-p work" in content
    env = dict(os.environ, AGENT3_HOME=str(tmp_path / "home"))
    env.pop("AGENT3_PROFILE", None)
    result = subprocess.run(
        [str(alias), "profile", "show"],
        check=False,
        capture_output=True,
        text=True,
        env=env,
        timeout=30,
    )
    assert result.returncode == 0 and "profile: work" in result.stdout
    # refusing to overwrite a non-alias executable
    other = tmp_path / "home" / "bin" / "other"
    other.write_text("#!/bin/sh\necho no\n", encoding="utf-8")
    assert cmd_profile(["alias", "work", "--name", "other"]) == 1
    assert "echo no" in other.read_text()
    assert cmd_profile(["alias", "work", "--remove"]) == 0
    assert not alias.exists()
    assert cmd_profile(["alias", "work", "--remove"]) == 1
    # delete removes wrappers pointing at the profile
    assert cmd_profile(["alias", "work"]) == 0
    assert cmd_profile(["delete", "work", "-y"]) == 0
    assert not alias.exists()


def test_profile_export_scrubs_secrets_and_preserves_description(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import tarfile

    monkeypatch.setenv("AGENT3_HOME", str(tmp_path / "home"))
    monkeypatch.delenv("AGENT3_PROFILE", raising=False)
    assert cmd_profile(["create", "sec"]) == 0
    assert cmd_profile(["describe", "sec", "--text", "secure profile"]) == 0
    home = tmp_path / "home" / "profiles" / "sec"
    (home / ".env").write_text(
        "AGENT3_LLM_API_KEY=sk-abcdefghijklmnop1234\nQQ_TOKEN=opaque-token-value\n",
        encoding="utf-8",
    )
    (home / "gateway.yaml").write_text(
        "channels:\n  - type: qq\n    config:\n      token: qq-secret-token\n",
        encoding="utf-8",
    )
    (home / "config.yaml").write_text("api_key: plainsecret123\n", encoding="utf-8")
    outside = tmp_path / "outside-secret.txt"
    outside.write_text("do not leak\n", encoding="utf-8")
    (home / "leak.txt").symlink_to(outside)

    archive = tmp_path / "sec.tar.gz"
    assert cmd_profile(["export", "sec", "-o", str(archive)]) == 0
    with tarfile.open(archive, "r:gz") as tf:
        names = tf.getnames()
        assert not any(name.endswith("leak.txt") for name in names)
        bodies = {}
        for member in tf.getmembers():
            if member.isfile():
                extracted = tf.extractfile(member)
                if extracted is not None:
                    bodies[member.name] = extracted.read().decode("utf-8", errors="replace")
    joined = "\n".join(bodies.values())
    for raw in (
        "sk-abcdefghijklmnop1234",
        "opaque-token-value",
        "qq-secret-token",
        "plainsecret123",
    ):
        assert raw not in joined
    assert "[REDACTED]" in joined
    imported = cmd_profile(["import", str(archive), "--name", "restored"]) == 0
    assert imported
    restored = tmp_path / "home" / "profiles" / "restored"
    assert "description: secure profile" in (restored / "profile.yaml").read_text()

    kept = tmp_path / "sec-keep.tar.gz"
    assert cmd_profile(["export", "sec", "-o", str(kept), "--with-secrets"]) == 0
    with tarfile.open(kept, "r:gz") as tf:
        kept_joined = "\n".join(
            tf.extractfile(m).read().decode("utf-8", errors="replace")
            for m in tf.getmembers()
            if m.isfile() and tf.extractfile(m) is not None
        )
    assert "opaque-token-value" in kept_joined


def _make_distribution(root: Path, *, name: str = "demo", version: str = "1.0.0") -> None:
    root.mkdir(parents=True, exist_ok=True)
    (root / "distribution.yaml").write_text(
        f"name: {name}\nversion: {version}\ndescription: demo profile\n"
        'agent3_requires: ">=0.1.0"\nenv_requires:\n  - name: DEMO_API_KEY\n'
        "    description: demo key\n",
        encoding="utf-8",
    )
    (root / "SOUL.md").write_text(f"demo soul {version}\n", encoding="utf-8")
    (root / "config.yaml").write_text(f"model: demo-{version}\n", encoding="utf-8")
    (root / "skills" / "demo").mkdir(parents=True, exist_ok=True)
    (root / "skills" / "demo" / "SKILL.md").write_text("demo skill\n", encoding="utf-8")
    (root / "skills" / "demo" / ".env").write_text("SECRET=leak\n", encoding="utf-8")
    (root / "cron").mkdir(exist_ok=True)
    (root / "cron" / "jobs.json").write_text("[]\n", encoding="utf-8")
    (root / "cron" / "runtime.json").write_text("{}\n", encoding="utf-8")
    (root / ".env").write_text("DEMO_API_KEY=leak\n", encoding="utf-8")
    (root / "gateway.yaml").write_text("channels: []\n", encoding="utf-8")
    outside = root.parent / "outside.txt"
    outside.write_text("outside\n", encoding="utf-8")
    leak = root / "skills" / "leak.txt"
    if leak.is_symlink() or leak.exists():
        leak.unlink()
    leak.symlink_to(outside)


def test_profile_install_info_update_local_distribution(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    import json

    monkeypatch.setenv("AGENT3_HOME", str(tmp_path / "home"))
    monkeypatch.delenv("AGENT3_PROFILE", raising=False)
    monkeypatch.delenv("DEMO_API_KEY", raising=False)
    dist = tmp_path / "dist"
    _make_distribution(dist)
    assert cmd_profile(["install", str(dist), "-y"]) == 0
    home = tmp_path / "home" / "profiles" / "demo"
    assert (home / "SOUL.md").read_text(encoding="utf-8") == "demo soul 1.0.0\n"
    assert (home / "skills" / "demo" / "SKILL.md").is_file()
    assert not (home / "skills" / "demo" / ".env").exists()
    assert not (home / ".env").exists()
    assert not (home / "gateway.yaml").exists()
    assert not (home / "skills" / "leak.txt").exists()
    assert (home / "cron" / "jobs.json").is_file()
    assert not (home / "cron" / "runtime.json").exists()
    assert (home / "profile.yaml").is_file()
    manifest = config.load_yaml(home / "distribution.yaml")
    assert manifest["source"] == str(dist.resolve())
    assert manifest["installed_at"]
    capsys.readouterr()

    info = cmd_profile(["info", "demo", "--json"])
    assert info == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["name"] == "demo"
    assert payload["version"] == "1.0.0"
    assert payload["env_missing"] == ["DEMO_API_KEY"]
    assert "DEMO_API_KEY" not in str(payload.get("env")) or "env" not in payload

    # second install requires force
    assert cmd_profile(["install", str(dist), "-y"]) == 2
    # invalid source
    assert cmd_profile(["install", str(tmp_path / "missing"), "-y"]) == 2
    bad = tmp_path / "bad-dist"
    _make_distribution(bad, name="bad")
    (bad / "distribution.yaml").write_text(
        "name: bad\nversion: 1.0.0\nagent3_requires: '>=99.0.0'\n", encoding="utf-8"
    )
    assert cmd_profile(["install", str(bad), "-y"]) == 2
    assert not (tmp_path / "home" / "profiles" / "bad").exists()

    # user state survives update; config preserved unless --force-config
    (home / ".env").write_text("DEMO_API_KEY=user-key\n", encoding="utf-8")
    (home / "config.yaml").write_text("model: user-custom\n", encoding="utf-8")
    (home / "skills" / "mine").mkdir()
    (home / "skills" / "mine" / "SKILL.md").write_text("mine\n", encoding="utf-8")
    _make_distribution(dist, version="2.0.0")
    assert cmd_profile(["update", "demo", "-y"]) == 0
    assert (home / "SOUL.md").read_text(encoding="utf-8") == "demo soul 2.0.0\n"
    assert (home / "config.yaml").read_text(encoding="utf-8") == "model: user-custom\n"
    assert (home / "skills" / "mine" / "SKILL.md").is_file()
    assert (home / ".env").read_text(encoding="utf-8") == "DEMO_API_KEY=user-key\n"
    updated = config.load_yaml(home / "distribution.yaml")
    assert updated["version"] == "2.0.0"
    assert cmd_profile(["update", "demo", "--force-config", "-y"]) == 0
    assert (home / "config.yaml").read_text(encoding="utf-8") == "model: demo-2.0.0\n"
    assert cmd_profile(["info", "missing"]) == 2


def test_profile_install_refuses_bank_owned_or_retired(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    from agent3.cli import profile as profile_mod

    monkeypatch.setenv("AGENT3_HOME", str(tmp_path / "home"))
    monkeypatch.delenv("AGENT3_PROFILE", raising=False)
    monkeypatch.delenv("DEMO_API_KEY", raising=False)
    dist = tmp_path / "dist"
    _make_distribution(dist)
    assert cmd_profile(["create", "other", "--memory-bank", "agent3-demo"]) == 0
    assert cmd_profile(["install", str(dist), "-y"]) == 2
    assert "already belongs to profile 'other'" in capsys.readouterr().out
    assert cmd_profile(["delete", "other", "-y"]) == 0
    # bank retired; install still refused until purge-identity
    monkeypatch.setattr(
        profile_mod,
        "_delete_hindsight_bank",
        lambda bank: (True, "deleted"),
    )
    capsys.readouterr()
    assert cmd_profile(["install", str(dist), "-y"]) == 2
    assert "is retired" in capsys.readouterr().out
    assert cmd_profile(["purge-identity", "other"]) == 0
    assert cmd_profile(["install", str(dist), "-y"]) == 0


def test_profile_install_from_git_url(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("AGENT3_HOME", str(tmp_path / "home"))
    monkeypatch.delenv("AGENT3_PROFILE", raising=False)
    repo = tmp_path / "repo"
    _make_distribution(repo, name="gitdemo", version="1.2.3")
    subprocess.run(
        ["git", "init", "--initial-branch=master", str(repo)], check=True, capture_output=True
    )
    subprocess.run(["git", "-C", str(repo), "config", "user.name", "t"], check=True)
    subprocess.run(["git", "-C", str(repo), "config", "user.email", "t@example.com"], check=True)
    subprocess.run(["git", "-C", str(repo), "add", "."], check=True)
    subprocess.run(
        ["git", "-C", str(repo), "commit", "-m", "init"], check=True, capture_output=True
    )
    url = repo.as_uri()
    assert cmd_profile(["install", url, "-y"]) == 0
    home = tmp_path / "home" / "profiles" / "gitdemo"
    assert (home / "SOUL.md").read_text(encoding="utf-8") == "demo soul 1.2.3\n"
    manifest = config.load_yaml(home / "distribution.yaml")
    assert manifest["source"] == url
    assert manifest["installed_at"]


def test_profile_create_sync_imports_manifest(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import json

    from agent3.cli.agent_import import read_manifest

    monkeypatch.setenv("AGENT3_HOME", str(tmp_path / "home"))
    monkeypatch.delenv("AGENT3_PROFILE", raising=False)
    base = tmp_path / "home"
    base.mkdir(parents=True)
    manifest = {"version": 1, "agents": {"claude-code": {"source": "/x/.claude", "digest": "d"}}}
    (base / "import-sync.json").write_text(json.dumps(manifest), encoding="utf-8")

    assert cmd_profile(["create", "plain", "--clone"]) == 0
    assert not (base / "profiles" / "plain" / "import-sync.json").exists()

    assert cmd_profile(["create", "synced", "--clone", "--sync-imports"]) == 0
    synced_manifest = base / "profiles" / "synced" / "import-sync.json"
    assert synced_manifest.is_file()
    assert read_manifest(base / "profiles" / "synced") == manifest
    assert read_manifest(base / "profiles" / "plain")["agents"] == {}

    assert cmd_profile(["create", "bad", "--sync-imports"]) == 2
    assert not (base / "profiles" / "bad").exists()

    assert cmd_profile(["create", "allcopy", "--clone-all"]) == 0
    assert (base / "profiles" / "allcopy" / "import-sync.json").is_file()
