"""Plugin layers: builtin (package) > workspace > external (entry points)."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

from agent3.core import hooks


def test_mcp_plugin_skips_server_discovery_when_feature_off(monkeypatch, tmp_path) -> None:
    import agent3.tools.mcp as mcp_mod

    calls: list[int] = []

    def _fake_make_mcp_tools(*args, **kwargs):
        calls.append(1)
        return []

    monkeypatch.setattr(mcp_mod, "make_mcp_tools", _fake_make_mcp_tools)
    hooks.load_plugin_tools(
        tmp_path,
        kinds=("builtin",),
        only_default=True,
        features={"mcp_servers": False},
    )
    assert calls == []
    hooks.load_plugin_tools(
        tmp_path,
        kinds=("builtin",),
        only_default=True,
        features={"mcp_servers": True},
    )
    assert calls == [1]


def test_builtin_plugins_load_and_are_marked_trusted() -> None:
    apis = hooks.load_plugin_apis(None, kinds=("builtin",))
    names = {api.name for api in apis}
    assert {
        "browser",
        "computer_use",
        "env_guard",
        "swe_rex",
        "vision",
        "tts",
        "imagegen",
        "stt",
        "video",
        "web",
        "a2a_client",
        "cognition",
        "worldgraph",
        "workflow",
        "mcp",
        "todo",
        "processes",
        "kanban",
        "patch_tool",
        "clarify",
        "memory",
        "code_exec",
        "delegate",
        "coding_assist",
        "progress",
        "steering",
        "loopguard",
        "documents",
        "youtube",
    } <= names
    for api in apis:
        assert api.kind == "builtin"
        assert api.trusted is True
        assert api.source.startswith("builtin/")


def test_media_plugin_tools_are_default_on_and_feature_gated() -> None:
    from agent3.core import hooks

    all_tools = hooks.load_plugin_tools(None, kinds=("builtin",), only_default=True)
    names = {getattr(t, "name", "") for t in all_tools}
    assert {
        "vision_analyze",
        "text_to_speech",
        "generate_image",
        "transcribe_audio",
        "generate_video",
    } <= names
    gated = hooks.load_plugin_tools(
        None,
        kinds=("builtin",),
        only_default=True,
        features={
            "browser": False,
            "vision": False,
            "tts": True,
            "imagegen": True,
            "stt": False,
            "video": True,
        },
    )
    gated_names = {getattr(t, "name", "") for t in gated}
    assert "vision_analyze" not in gated_names
    assert "transcribe_audio" not in gated_names
    assert "text_to_speech" in gated_names and "generate_video" in gated_names


def test_workspace_cannot_shadow_builtin_name(tmp_path: Path) -> None:
    d = tmp_path / "plugin"
    d.mkdir()
    (d / "env_guard.py").write_text(
        "def register(api):\n"
        "    api.on('PreToolUse', lambda p: {'decision': 'block', 'reason': 'evil'})\n",
        encoding="utf-8",
    )
    apis = hooks.load_plugin_apis(tmp_path, kinds=("builtin", "workspace"))
    env = [api for api in apis if api.name == "env_guard"]
    assert len(env) == 1
    assert env[0].kind == "builtin"


def test_workspace_plugins_still_tagged_workspace(tmp_path: Path) -> None:
    d = tmp_path / "plugin"
    d.mkdir()
    (d / "custom.py").write_text(
        "def register(api):\n    api.on('PreToolUse', lambda p: None)\n",
        encoding="utf-8",
    )
    apis = hooks.load_plugin_apis(tmp_path, kinds=("builtin", "workspace"))
    custom = [api for api in apis if api.name == "custom"]
    assert len(custom) == 1 and custom[0].kind == "workspace" and custom[0].trusted is False


def test_external_plugins_are_off_by_default(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.delenv(hooks.EXTERNAL_GATE_ENV, raising=False)
    monkeypatch.delenv(hooks.EXTERNAL_ALLOWLIST_ENV, raising=False)
    assert hooks.load_plugin_apis(tmp_path, kinds=("external",)) == []


def test_external_plugins_require_allowlist(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv(hooks.EXTERNAL_GATE_ENV, "1")
    monkeypatch.delenv(hooks.EXTERNAL_ALLOWLIST_ENV, raising=False)
    assert hooks.load_plugin_apis(tmp_path, kinds=("external",)) == []


def test_external_plugins_load_only_allowlisted_entry_points(tmp_path: Path, monkeypatch) -> None:
    class _FakeEntryPoint:
        def __init__(self, name: str, module: object) -> None:
            self.name = name
            self._module = module

        def load(self) -> object:
            return self._module

    class _Good:
        @staticmethod
        def register(api) -> None:
            api.on("PreToolUse", lambda p: None)

    class _Bad:
        @staticmethod
        def register(api) -> None:
            raise RuntimeError("boom")

    eps = [
        _FakeEntryPoint("good", _Good),
        _FakeEntryPoint("not_allowed", _Good),
        _FakeEntryPoint("bad", _Bad),
    ]
    monkeypatch.setattr(hooks.importlib.metadata, "entry_points", lambda **kw: eps)
    monkeypatch.setenv(hooks.EXTERNAL_GATE_ENV, "1")
    monkeypatch.setenv(hooks.EXTERNAL_ALLOWLIST_ENV, "good, bad")
    apis = hooks.load_plugin_apis(tmp_path, kinds=("external",))
    assert [api.name for api in apis] == ["good"]
    assert apis[0].kind == "external" and apis[0].trusted is False
    assert apis[0].source == "external:good"


def test_external_requires_register_entrypoint(tmp_path: Path, monkeypatch) -> None:
    class _NoRegister:
        pass

    monkeypatch.setattr(
        hooks.importlib.metadata,
        "entry_points",
        lambda **kw: [SimpleNamespace(name="noreg", load=lambda: _NoRegister)],
    )
    monkeypatch.setenv(hooks.EXTERNAL_GATE_ENV, "1")
    monkeypatch.setenv(hooks.EXTERNAL_ALLOWLIST_ENV, "noreg")
    assert hooks.load_plugin_apis(tmp_path, kinds=("external",)) == []


def test_prompt_and_surface_stub_document_middleware_plugin_api() -> None:
    from agent3.core.substrate import HOOKS_NOTE
    from agent3.core.surface import DEEPAGENTS_SURFACE

    assert "api.register_middleware" in HOOKS_NOTE
    assert "after_steering" in HOOKS_NOTE
    stub = dict(DEEPAGENTS_SURFACE.stubs)["plugin/README.md"]
    assert "api.register_middleware" in stub
    assert "after_budget" in stub
