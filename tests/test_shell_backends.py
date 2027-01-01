"""Tests for the plugin-registered shell backend provider point."""

from __future__ import annotations

from pathlib import Path

import pytest

from agent3.core.hooks import PluginAPI, load_plugin_apis
from agent3.core.shell_backends import ShellBackendError, resolve_shell_backend


def _write_plugin(ws: Path, name: str, src: str) -> None:
    d = ws / "plugin"
    d.mkdir(exist_ok=True)
    (d / f"{name}.py").write_text(src, encoding="utf-8")


def _dummy_plugin(ws: Path) -> None:
    _write_plugin(
        ws,
        "dummy",
        "def register(api):\n"
        "    def factory(ctx):\n"
        "        class Backend:\n"
        "            def __init__(self, ctx):\n"
        "                self.ctx = ctx\n"
        "                self.cwd = str(ctx['workspace'])\n"
        "            def execute(self, command, **kw):\n"
        "                return 'dummy:' + command\n"
        "        return Backend(ctx)\n"
        "    api.register_shell_backend('dummy', factory)\n",
    )


def test_plugin_api_validates_shell_backend_registration() -> None:
    api = PluginAPI("plugin/x.py")
    api.register_shell_backend("my-runtime", lambda ctx: None)
    assert "my-runtime" in api.shell_backends
    with pytest.raises(ValueError):
        api.register_shell_backend("local", lambda ctx: None)
    with pytest.raises(ValueError):
        api.register_shell_backend("sandbox", lambda ctx: None)
    with pytest.raises(ValueError):
        api.register_shell_backend("bad name!", lambda ctx: None)
    with pytest.raises(TypeError):
        api.register_shell_backend("ok", "not-callable")  # type: ignore[arg-type]


def test_load_plugin_apis_exposes_shell_backends(tmp_path: Path) -> None:
    _dummy_plugin(tmp_path)
    apis = load_plugin_apis(tmp_path)
    assert len(apis) == 1
    assert "dummy" in apis[0].shell_backends


def test_resolve_plugin_shell_backend(tmp_path: Path, monkeypatch) -> None:
    _dummy_plugin(tmp_path)
    monkeypatch.setenv("AGENT3_SHELL_BACKEND", "dummy")
    backend, label = resolve_shell_backend(tmp_path)
    assert label == "plugin:dummy"
    assert backend is not None
    assert backend.cwd == str(tmp_path)
    assert backend.ctx["root_dir"] == str(tmp_path)
    assert backend.ctx["virtual_mode"] is True
    assert backend.execute("echo hi") == "dummy:echo hi"


def test_resolve_unknown_backend_fails_closed(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("AGENT3_SHELL_BACKEND", "missing-backend")
    with pytest.raises(ShellBackendError, match="Refusing to fall back"):
        resolve_shell_backend(tmp_path)


def test_resolve_broken_plugin_factory_fails_closed(tmp_path: Path, monkeypatch) -> None:
    _write_plugin(
        tmp_path,
        "broken",
        "def register(api):\n"
        "    def boom(ctx):\n"
        "        raise RuntimeError('sdk down')\n"
        "    api.register_shell_backend('broken', boom)\n",
    )
    monkeypatch.setenv("AGENT3_SHELL_BACKEND", "broken")
    with pytest.raises(ShellBackendError, match="sdk down"):
        resolve_shell_backend(tmp_path)


def test_resolve_invalid_plugin_backend_fails_closed(tmp_path: Path, monkeypatch) -> None:
    _write_plugin(
        tmp_path,
        "badreturn",
        "def register(api):\n"
        "    api.register_shell_backend('badreturn', lambda ctx: object())\n",
    )
    monkeypatch.setenv("AGENT3_SHELL_BACKEND", "badreturn")
    with pytest.raises(ShellBackendError, match="did not return"):
        resolve_shell_backend(tmp_path)


def test_resolve_local_defaults_to_deepagents_backend(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.delenv("AGENT3_SHELL_BACKEND", raising=False)
    monkeypatch.delenv("AGENT3_SANDBOX", raising=False)
    backend, label = resolve_shell_backend(tmp_path)
    assert backend is None
    assert label == "local"


def test_substrate_uses_plugin_shell_backend(tmp_path: Path, monkeypatch) -> None:
    from agent3.core import substrate as SUB

    cap: dict = {}
    monkeypatch.setattr(SUB, "build_agent", lambda **kw: cap.update(kw) or "AGENT")
    ws = tmp_path / "ws"
    ws.mkdir()
    _dummy_plugin(ws)
    monkeypatch.setenv("AGENT3_SHELL_BACKEND", "dummy")
    flags = {
        "model": object(),
        "security": "standard",
        "web": False,
        "browser": False,
        "vision": False,
        "tts": False,
        "imagegen": False,
        "stt": False,
        "video": False,
        "a2a_client": False,
        "mcp_servers": False,
        "cognition": False,
        "worldgraph": False,
        "workflow": False,
    }
    sub = SUB.DeepAgentsSubstrate(**flags)
    sub.build(ws)
    assert sub.last_shell_backend == "plugin:dummy"
    assert cap["backend"].execute("x") == "dummy:x"
