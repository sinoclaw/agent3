"""Multi-provider registry, native model dispatch, CLI and ChatOpenAI contract (local fake HTTP)."""

from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pytest

from agent3.core import llm, providers
from agent3.infra import config, ledger


def _write_providers(tmp: Path, text: str) -> Path:
    p = tmp / "providers.yaml"
    p.write_text(text, encoding="utf-8")
    return p


@pytest.fixture()
def isolated_home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setenv("AGENT3_HOME", str(tmp_path))
    monkeypatch.delenv("AGENT3_PROVIDERS_FILE", raising=False)
    monkeypatch.delenv("AGENT3_CONFIG_FILE", raising=False)
    monkeypatch.delenv("AGENT3_MODEL", raising=False)
    monkeypatch.delenv("AGENT3_PROVIDER", raising=False)
    return tmp_path


def test_registry_builtins_custom_precedence(isolated_home: Path, monkeypatch) -> None:
    _write_providers(
        isolated_home,
        """providers:
  acme:
    base_url: https://acme.example/v1
    api_key: ${ACME_KEY}
    models: [acme-1]
    price_cny:
      acme-1: [2.5, 10]
  deepseek:
    base_url: https://custom-deepseek/v1
""",
    )
    monkeypatch.setenv("ACME_KEY", "secret-from-env")
    monkeypatch.setattr(
        config,
        "load_hermes_config",
        lambda: {
            "providers": {
                "nvidia": {"base_url": "https://nim.example/v1", "api_key": "nv-key"},
                "deepseek": {"api_key": "hermes-ds-key"},
            }
        },
    )
    reg = providers.load_registry()
    assert "deepseek" in reg and "openai" in reg and "anthropic" in reg and "nvidia" in reg
    assert reg["acme"].api_mode == "openai" and reg["acme"].base_url == "https://acme.example/v1"
    assert reg["acme"].api_key == "secret-from-env" and reg["acme"].source == "agent3"
    assert reg["acme"].price_cny["acme-1"] == (2.5, 10.0)
    assert reg["nvidia"].source == "hermes" and reg["nvidia"].api_key == "nv-key"
    # agent3 providers.yaml overrides Hermes for deepseek; env overrides both
    assert reg["deepseek"].base_url == "https://custom-deepseek/v1"
    monkeypatch.setenv("AGENT3_PROVIDER_ACME_API_KEY", "secret-env-override")
    monkeypatch.setenv("AGENT3_PROVIDER_ACME_BASE_URL", "https://env-acme/v1")
    monkeypatch.setenv(
        "AGENT3_PROVIDER_OPENAI_API_MODE", "bogus"
    )  # unknown mode falls back to openai
    reg2 = providers.load_registry()
    assert reg2["acme"].api_key == "secret-env-override"
    assert reg2["acme"].base_url == "https://env-acme/v1" and reg2["acme"].source == "env"

    public = providers.list_public()
    assert all("api_key" not in row for row in public)
    acme_pub = next(r for r in public if r["name"] == "acme")
    assert acme_pub["has_key"] is True and acme_pub["key_env"] == ""
    # aliases
    assert providers.get_provider("kimi").name == "moonshot"
    assert providers.get_provider("google").name == "gemini"
    with pytest.raises(ValueError, match="unknown provider"):
        providers.get_provider("nope")


def test_resolve_model_spec_parsing(isolated_home: Path, monkeypatch) -> None:
    r = providers.resolve_model_spec("deepseek/deepseek-flash")
    assert r.explicit_provider and r.provider == "deepseek" and r.model_id == "deepseek-flash"
    assert r.api_mode == "openai"
    r2 = providers.resolve_model_spec("deepseek-flash")
    assert (
        not r2.explicit_provider and r2.provider == "deepseek" and r2.model_id == "deepseek-flash"
    )
    r3 = providers.resolve_model_spec("kimi/kimi-k2")
    assert r3.provider == "moonshot" and r3.model_id == "kimi-k2"
    assert r3.api_mode == "openai" and r3.base_url == "https://api.moonshot.cn/v1"
    r4 = providers.resolve_model_spec("openrouter/anthropic/claude-3.5")
    assert r4.provider == "openrouter" and r4.model_id == "anthropic/claude-3.5"
    assert r4.api_mode == "openai" and r4.base_url == "https://openrouter.ai/api/v1"
    # unknown prefix stays a plain model id on the default provider (legacy model ids may contain /)
    r5 = providers.resolve_model_spec("foo/bar")
    assert not r5.explicit_provider and r5.provider == "deepseek" and r5.model_id == "foo/bar"
    monkeypatch.setenv("AGENT3_PROVIDER", "moonshot")
    r6 = providers.resolve_model_spec("kimi-k2")
    assert r6.provider == "moonshot" and r6.model_id == "kimi-k2"
    with pytest.raises(ValueError):
        providers.resolve_model_spec("  ")


def test_make_chat_model_dispatch_and_errors(isolated_home: Path, monkeypatch) -> None:
    # legacy deepseek path keeps using resolve_credentials (existing production behaviour)
    monkeypatch.setattr(
        llm, "resolve_credentials", lambda: llm.Credentials("http://127.0.0.1:1/v1", "k")
    )
    monkeypatch.setenv("AGENT3_LLM_RETRIES", "3")
    m = llm.make_chat_model("deepseek-flash")
    assert m.model_name == "deepseek-flash" and str(m.openai_api_base) == "http://127.0.0.1:1/v1"
    assert m.max_retries == 3
    m2 = llm.make_chat_model("deepseek/deepseek-chat")
    assert (
        m2.model_name == "deepseek-chat"
        and llm.provider_for_model("deepseek/deepseek-chat") == "deepseek"
    )

    # custom OpenAI-compatible provider
    _write_providers(
        isolated_home,
        """providers:
  acme:
    base_url: https://acme.example/v1
    api_key: acme-key
  nokey:
    base_url: https://nokey.example/v1
  moonshot:
    api_key: mk
""",
    )
    m3 = llm.make_chat_model("acme/acme-1")
    assert m3.model_name == "acme-1" and str(m3.openai_api_base) == "https://acme.example/v1"
    with pytest.raises(RuntimeError, match="missing credentials"):
        llm.make_chat_model("nokey/n-1")

    m_moon = llm.make_chat_model("moonshot/kimi-k2")
    assert type(m_moon).__name__ == "ChatOpenAI"
    assert m_moon.model_name == "kimi-k2"
    assert str(m_moon.openai_api_base) == "https://api.moonshot.cn/v1"


def test_make_chat_model_native_anthropic_and_gemini(isolated_home: Path) -> None:
    from langchain_anthropic import ChatAnthropic
    from langchain_google_genai import ChatGoogleGenerativeAI

    _write_providers(
        isolated_home,
        """providers:
  anthropic:
    api_key: ak
  gemini:
    api_key: gk
""",
    )
    ma = llm.make_chat_model("anthropic/claude-x", temperature=0.0, max_retries=1)
    assert isinstance(ma, ChatAnthropic)
    assert ma.model == "claude-x"
    mg = llm.make_chat_model("gemini/gemini-x", temperature=0.0, max_retries=1)
    assert isinstance(mg, ChatGoogleGenerativeAI)
    assert mg.model == "gemini-x"


def test_price_for_model_provider_table(isolated_home: Path) -> None:
    _write_providers(
        isolated_home,
        """providers:
  acme:
    base_url: https://acme.example/v1
    api_key: k
    price_cny:
      acme-1: [2.5, 10]
""",
    )
    assert llm.price_for_model("acme/acme-1") == (2.5, 10.0)
    assert llm.cost_cny("acme/acme-1", 1_000_000, 1_000_000) == 12.5
    assert llm.price_for_model("deepseek/deepseek-flash") == (1.0, 4.0)
    assert llm.price_for_model("acme/unknown-model") is None
    assert llm.cost_cny("acme/unknown-model", 1_000_000, 0) == 1.0  # legacy default fallback
    # a cache-hit input token is billed at 1/10 of the miss price
    assert llm.cost_cny("deepseek-flash", 1_000_000, 0, 1_000_000) == 0.1
    assert llm.cost_cny("deepseek-flash", 1_000_000, 0, 400_000) == 0.64  # 0.4 miss + 0.6 hit*0.1
    assert llm.cost_cny("deepseek-flash", 1_000_000, 0, 5_000_000) == 0.1  # clamp to prompt_tokens
    assert (
        ledger.build_manifest(
            session="s",
            turn=1,
            model="acme/acme-1",
            provider="acme",
            security="off",
            workspace=isolated_home,
            prompt="hi",
            usage={},
            cost_cny=0.0,
            elapsed_s=0.1,
        )["provider"]
        == "acme"
    )


class _FakeOpenAI:
    """Tiny OpenAI-compatible /v1/chat/completions server (records requests)."""

    def __init__(self) -> None:
        self.requests: list[dict] = []
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self) -> None:
                n = int(self.headers.get("Content-Length") or 0)
                body = json.loads(self.rfile.read(n) or b"{}")
                outer.requests.append(body)
                has_tool = any(m.get("role") == "tool" for m in body.get("messages", []))
                if has_tool:
                    msg = {"role": "assistant", "content": "final answer 42"}
                    finish = "stop"
                else:
                    msg = {
                        "role": "assistant",
                        "content": None,
                        "tool_calls": [
                            {
                                "id": "call_1",
                                "type": "function",
                                "function": {"name": "lookup", "arguments": '{"x": 1}'},
                            },
                            {
                                "id": "call_2",
                                "type": "function",
                                "function": {"name": "echo", "arguments": '{"text": "hi"}'},
                            },
                        ],
                    }
                    finish = "tool_calls"
                resp = {
                    "id": "chatcmpl-1",
                    "object": "chat.completion",
                    "created": 1,
                    "model": body.get("model", "test-model"),
                    "choices": [{"index": 0, "message": msg, "finish_reason": finish}],
                    "usage": {"prompt_tokens": 11, "completion_tokens": 7, "total_tokens": 18},
                }
                data = json.dumps(resp).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def log_message(self, *args) -> None:
                return None

        self.server = HTTPServer(("127.0.0.1", 0), Handler)
        self.port = self.server.server_address[1]
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def close(self) -> None:
        self.server.shutdown()


def test_native_openai_contract_tool_calls_usage_and_tool_result(isolated_home: Path) -> None:
    from langchain_core.messages import HumanMessage, ToolMessage

    srv = _FakeOpenAI()
    try:
        _write_providers(
            isolated_home,
            f"""providers:
  local:
    api_mode: openai
    base_url: http://127.0.0.1:{srv.port}/v1
    api_key: dummy-key
    models: [test-model]
    price_cny:
      test-model: [2.5, 10]
""",
        )
        model = llm.make_chat_model("local/test-model", temperature=0.0, max_retries=0)
        tools = [
            {
                "type": "function",
                "function": {
                    "name": "lookup",
                    "description": "look up x",
                    "parameters": {
                        "type": "object",
                        "properties": {"x": {"type": "integer"}},
                        "required": ["x"],
                    },
                },
            },
            {
                "type": "function",
                "function": {
                    "name": "echo",
                    "description": "echo text",
                    "parameters": {"type": "object", "properties": {"text": {"type": "string"}}},
                },
            },
        ]
        bound = model.bind_tools(tools)
        ai = bound.invoke([HumanMessage(content="please lookup")])
        # parallel tool calls + parsed arguments + usage_metadata
        assert [(tc["name"], tc["args"], tc["id"]) for tc in ai.tool_calls] == [
            ("lookup", {"x": 1}, "call_1"),
            ("echo", {"text": "hi"}, "call_2"),
        ]
        assert ai.usage_metadata["input_tokens"] == 11
        assert ai.usage_metadata["output_tokens"] == 7
        assert ai.usage_metadata["total_tokens"] == 18
        req1 = srv.requests[0]
        assert req1["model"] == "test-model"
        assert {t["function"]["name"] for t in req1["tools"]} == {"lookup", "echo"}
        assert req1["messages"][0] == {"role": "user", "content": "please lookup"}

        # tool results go back with the right role + tool_call_id
        ai2 = bound.invoke(
            [
                HumanMessage(content="please lookup"),
                ai,
                ToolMessage(content="42", tool_call_id="call_1", name="lookup"),
                ToolMessage(content="hi", tool_call_id="call_2", name="echo"),
            ]
        )
        assert ai2.content == "final answer 42"
        assert ai2.usage_metadata["total_tokens"] == 18
        roles = [(m.get("role"), m.get("tool_call_id")) for m in srv.requests[1]["messages"]]
        assert roles == [
            ("user", None),
            ("assistant", None),
            ("tool", "call_1"),
            ("tool", "call_2"),
        ]
        assert llm.cost_cny("local/test-model", 1_000_000, 1_000_000) == 12.5
    finally:
        srv.close()


def test_cli_model_list_show_set(isolated_home: Path, capsys, monkeypatch) -> None:
    from agent3.cli.model import cmd_model

    _write_providers(
        isolated_home,
        """providers:
  local:
    base_url: https://local.example/v1
    api_key: k
    models: [m1]
  tail:
    api_mode: anthropic
    base_url: http://127.0.0.1:9/v1
    api_key: k
    models: [m2]
  nokey:
    base_url: https://nokey/v1
""",
    )
    assert cmd_model(["list"]) == 0
    out = capsys.readouterr().out
    assert "local" in out and "anthropic" in out and "key✓" in out and "key✗" in out
    assert cmd_model(["list", "--json"]) == 0
    data = json.loads(capsys.readouterr().out)
    assert any(r["name"] == "local" for r in data["providers"])
    assert cmd_model(["show"]) == 0
    assert "deepseek-flash" in capsys.readouterr().out
    # set validates unknown provider / missing key, then persists
    assert cmd_model(["set", "unknownprov/x"]) == 2
    assert "未知 provider" in capsys.readouterr().out
    assert cmd_model(["set", "nokey/n1"]) == 1
    assert "没有可用凭据" in capsys.readouterr().out
    assert cmd_model(["set", "local/m1"]) == 0
    assert "默认模型已设为 local/m1" in capsys.readouterr().out
    assert providers.saved_model() == "local/m1"
    assert config.default_model() == "local/m1"
    # saved file is 0600 and default_model env still wins
    assert oct((isolated_home / "config.yaml").stat().st_mode & 0o777) == "0o600"
    monkeypatch.setenv("AGENT3_MODEL", "deepseek/deepseek-flash")
    assert config.default_model() == "deepseek/deepseek-flash"
    assert cmd_model(["set", "local/m1"]) == 0
    assert "AGENT3_MODEL" in capsys.readouterr().out
