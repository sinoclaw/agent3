"""Tests for the P0 infra modules: config, http, obs, store."""

from __future__ import annotations

import sys
import time
from pathlib import Path

import pytest

from agent3.infra import config, http, obs, store


def test_gateway_config_schema_errors() -> None:
    assert (
        config.GatewayConfig.from_mapping({"channels": [{"type": "qq"}]}).channels[0].type == "qq"
    )
    with pytest.raises(ValueError):
        config.GatewayConfig.from_mapping([])
    with pytest.raises(ValueError):
        config.GatewayConfig.from_mapping({"channels": []})
    with pytest.raises(ValueError):
        config.GatewayConfig.from_mapping({"channels": [{"id": "x"}]})
    with pytest.raises(ValueError):
        config.GatewayConfig.from_mapping(
            {"channels": [{"type": "qq", "id": "a"}, {"type": "qq", "id": "a"}]}
        )
    with pytest.raises(ValueError):
        config.validate_security_mode("bogus")


def test_hermes_dotenv_and_yaml_are_location_independent(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / ".env").write_text('export FOO="bar"\n# c\nBAZ=qux\n', encoding="utf-8")
    (tmp_path / "config.yaml").write_text(
        "providers:\n  deepseek:\n    api_key: k\n", encoding="utf-8"
    )
    monkeypatch.setenv("HERMES_HOME", str(tmp_path))
    monkeypatch.delenv("FOO", raising=False)
    monkeypatch.delenv("BAZ", raising=False)
    monkeypatch.delenv("AGENT3_HERMES_CONFIG", raising=False)
    monkeypatch.delenv("AGENT3_HERMES_ENV", raising=False)
    assert config.hermes_dotenv("FOO") == "bar"
    assert config.hermes_dotenv("BAZ") == "qux"
    assert config.hermes_dotenv("MISSING") == ""
    assert config.load_hermes_config()["providers"]["deepseek"]["api_key"] == "k"


def test_http_retries_get_on_503_and_raises(monkeypatch: pytest.MonkeyPatch) -> None:
    import httpx

    calls = {"n": 0}

    class FakeClient:
        def __init__(self, *a, **kw):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def request(self, method, url, **kw):
            calls["n"] += 1
            req = httpx.Request(method, url)
            return httpx.Response(503 if calls["n"] < 3 else 200, text="ok", request=req)

    monkeypatch.setattr(httpx, "Client", FakeClient)
    resp = http.get("http://example.invalid/x", backoff=0)
    assert resp.status_code == 200 and calls["n"] == 3

    calls["n"] = 0
    with pytest.raises(http.HttpError) as ei:
        http.get("http://example.invalid/x", retries=0, backoff=0)
    assert ei.value.status == 503

    # POST is not retried by default (a retry may duplicate a side effect)
    calls["n"] = 0
    with pytest.raises(http.HttpError):
        http.post("http://example.invalid/x", json={}, backoff=0)
    assert calls["n"] == 1


def test_obs_events_are_scoped_to_session(tmp_path: Path) -> None:
    other = tmp_path / "other"
    token = obs.set_session_dir(tmp_path)
    try:
        obs.record("turn", turn=1, prompt_tokens=10)
        obs.record("tool", tool="execute", decision="allow")
    finally:
        obs.reset(token)
    obs.record("turn", turn=99)  # unbound: dropped
    rows = obs.read_events(tmp_path)
    assert [r["kind"] for r in rows] == ["turn", "tool"]
    assert obs.summarize(tmp_path)["tokens"]["prompt_tokens"] == 10
    assert obs.read_events(other) == []


def test_store_history_roundtrip_keeps_tool_calls(tmp_path: Path) -> None:
    from langchain_core.messages import AIMessage, HumanMessage, ToolMessage

    msgs = [
        HumanMessage(content="hi"),
        AIMessage(
            content="", tool_calls=[{"name": "execute", "args": {"command": "ls"}, "id": "c1"}]
        ),
        ToolMessage(content="out", tool_call_id="c1", name="execute"),
        AIMessage(content="done"),
    ]
    store.append_messages(tmp_path, msgs)
    loaded = store.load_history(tmp_path)
    assert [type(m).__name__ for m in loaded] == [
        "HumanMessage",
        "AIMessage",
        "ToolMessage",
        "AIMessage",
    ]
    assert loaded[1].tool_calls[0]["name"] == "execute"
    # transcript fallback still works for legacy sessions
    legacy = tmp_path / "legacy"
    legacy.mkdir()
    store.append_transcript(legacy, 1, "u", "a")
    assert [m["role"] for m in store.load_history(legacy)] == ["user", "assistant"]


def test_store_tolerant_of_corrupt_lines_and_prune(tmp_path: Path) -> None:
    p = tmp_path / "x.jsonl"
    store.append_jsonl(p, {"a": 1})
    with p.open("a", encoding="utf-8") as fh:
        fh.write("{broken line\n")
    store.append_jsonl(p, {"a": 2})
    assert [r["a"] for r in store.read_jsonl(p)] == [1, 2]

    old = tmp_path / "sessions" / "old"
    old.mkdir(parents=True)
    (old / "f").write_text("x")
    os_time = time.time() - 10 * 86400
    import os

    os.utime(old / "f", (os_time, os_time))
    fresh = tmp_path / "sessions" / "fresh"
    fresh.mkdir(parents=True)
    (fresh / "f").write_text("y")
    removed = store.prune_sessions(tmp_path / "sessions", older_than_days=5)
    assert removed == [old] and fresh.exists()


def test_repo_root_and_self_dir_resolve_to_checkout() -> None:
    """Path-depth regression guard: config.py moved deeper must still find the repo root."""
    assert (config.REPO_ROOT / "pyproject.toml").is_file()
    assert (config.REPO_ROOT / "src" / "agent3").is_dir()
    assert (config.DEFAULT_SELF_DIR / "systemprompt.md").is_file()
    assert (config.REPO_ROOT / "self") == config.DEFAULT_SELF_DIR
    assert (config.DEFAULT_BUNDLED_SKILLS_DIR / "self-modify" / "SKILL.md").is_file()
    assert config.DEFAULT_BUNDLED_SKILLS_DIR == config.REPO_ROOT / "skills"
    assert not (config.DEFAULT_SELF_DIR / "skills").exists()


def test_bundled_skills_resolution_and_wheel_fallback(tmp_path, monkeypatch) -> None:
    assert config.bundled_skills_dir() == config.DEFAULT_BUNDLED_SKILLS_DIR
    assert config.bundled_skills_dir(config.DEFAULT_SELF_DIR) == config.DEFAULT_BUNDLED_SKILLS_DIR
    legacy = tmp_path / "legacy-self"
    (legacy / "skills" / "x").mkdir(parents=True)
    assert config.bundled_skills_dir(legacy) == legacy / "skills"
    monkeypatch.delenv("AGENT3_BUNDLED_SKILLS_DIR", raising=False)
    monkeypatch.setattr(config, "REPO_ROOT", tmp_path / "no-checkout")
    monkeypatch.setattr(sys, "prefix", str(tmp_path / "prefix"))
    assert config._default_bundled_skills_dir() == (
        tmp_path / "prefix" / "share" / "agent3" / "skills"
    )
    custom = tmp_path / "custom-skills"
    monkeypatch.setenv("AGENT3_BUNDLED_SKILLS_DIR", str(custom))
    assert config._default_bundled_skills_dir() == custom
