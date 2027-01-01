"""Profile-scoped credentials and context-local profile home isolation."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from agent3.core import llm, profile_scope, secret_scope
from agent3.infra import config


def test_get_secret_fail_closed_in_multiplex(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DEEPSEEK_API_KEY", "launch-secret")
    secret_scope.set_multiplex_active(False)
    assert secret_scope.get_secret("DEEPSEEK_API_KEY") == "launch-secret"

    secret_scope.set_multiplex_active(True)
    try:
        with pytest.raises(secret_scope.UnscopedSecretError):
            secret_scope.get_secret("DEEPSEEK_API_KEY")
        # allowlisted process-description names still resolve
        assert secret_scope.get_secret("PATH") == os.environ.get("PATH", "")
        with secret_scope.secret_scope({"DEEPSEEK_API_KEY": "profile-secret"}):
            assert secret_scope.get_secret("DEEPSEEK_API_KEY") == "profile-secret"
            # bound scope does not fall through to launch env
            assert secret_scope.get_secret("OPENAI_API_KEY") == ""
        with pytest.raises(secret_scope.UnscopedSecretError):
            secret_scope.get_secret("DEEPSEEK_API_KEY")
    finally:
        secret_scope.set_multiplex_active(False)


def test_profile_secret_map_reads_profile_env_files(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("AGENT3_HOME", str(tmp_path / "home"))
    home = config.profiles_root() / "work"
    home.mkdir(parents=True)
    (home / ".env").write_text("DEEPSEEK_API_KEY=from-dotenv\nONLY_DOTENV=1\n", encoding="utf-8")
    (home / "gateway.env").write_text(
        "DEEPSEEK_API_KEY=from-gateway\nAGENT3_LLM_BASE_URL=https://example.test/v1\n",
        encoding="utf-8",
    )
    secret_map = config.profile_secret_map("work")
    assert secret_map["DEEPSEEK_API_KEY"] == "from-gateway"
    assert secret_map["ONLY_DOTENV"] == "1"
    assert secret_map["AGENT3_LLM_BASE_URL"] == "https://example.test/v1"
    # reading the map never mutates the process environment
    assert "ONLY_DOTENV" not in os.environ


def test_context_profile_override_moves_home_and_credentials(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("AGENT3_HOME", str(tmp_path / "home"))
    monkeypatch.delenv("AGENT3_PROFILE", raising=False)
    home = config.profiles_root() / "work"
    home.mkdir(parents=True)
    (home / "gateway.env").write_text(
        "AGENT3_LLM_API_KEY=profile-key\nAGENT3_LLM_BASE_URL=https://profile.test/v1\n",
        encoding="utf-8",
    )
    secrets_map = config.profile_secret_map("work")
    assert config.current_profile() == ""
    with profile_scope.profile_scope("work", home, secrets_map):
        assert config.current_profile() == "work"
        assert config.agent3_home() == home
        assert config.user_skills_dir() == home / "skills"
        assert secret_scope.get_secret("AGENT3_LLM_API_KEY") == "profile-key"
        creds = llm._from_env()
        assert creds is not None and creds.api_key == "profile-key"
    assert config.current_profile() == ""
    assert config.agent3_home() == tmp_path / "home"


def test_llm_resolution_skips_shared_hermes_config_in_multiplex(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("AGENT3_LLM_BASE_URL", raising=False)
    monkeypatch.delenv("AGENT3_LLM_API_KEY", raising=False)
    monkeypatch.setattr(
        config,
        "load_hermes_config",
        lambda: {
            "providers": {"deepseek": {"base_url": "https://shared", "api_key": "shared-key"}}
        },
    )
    secret_scope.set_multiplex_active(False)
    assert llm.resolve_credentials().api_key == "shared-key"
    secret_scope.set_multiplex_active(True)
    try:
        with secret_scope.secret_scope({}), pytest.raises(RuntimeError, match="No LLM credentials"):
            llm.resolve_credentials()
    finally:
        secret_scope.set_multiplex_active(False)
