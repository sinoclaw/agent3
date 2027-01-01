"""Profile routing: gateway YAML routes, matcher and per-profile processor building."""

from __future__ import annotations

import asyncio
from pathlib import Path
from types import SimpleNamespace

import pytest

from agent3.channels.profile_router import ProfileRouterProcessor
from agent3.channels.profile_routing import match_profile_route
from agent3.infra import config


def _msg(
    channel_id: str = "qq-main",
    channel_type: str = "qq",
    subject_id: str = "user-a",
    chat_type: str = "direct",
    metadata: dict | None = None,
) -> SimpleNamespace:
    subject = SimpleNamespace(subject_id=subject_id, chat_type=chat_type, metadata=metadata or {})
    return SimpleNamespace(
        channel_id=channel_id, channel_type=channel_type, channel_subject=subject
    )


def test_gateway_config_parses_and_validates_profile_routes() -> None:
    cfg = config.GatewayConfig.from_mapping(
        {
            "channels": [{"type": "qq", "id": "qq-main"}],
            "profile_routes": [
                {
                    "name": "owner",
                    "profile": "work",
                    "channel_id": "qq-main",
                    "chat_type": "direct",
                },
                {"profile": "personal", "subject_id": "user-a"},
            ],
        }
    )
    assert len(cfg.profile_routes) == 2
    # sorted most-specific first
    assert cfg.profile_routes[0].profile == "personal"
    assert cfg.profile_routes[0].specificity > cfg.profile_routes[1].specificity
    assert cfg.channels[0].id == "qq-main"

    for bad in (
        {"channels": [{"type": "qq"}], "profile_routes": "nope"},
        {"channels": [{"type": "qq"}], "profile_routes": [{"name": "x"}]},
        {"channels": [{"type": "qq"}], "profile_routes": [{"profile": "Bad Name"}]},
        {"channels": [{"type": "qq"}], "profile_routes": [{"profile": "work"}]},
    ):
        with pytest.raises(ValueError):
            config.GatewayConfig.from_mapping(bad)


def test_match_profile_route_prefers_subject_and_requires_all_fields() -> None:
    cfg = config.GatewayConfig.from_mapping(
        {
            "channels": [{"type": "qq"}],
            "profile_routes": [
                {"name": "channel", "profile": "work", "channel_id": "qq-main"},
                {"name": "group", "profile": "group", "channel_type": "qq", "chat_type": "group"},
                {"name": "alice", "profile": "personal", "subject_id": "user-a"},
                {
                    "name": "alice-work",
                    "profile": "work2",
                    "subject_id": "user-a",
                    "chat_type": "direct",
                },
                {
                    "name": "other-chat",
                    "profile": "other",
                    "subject_id": "user-a",
                    "chat_type": "group",
                },
            ],
        }
    )
    assert (
        match_profile_route(
            _msg(subject_id="user-a", chat_type="direct"), cfg.profile_routes
        ).profile
        == "work2"
    )
    assert (
        match_profile_route(
            _msg(subject_id="user-b", chat_type="direct"), cfg.profile_routes
        ).profile
        == "work"
    )
    assert (
        match_profile_route(
            _msg(subject_id="user-b", chat_type="group"), cfg.profile_routes
        ).profile
        == "group"
    )
    assert (
        match_profile_route(_msg(channel_id="other", subject_id="user-z"), cfg.profile_routes)
        is None
    )


class _Proc:
    def __init__(self, name: str) -> None:
        self.name = name
        self.calls: list[str] = []
        self.manager = None
        self._loop = None

    async def __call__(self, message):
        self.calls.append(f"call:{message.channel_subject.subject_id}")
        yield f"ev:{self.name}"

    async def handle_pre_lock_inbound(self, channel, message):
        self.calls.append(f"pre:{message.channel_subject.subject_id}")
        return self.name == "work"

    def session_key(self, message):
        return f"{message.channel_id}:{message.channel_subject.subject_id}"


def test_profile_router_delegates_and_propagates_runtime() -> None:
    cfg = config.GatewayConfig.from_mapping(
        {
            "channels": [{"type": "qq"}],
            "profile_routes": [{"profile": "work", "subject_id": "user-a"}],
        }
    )
    base = _Proc("base")
    work = _Proc("work")
    router = ProfileRouterProcessor(
        base, {"work": work}, cfg.profile_routes, channel_owners={"qq-work": "work"}
    )
    assert router.processors == [base, work]

    async def collect(message):
        return [ev async for ev in router(message)]

    assert asyncio.run(collect(_msg(subject_id="user-a"))) == ["ev:work"]
    assert asyncio.run(collect(_msg(subject_id="user-b"))) == ["ev:base"]
    assert asyncio.run(collect(_msg(channel_id="qq-work", subject_id="user-z"))) == ["ev:work"]
    assert asyncio.run(router.handle_pre_lock_inbound(None, _msg(subject_id="user-a"))) is True
    assert asyncio.run(router.handle_pre_lock_inbound(None, _msg(subject_id="user-b"))) is False
    assert work.calls == ["call:user-a", "call:user-z", "pre:user-a"]
    assert base.calls == ["call:user-b", "pre:user-b"]

    router.manager = "manager"
    router._loop = "loop"
    assert base.manager == work.manager == "manager"
    assert base._loop == work._loop == "loop"
    assert router.session_key(_msg()) == base.session_key(_msg())


def test_build_profile_processor_uses_profile_paths(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from agent3.cli import serve

    monkeypatch.setenv("AGENT3_HOME", str(tmp_path / "home"))
    monkeypatch.delenv("AGENT3_PROFILE", raising=False)
    home = config.profiles_root() / "work"
    (home / "skills").mkdir(parents=True)
    (home / "profile.yaml").write_text("name: work\nmemory_bank: agent3-work\n", encoding="utf-8")
    (home / "config.yaml").write_text("model: deepseek-flash\n", encoding="utf-8")
    (home / "gateway.env").write_text("AGENT3_LLM_API_KEY=profile-key\n", encoding="utf-8")

    captured: dict = {}

    class FakeProcessor:
        def __init__(self, **kwargs):
            captured.update(kwargs)
            self.model = kwargs.get("model")
            self.pairing_store = kwargs.get("pairing_store")

    import agent3.channels.gateway as gw

    monkeypatch.setattr(gw, "Agent3Processor", FakeProcessor)
    args = SimpleNamespace(
        model=None,
        save_memory=None,
        security="system",
        workspace=None,
        harness=None,
        self_dir=None,
        yes=False,
        auto_approve_tools="execute,execute_code",
        allow_path=[],
        self_review=False,
    )
    base = SimpleNamespace(model="deepseek-v3", pairing_store="pairing")
    serve._build_profile_processor("work", base, args)
    assert captured["model"] == "deepseek-flash"
    assert captured["memory_bank"] == "agent3-work"
    assert captured["output_dir"] == home / "runs" / "gateway"
    assert captured["skills_dir"] == home / "skills"
    assert captured["cron_store"].path == home / "cron.json"
    assert captured["session_search_global_dirs"] is False
    assert captured["pairing_store"] == "pairing"
    assert captured["memory_autosave"] is True
    assert captured["profile_name"] == "work"
    assert captured["profile_home"] == home
    assert captured["secret_scope"] == {"AGENT3_LLM_API_KEY": "profile-key"}

    with pytest.raises(ValueError, match="not found"):
        serve._build_profile_processor("missing", base, args)


def test_gateway_cli_builds_profile_router_for_routes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import agent3.channels.gateway as gw
    from agent3 import cli

    monkeypatch.setenv("AGENT3_HOME", str(tmp_path / "home"))
    monkeypatch.delenv("AGENT3_PROFILE", raising=False)
    home = config.profiles_root() / "work"
    (home / "skills").mkdir(parents=True)
    (home / "profile.yaml").write_text("name: work\nmemory_bank: agent3-work\n", encoding="utf-8")

    captured: dict = {}

    class FakeProc:
        def __init__(self, **kwargs):
            self.kwargs = kwargs
            self.model = kwargs.get("model") or "m"
            self.cron_store = kwargs.get("cron_store")
            self.pairing_store = kwargs.get("pairing_store")
            self.a2a_auto_approve = False

    async def fake_run(cfg, processor, **kwargs):
        captured["cfg"] = cfg
        captured["processor"] = processor
        captured["kwargs"] = kwargs

    monkeypatch.setattr(gw, "Agent3Processor", FakeProc)
    monkeypatch.setattr(gw, "run_gateway", fake_run)
    gw_yaml = tmp_path / "gateway.yaml"
    gw_yaml.write_text(
        "channels:\n  - type: qq\n    id: qq-main\n"
        "profile_routes:\n  - profile: work\n    subject_id: user-a\n",
        encoding="utf-8",
    )
    assert cli.main(["gateway", "--config", str(gw_yaml), "--output", str(tmp_path / "runs")]) == 0
    router = captured["processor"]
    assert isinstance(router, ProfileRouterProcessor)
    assert list(router.profiles) == ["work"]
    assert router.routes[0].subject_id == "user-a"
    assert router.base.kwargs["output_dir"] == tmp_path / "runs"
    assert router.profiles["work"].kwargs["memory_bank"] == "agent3-work"


def test_gateway_cli_rejects_missing_routed_profile(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import agent3.channels.gateway as gw
    from agent3 import cli

    monkeypatch.setenv("AGENT3_HOME", str(tmp_path / "home"))
    monkeypatch.delenv("AGENT3_PROFILE", raising=False)

    class FakeProc:
        def __init__(self, **kwargs):
            self.model = kwargs.get("model") or "m"
            self.a2a_auto_approve = False

    monkeypatch.setattr(gw, "Agent3Processor", FakeProc)
    gw_yaml = tmp_path / "gateway.yaml"
    gw_yaml.write_text(
        "channels:\n  - type: qq\nprofile_routes:\n  - profile: missing\n    subject_id: user-a\n",
        encoding="utf-8",
    )
    with pytest.raises(SystemExit):
        cli.main(["gateway", "--config", str(gw_yaml), "--output", str(tmp_path / "runs")])


def test_profile_channels_merge_and_route_by_channel_id(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import agent3.channels.gateway as gw
    from agent3 import cli

    monkeypatch.setenv("AGENT3_HOME", str(tmp_path / "home"))
    monkeypatch.delenv("AGENT3_PROFILE", raising=False)
    home = config.profiles_root() / "work"
    (home / "skills").mkdir(parents=True)
    (home / "profile.yaml").write_text("name: work\n", encoding="utf-8")
    (home / "gateway.yaml").write_text(
        "channels:\n  - type: qq\n    id: qq-work\n    config:\n"
        "      app_id: app-work\n      token: work-token\n      secret: work-secret\n",
        encoding="utf-8",
    )
    captured: dict = {}

    class FakeProc:
        def __init__(self, **kwargs):
            self.kwargs = kwargs
            self.model = kwargs.get("model") or "m"
            self.cron_store = kwargs.get("cron_store")
            self.pairing_store = kwargs.get("pairing_store")
            self.a2a_auto_approve = False

    async def fake_run(cfg, processor, **kwargs):
        captured["cfg"] = cfg
        captured["processor"] = processor

    monkeypatch.setattr(gw, "Agent3Processor", FakeProc)
    monkeypatch.setattr(gw, "run_gateway", fake_run)
    gw_yaml = tmp_path / "gateway.yaml"
    gw_yaml.write_text(
        "channels:\n  - type: qq\n    id: qq-main\n    config:\n"
        "      app_id: app-main\n      token: main-token\n      secret: main-secret\n"
        "profile_routes:\n  - profile: work\n    subject_id: user-a\n",
        encoding="utf-8",
    )
    assert cli.main(["gateway", "--config", str(gw_yaml), "--output", str(tmp_path / "runs")]) == 0
    assert [ch.id for ch in captured["cfg"].channels] == ["qq-main", "qq-work"]
    router = captured["processor"]
    assert router.channel_owners == {"qq-work": "work"}
    msg = _msg(channel_id="qq-work", subject_id="unknown")
    assert router.resolve(msg).kwargs["profile_name"] == "work"


def test_profile_channels_reject_duplicate_bot_token(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import agent3.channels.gateway as gw
    from agent3 import cli

    monkeypatch.setenv("AGENT3_HOME", str(tmp_path / "home"))
    monkeypatch.delenv("AGENT3_PROFILE", raising=False)
    home = config.profiles_root() / "work"
    (home / "skills").mkdir(parents=True)
    (home / "profile.yaml").write_text("name: work\n", encoding="utf-8")
    (home / "gateway.yaml").write_text(
        "channels:\n  - type: qq\n    id: qq-work\n    config:\n"
        "      token: same-token\n      secret: work-secret\n",
        encoding="utf-8",
    )

    class FakeProc:
        def __init__(self, **kwargs):
            self.model = kwargs.get("model") or "m"
            self.cron_store = kwargs.get("cron_store")
            self.pairing_store = kwargs.get("pairing_store")
            self.a2a_auto_approve = False

    monkeypatch.setattr(gw, "Agent3Processor", FakeProc)
    gw_yaml = tmp_path / "gateway.yaml"
    gw_yaml.write_text(
        "channels:\n  - type: qq\n    id: qq-main\n    config:\n"
        "      token: same-token\n      secret: main-secret\n"
        "profile_routes:\n  - profile: work\n    subject_id: user-a\n",
        encoding="utf-8",
    )
    with pytest.raises(SystemExit):
        cli.main(["gateway", "--config", str(gw_yaml), "--output", str(tmp_path / "runs")])


def test_hermes_compatible_route_fields_and_bot_profile() -> None:
    cfg = config.GatewayConfig.from_mapping(
        {
            "channels": [{"type": "qq"}],
            "profile_routes": [
                {"profile": "disabled", "platform": "qq", "enabled": False},
                {
                    "profile": "group-user",
                    "platform": "qq",
                    "chat_id": "group-1",
                    "user_id": "sender-7",
                    "thread_id": "t-3",
                    "guild_id": "g-2",
                },
                {
                    "profile": "work-bot",
                    "platform": "qq",
                    "user_id": "sender-9",
                    "bot_profile": "work",
                },
            ],
        }
    )
    msg = _msg(
        channel_id="qq-main",
        subject_id="thread-99",
        chat_type="group",
        metadata={
            "sender_id": "sender-7",
            "thread_id": "t-3",
            "guild_id": "g-2",
            "parent_chat_id": "group-1",
        },
    )
    assert match_profile_route(msg, cfg.profile_routes).profile == "group-user"
    # numeric ids are coerced, bool/float rejected
    numeric = config.GatewayConfig.from_mapping(
        {
            "channels": [{"type": "qq"}],
            "profile_routes": [{"profile": "work", "user_id": 12345, "chat_id": "group-1"}],
        }
    )
    assert numeric.profile_routes[0].user_id == "12345"
    with pytest.raises(ValueError, match="string or integer"):
        config.GatewayConfig.from_mapping(
            {
                "channels": [{"type": "qq"}],
                "profile_routes": [{"profile": "work", "user_id": 1.5}],
            }
        )
    # bot_profile routes only match the profile owning that bot
    bot_msg = _msg(channel_id="qq-work", subject_id="sender-9")
    assert (
        match_profile_route(bot_msg, cfg.profile_routes, bot_profile="work").profile == "work-bot"
    )
    assert match_profile_route(bot_msg, cfg.profile_routes, bot_profile=None) is None


def test_build_profile_processor_sandbox_policy(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from agent3.cli import serve

    monkeypatch.setenv("AGENT3_HOME", str(tmp_path / "home"))
    monkeypatch.delenv("AGENT3_PROFILE", raising=False)
    home = config.profiles_root() / "work"
    (home / "skills").mkdir(parents=True)
    (home / "profile.yaml").write_text(
        "name: work\n"
        "sandbox: true\n"
        "sandbox_net: false\n"
        "sandbox_rw:\n  - /data/work\n  - /tmp\n"
        "allow_paths:\n  - /data/work\n",
        encoding="utf-8",
    )
    captured: dict = {}

    class FakeProcessor:
        def __init__(self, **kwargs):
            captured.update(kwargs)
            self.model = kwargs.get("model")
            self.pairing_store = kwargs.get("pairing_store")

    import agent3.channels.gateway as gw

    monkeypatch.setattr(gw, "Agent3Processor", FakeProcessor)
    args = SimpleNamespace(
        model=None,
        save_memory=None,
        security="system",
        workspace=None,
        harness=None,
        self_dir=None,
        yes=False,
        auto_approve_tools="execute",
        allow_path=["/global"],
        self_review=False,
    )
    base = SimpleNamespace(model="deepseek-v3", pairing_store="pairing")
    serve._build_profile_processor("work", base, args)
    assert captured["env_overrides"] == {
        "AGENT3_SANDBOX": "1",
        "AGENT3_SANDBOX_NET": "0",
        "AGENT3_SANDBOX_RW": "/data/work:/tmp",
    }
    assert captured["allow_paths"] == ["/data/work"]

    (home / "profile.yaml").write_text("name: work\nsandbox_rw:\n  - /\n", encoding="utf-8")
    with pytest.raises(ValueError, match="must not include /"):
        serve._build_profile_processor("work", base, args)


def test_profile_env_overrides_drive_sandbox(monkeypatch: pytest.MonkeyPatch) -> None:
    from agent3.core import profile_scope, sandbox

    monkeypatch.setenv("AGENT3_SANDBOX", "0")
    monkeypatch.setenv("AGENT3_SANDBOX_NET", "1")
    monkeypatch.setenv("AGENT3_SANDBOX_RW", "")
    assert sandbox.sandbox_enabled() is False
    with profile_scope.profile_scope(
        None,
        None,
        None,
        {"AGENT3_SANDBOX": "1", "AGENT3_SANDBOX_NET": "0", "AGENT3_SANDBOX_RW": "/tmp"},
    ):
        assert sandbox.sandbox_enabled() is True
        assert sandbox.sandbox_net_isolated() is False
        assert sandbox.extra_rw_paths() == [Path("/tmp").resolve()]
        assert config.env("AGENT3_SANDBOX") == "1"
    assert sandbox.sandbox_enabled() is False
    assert sandbox.sandbox_net_isolated() is True
    assert config.env("AGENT3_SANDBOX") == "0"


def test_build_profile_processor_hindsight_isolation_keys(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import agent3.channels.gateway as gw
    from agent3.cli import serve

    monkeypatch.setenv("AGENT3_HOME", str(tmp_path / "home"))
    monkeypatch.delenv("AGENT3_PROFILE", raising=False)
    home = config.profiles_root() / "work"
    (home / "skills").mkdir(parents=True)
    data_dir = tmp_path / "hindsight-work"
    (home / "profile.yaml").write_text(
        f"name: work\nhindsight_port: 19001\nhindsight_data_dir: {data_dir}\n",
        encoding="utf-8",
    )
    captured: dict = {}

    class FakeProcessor:
        def __init__(self, **kwargs):
            captured.update(kwargs)
            self.model = kwargs.get("model")
            self.pairing_store = kwargs.get("pairing_store")

    monkeypatch.setattr(gw, "Agent3Processor", FakeProcessor)
    args = SimpleNamespace(
        model=None,
        save_memory=None,
        security="system",
        workspace=None,
        harness=None,
        self_dir=None,
        yes=False,
        auto_approve_tools="execute",
        allow_path=[],
        self_review=False,
    )
    base = SimpleNamespace(model="deepseek-v3", pairing_store="pairing")
    serve._build_profile_processor("work", base, args)
    assert captured["env_overrides"] == {
        "AGENT3_HINDSIGHT_PORT": "19001",
        "AGENT3_HINDSIGHT_DATA_DIR": str(data_dir),
    }
    (home / "profile.yaml").write_text("name: work\nhindsight_port: 99999\n", encoding="utf-8")
    with pytest.raises(ValueError, match="1-65535"):
        serve._build_profile_processor("work", base, args)
    (home / "profile.yaml").write_text(
        "name: work\nhindsight_data_dir: relative\n", encoding="utf-8"
    )
    with pytest.raises(ValueError, match="absolute non-root"):
        serve._build_profile_processor("work", base, args)


def test_hindsight_settings_follow_profile_scope(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from agent3.core import profile_scope
    from agent3.infra import hindsight_embed

    data_dir = tmp_path / "hdata"
    with profile_scope.profile_scope(
        "work",
        tmp_path / "home",
        {"AGENT3_LLM_API_KEY": "profile-llm-key"},
        {
            "AGENT3_HINDSIGHT_PORT": "19001",
            "AGENT3_HINDSIGHT_DATA_DIR": str(data_dir),
        },
    ):
        assert hindsight_embed._port() == 19001
        assert hindsight_embed._data_root() == data_dir
        monkeypatch.setenv("OPENAI_API_KEY", "root-should-not-leak")
        env = hindsight_embed._build_env(data_dir)
        assert "OPENAI_API_KEY" not in env
        assert env["HINDSIGHT_API_LLM_API_KEY"] == "profile-llm-key"
        assert env["HINDSIGHT_API_DATABASE_URL"] == f"pg0?data_dir={data_dir / 'pg0'}"
    assert hindsight_embed._port() == 18899
    assert hindsight_embed._data_root() == Path("/data/hindsight")


def test_profile_scope_cross_context_exit_does_not_raise(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import contextvars

    from agent3.core import profile_scope, secret_scope

    monkeypatch.setenv("AGENT3_SANDBOX", "0")

    def _enter():
        cm = profile_scope.profile_scope(
            "work",
            tmp_path / "work",
            {"AGENT3_LLM_API_KEY": "***"},
            {"AGENT3_SANDBOX": "1"},
        )
        cm.__enter__()
        return cm

    ctx = contextvars.copy_context()
    cm = ctx.run(_enter)
    cm.__exit__(None, None, None)
    assert config.env("AGENT3_SANDBOX") == "0"
    assert secret_scope.current_secret_scope() is None
