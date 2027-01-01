"""Builtin claude_code plugin: opt-in, native agent3 provider mapping, SDK contract."""

from __future__ import annotations

import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from agent3.core.hooks import load_plugin_apis


def _load_plugin():
    import importlib

    return importlib.import_module("agent3.builtin_plugins.claude_code")


_CC = _load_plugin()


@pytest.fixture()
def isolated_provider_home(tmp_path: Path, monkeypatch) -> Path:
    monkeypatch.setenv("AGENT3_HOME", str(tmp_path))
    monkeypatch.delenv("AGENT3_PROVIDERS_FILE", raising=False)
    monkeypatch.delenv("AGENT3_CONFIG_FILE", raising=False)
    monkeypatch.delenv("AGENT3_MODEL", raising=False)
    monkeypatch.delenv("AGENT3_PROVIDER", raising=False)
    monkeypatch.delenv("AGENT3_CLAUDE_CODE_MODEL", raising=False)
    monkeypatch.delenv("AGENT3_CLAUDE_CODE_BASE_URL", raising=False)
    for key in ("DEEPSEEK_API_KEY", "ANTHROPIC_API_KEY", "GEMINI_API_KEY"):
        monkeypatch.delenv(key, raising=False)
    return tmp_path


def test_plugin_registers_only_when_enabled(monkeypatch) -> None:
    monkeypatch.delenv("AGENT3_CLAUDE_CODE", raising=False)
    apis = load_plugin_apis(None, kinds=("builtin",))
    names = {getattr(t, "name", "") for api in apis for t in api.tools}
    assert "claude_code" not in names

    monkeypatch.setenv("AGENT3_CLAUDE_CODE", "1")
    apis = load_plugin_apis(None, kinds=("builtin",))
    tools = [t for api in apis for t in api.tools if getattr(t, "name", "") == "claude_code"]
    assert len(tools) == 1
    assert "Claude Agent SDK" in (tools[0].description or "")


def test_deepseek_reuses_agent3_config_with_anthropic_endpoint(
    isolated_provider_home: Path, monkeypatch
) -> None:
    monkeypatch.setenv("AGENT3_PROVIDER_DEEPSEEK_API_KEY", "ds-key")
    cfg = _CC.resolve_claude_provider("deepseek/deepseek-flash")
    assert cfg.provider == "deepseek"
    assert cfg.model_id == "deepseek-flash"
    assert cfg.base_url == "https://api.deepseek.com/anthropic"
    assert cfg.auth_env == "ANTHROPIC_AUTH_TOKEN"
    env = _CC.build_sdk_env(cfg)
    assert env["ANTHROPIC_BASE_URL"] == "https://api.deepseek.com/anthropic"
    assert env["ANTHROPIC_AUTH_TOKEN"] == "ds-key"
    assert "ANTHROPIC_API_KEY" not in env
    assert env["ANTHROPIC_MODEL"] == "deepseek-flash"
    assert env["ANTHROPIC_DEFAULT_SONNET_MODEL"] == "deepseek-flash"
    assert env["CLAUDE_CODE_SUBAGENT_MODEL"] == "deepseek-flash"


def test_anthropic_native_provider(isolated_provider_home: Path, monkeypatch) -> None:
    monkeypatch.setenv("ANTHROPIC_API_KEY", "ak")
    cfg = _CC.resolve_claude_provider("anthropic/claude-sonnet-4")
    assert cfg.provider == "anthropic" and cfg.model_id == "claude-sonnet-4"
    assert cfg.base_url == "https://api.anthropic.com"
    assert cfg.auth_env == "ANTHROPIC_API_KEY"
    env = _CC.build_sdk_env(cfg)
    assert env["ANTHROPIC_API_KEY"] == "ak"
    assert "ANTHROPIC_AUTH_TOKEN" not in env
    assert "CLAUDE_CODE_SUBAGENT_MODEL" not in env


def test_custom_openai_provider_requires_anthropic_endpoint(
    isolated_provider_home: Path, monkeypatch
) -> None:
    (isolated_provider_home / "providers.yaml").write_text(
        "providers:\n"
        "  acme:\n"
        "    base_url: https://acme.example/v1\n"
        "    api_key: k\n"
        "  compat:\n"
        "    base_url: https://compat.example/v1\n"
        "    anthropic_base_url: https://compat.example/anthropic\n"
        "    api_key: k2\n",
        encoding="utf-8",
    )
    with pytest.raises(RuntimeError, match="no Anthropic-compatible endpoint"):
        _CC.resolve_claude_provider("acme/acme-1")
    cfg = _CC.resolve_claude_provider("compat/compat-1")
    assert cfg.base_url == "https://compat.example/anthropic"
    assert cfg.auth_env == "ANTHROPIC_AUTH_TOKEN"
    assert cfg.api_key == "k2"


def test_workspace_boundary_and_empty_task(tmp_path: Path) -> None:
    assert "task is empty" in _CC._call_claude_code(workspace=tmp_path, task=" ")
    msg = _CC._call_claude_code(workspace=tmp_path, task="do it", cwd="../outside")
    assert "outside the workspace" in msg


def test_missing_sdk_gives_install_hint(
    isolated_provider_home: Path, tmp_path: Path, monkeypatch
) -> None:
    monkeypatch.setenv("AGENT3_PROVIDER_DEEPSEEK_API_KEY", "ds-key")
    monkeypatch.setitem(sys.modules, "claude_agent_sdk", None)
    msg = _CC._call_claude_code(workspace=tmp_path, task="fix it")
    assert "agent3[claude]" in msg


def test_sdk_options_and_result_contract(
    isolated_provider_home: Path, tmp_path: Path, monkeypatch
) -> None:
    monkeypatch.setenv("AGENT3_PROVIDER_DEEPSEEK_API_KEY", "ds-key")
    (tmp_path / "sub").mkdir()
    captured: dict = {}
    prompts: list[str] = []

    class TextBlock:
        def __init__(self, text: str) -> None:
            self.text = text

    class AssistantMessage:
        def __init__(self) -> None:
            self.content = [TextBlock("working")]
            self.session_id = "sess-1"

    class ResultMessage:
        def __init__(self) -> None:
            self.subtype = "success"
            self.is_error = False
            self.num_turns = 2
            self.session_id = "sess-1"
            self.result = "fixed the bug"
            self.usage = {"input_tokens": 1000, "output_tokens": 500}
            self.total_cost_usd = 0.01
            self.errors = None
            self.permission_denials = []

    class ClaudeAgentOptions:
        def __init__(self, **kwargs) -> None:
            self.kwargs = kwargs

    async def query(*, prompt: str, options=None):
        prompts.append(prompt)
        captured["options"] = options.kwargs
        yield AssistantMessage()
        yield ResultMessage()

    fake = SimpleNamespace(
        TextBlock=TextBlock,
        AssistantMessage=AssistantMessage,
        ResultMessage=ResultMessage,
        ClaudeAgentOptions=ClaudeAgentOptions,
        query=query,
    )
    monkeypatch.setitem(sys.modules, "claude_agent_sdk", fake)
    tool = _CC.make_claude_code_tools(tmp_path)[0]
    out = tool.invoke(
        {
            "task": "fix the bug",
            "cwd": "sub",
            "max_turns": 3,
            "max_budget_usd": 0.5,
            "timeout": 30,
        }
    )
    assert "claude_code OK" in out
    assert "provider: deepseek  model: deepseek-flash" in out
    assert "session_id: sess-1" in out
    assert "fixed the bug" in out
    assert prompts == ["fix the bug"]
    kwargs = captured["options"]
    assert kwargs["cwd"] == str((tmp_path / "sub").resolve())
    assert kwargs["model"] == "deepseek-flash"
    assert kwargs["env"]["ANTHROPIC_BASE_URL"] == "https://api.deepseek.com/anthropic"
    assert kwargs["env"]["ANTHROPIC_AUTH_TOKEN"] == "ds-key"
    assert kwargs["max_turns"] == 3 and kwargs["max_budget_usd"] == 0.5
    assert kwargs["allowed_tools"] == ["Read", "Write", "Edit", "Bash"]
    assert kwargs["permission_mode"] == "dontAsk"
    assert kwargs["setting_sources"] == []
    assert kwargs["strict_mcp_config"] is True


def test_bypass_permissions_is_rejected(
    isolated_provider_home: Path, tmp_path: Path, monkeypatch
) -> None:
    monkeypatch.setenv("AGENT3_PROVIDER_DEEPSEEK_API_KEY", "ds-key")
    msg = _CC._call_claude_code(
        workspace=tmp_path,
        task="fix it",
        permission_mode="bypassPermissions",
    )
    assert "bypassPermissions is disabled" in msg


def test_security_policy_for_claude_code() -> None:
    from agent3.core.security import ALLOW, ASK, DENY, SecurityPolicy

    assert SecurityPolicy(mode="strict").check("claude_code")[0] == DENY
    assert SecurityPolicy(mode="standard").check("claude_code")[0] == ASK
    assert SecurityPolicy(mode="system").check("claude_code")[0] == ASK
    assert SecurityPolicy(mode="off").check("claude_code")[0] == ALLOW
