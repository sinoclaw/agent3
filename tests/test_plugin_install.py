"""Installed plugin store: manifest, install/enable/disable/uninstall + loader gate."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from agent3.core import hooks
from agent3.core import plugin_store as PS


def _plugin_src(root: Path, name: str = "demo-plugin", *, enabled: bool = False) -> Path:
    d = root / "src"
    d.mkdir(parents=True, exist_ok=True)
    (d / "plugin.json").write_text(
        json.dumps(
            {
                "name": name,
                "version": "1.2.3",
                "entry": "plugin.py",
                "description": "demo",
                "permissions": ["tools"],
                "enabled": enabled,
            }
        ),
        encoding="utf-8",
    )
    (d / "plugin.py").write_text(
        "from langchain_core.tools import tool\n"
        "@tool\n"
        "def installed_ping(text: str) -> str:\n"
        '    """Ping from an installed plugin."""\n'
        '    return "installed:" + text\n'
        "def register(api):\n"
        "    api.register_tool(installed_ping)\n",
        encoding="utf-8",
    )
    return d


def test_install_enable_gate_and_uninstall(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("AGENT3_HOME", str(tmp_path / "home"))
    monkeypatch.delenv("AGENT3_INSTALLED_PLUGINS", raising=False)
    src = _plugin_src(tmp_path)
    manifest = PS.install(str(src))
    assert manifest["name"] == "demo-plugin" and manifest["enabled"] is False

    # disabled + gate off => not loaded
    assert hooks.load_plugin_tools(None, kinds=("installed",)) == []

    PS.set_enabled("demo-plugin", True)
    assert hooks.load_plugin_tools(None, kinds=("installed",)) == []  # gate still off

    monkeypatch.setenv("AGENT3_INSTALLED_PLUGINS", "1")
    tools = hooks.load_plugin_tools(None, kinds=("installed",))
    assert [t.name for t in tools] == ["installed_ping"]
    assert tools[0].invoke({"text": "hi"}) == "installed:hi"

    PS.set_enabled("demo-plugin", False)
    assert hooks.load_plugin_tools(None, kinds=("installed",)) == []

    removed = PS.uninstall("demo-plugin")
    assert removed == PS.installed_root() / "demo-plugin"
    assert not removed.exists()
    with pytest.raises(ValueError):
        PS.set_enabled("demo-plugin", True)


def test_digest_detects_tampering_and_rehash_recovers(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("AGENT3_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("AGENT3_INSTALLED_PLUGINS", "1")
    src = _plugin_src(tmp_path, "digest-demo")
    installed = PS.install(str(src), enable=True)
    assert installed["digest"].startswith("sha256:")
    digest = installed["digest"]
    PS.set_enabled("digest-demo", False)
    PS.set_enabled("digest-demo", True)
    assert PS.get_installed("digest-demo")["valid"] is True

    plugin_file = PS.installed_root() / "digest-demo" / "plugin.py"
    plugin_file.write_text(plugin_file.read_text() + "\n# tampered\n", encoding="utf-8")
    entry = PS.get_installed("digest-demo")
    assert entry["valid"] is False
    assert any("digest mismatch" in e for e in entry["errors"])
    assert hooks.load_plugin_tools(None, kinds=("installed",)) == []

    manifest = PS.rehash("digest-demo")
    assert manifest["digest"] != digest
    assert PS.get_installed("digest-demo")["valid"] is True
    assert [t.name for t in hooks.load_plugin_tools(None, kinds=("installed",))] == [
        "installed_ping"
    ]

    plugin_file.write_text(plugin_file.read_text() + "\n# tampered again\n", encoding="utf-8")
    assert PS.get_installed("digest-demo")["valid"] is False
    updated = PS.update("digest-demo")
    assert PS.get_installed("digest-demo")["valid"] is True
    assert "# tampered" not in plugin_file.read_text()
    assert updated["digest"].startswith("sha256:")


def test_install_from_zip_and_tar_archives(tmp_path: Path, monkeypatch) -> None:
    import io
    import tarfile
    import zipfile

    monkeypatch.setenv("AGENT3_HOME", str(tmp_path / "home"))
    src = _plugin_src(tmp_path, "zip-demo")
    manifest = (src / "plugin.json").read_text()
    code = (src / "plugin.py").read_text()

    zip_path = tmp_path / "zip-demo.zip"
    with zipfile.ZipFile(zip_path, "w") as zf:
        zf.writestr("wrapped/plugin.json", manifest)
        zf.writestr("wrapped/plugin.py", code)
    installed = PS.install(str(zip_path), enable=True)
    assert installed["name"] == "zip-demo"
    assert PS.get_installed("zip-demo")["valid"] is True

    tgz_path = tmp_path / "tgz-plugin.tar.gz"
    with tarfile.open(tgz_path, "w:gz") as tf:
        for name, data in (("plugin.json", manifest), ("plugin.py", code)):
            raw = data.encode()
            info = tarfile.TarInfo(name)
            info.size = len(raw)
            tf.addfile(info, io.BytesIO(raw))
    tgz = PS.install(str(tgz_path), name="tgz-plugin")
    assert tgz["name"] == "tgz-plugin"
    assert PS.get_installed("tgz-plugin")["valid"] is True

    evil = tmp_path / "evil.zip"
    with zipfile.ZipFile(evil, "w") as zf:
        zf.writestr("../escape.py", "print('x')")
    with pytest.raises(ValueError, match="escapes plugin dir"):
        PS.install(str(evil))


def test_install_from_remote_archive_url(tmp_path: Path, monkeypatch) -> None:
    import io
    import zipfile

    monkeypatch.setenv("AGENT3_HOME", str(tmp_path / "home"))
    src = _plugin_src(tmp_path, "remote-demo")
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("wrap/plugin.json", (src / "plugin.json").read_text())
        zf.writestr("wrap/plugin.py", (src / "plugin.py").read_text())

    class _Resp(io.BytesIO):
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    calls = []

    def _fake_urlopen(url, timeout=30):
        calls.append((url, timeout))
        return _Resp(buf.getvalue())

    monkeypatch.setattr(PS.urllib.request, "urlopen", _fake_urlopen)
    res = PS.install("https://example.com/dl/remote-demo.zip?token=x", enable=True)
    assert res["name"] == "remote-demo"
    assert calls == [("https://example.com/dl/remote-demo.zip?token=x", 30)]
    assert PS.get_installed("remote-demo")["enabled"] is True


def test_install_and_update_from_subdir(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("AGENT3_HOME", str(tmp_path / "home"))
    repo = tmp_path / "monorepo"
    inner = repo / "plugins" / "hello"
    inner.mkdir(parents=True)
    src = _plugin_src(tmp_path, "hello-plugin")
    (inner / "plugin.json").write_text((src / "plugin.json").read_text(), encoding="utf-8")
    (inner / "plugin.py").write_text((src / "plugin.py").read_text(), encoding="utf-8")

    source = f"{repo}#subdir=plugins/hello"
    manifest = PS.install(source, enable=True)
    assert manifest["name"] == "hello-plugin"
    assert manifest["source"] == source
    # auto-generated name uses subdir name when manifest is absent
    bare = repo / "plugins" / "bare"
    bare.mkdir(parents=True)
    (bare / "plugin.py").write_text((src / "plugin.py").read_text(), encoding="utf-8")
    auto = PS.install(f"{repo}#subdir=plugins/bare")
    assert auto["name"] == "bare"

    data = json.loads((inner / "plugin.json").read_text())
    data["version"] = "2.0.0"
    (inner / "plugin.json").write_text(json.dumps(data), encoding="utf-8")
    updated = PS.update("hello-plugin")
    assert updated["version"] == "2.0.0" and updated["enabled"] is True

    with pytest.raises(ValueError, match="inside the repo"):
        PS.install(f"{repo}#subdir=../escape")
    with pytest.raises(ValueError, match="not found"):
        PS.install(f"{repo}#subdir=plugins/missing")


def test_check_load_installed_executes_enabled_plugins(tmp_path: Path, monkeypatch, capsys) -> None:
    from agent3.cli.plugins import cmd_plugins

    monkeypatch.setenv("AGENT3_HOME", str(tmp_path / "home"))
    monkeypatch.delenv("AGENT3_INSTALLED_PLUGINS", raising=False)
    src = _plugin_src(tmp_path, "check-demo")
    PS.install(str(src), enable=True)
    rc = cmd_plugins(["check", "--load-installed", "--json"])
    data = json.loads(capsys.readouterr().out)
    assert rc == 0 and data["ok"] is True
    assert data["installed_loaded"]["check-demo"]["tools"] == 1

    deny = _plugin_src(tmp_path / "deny", "check-deny")
    before = json.loads((deny / "plugin.json").read_text())
    before["permissions"] = []
    (deny / "plugin.json").write_text(json.dumps(before), encoding="utf-8")
    PS.install(str(deny), enable=True)
    rc = cmd_plugins(["check", "--load-installed", "--json"])
    data = json.loads(capsys.readouterr().out)
    assert rc == 1 and data["ok"] is False
    assert any("check-deny" in e and "failed to load" in e for e in data["errors"])
    assert "check-deny" not in data["installed_loaded"]


def test_scaffold_creates_installable_plugin(tmp_path: Path, monkeypatch, capsys) -> None:
    from agent3.cli.plugins import cmd_plugins

    monkeypatch.setenv("AGENT3_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("AGENT3_INSTALLED_PLUGINS", "1")
    created = PS.scaffold("scaffold-demo", tmp_path / "out", description="demo scaffold")
    assert (created / "plugin.json").is_file()
    assert (created / "plugin.py").is_file()
    assert (created / "README.md").is_file()
    with pytest.raises(ValueError, match="already exists"):
        PS.scaffold("scaffold-demo", tmp_path / "out")
    with pytest.raises(ValueError, match="unknown permission"):
        PS.scaffold("other-demo", tmp_path / "out", permissions=["root"])

    PS.install(str(created), enable=True)
    tools = hooks.load_plugin_tools(None, kinds=("installed",))
    assert [t.name for t in tools] == ["scaffold_demo_ping"]
    assert tools[0].invoke({"text": "hi"}) == "scaffold-demo: hi"

    assert (
        cmd_plugins(["scaffold", "cli-scaffold", "--dir", str(tmp_path / "cli-out"), "--json"]) == 0
    )
    data = json.loads(capsys.readouterr().out)
    assert data["name"] == "cli-scaffold" and Path(data["dir"]).is_dir()


def test_update_preserves_enabled_and_backs_up(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("AGENT3_HOME", str(tmp_path / "home"))
    src = _plugin_src(tmp_path, "update-demo")
    PS.install(str(src), enable=True)
    data = json.loads((src / "plugin.json").read_text())
    data["version"] = "1.3.0"
    (src / "plugin.json").write_text(json.dumps(data), encoding="utf-8")
    py = (src / "plugin.py").read_text().replace("installed:", "installed-v2:")
    (src / "plugin.py").write_text(py, encoding="utf-8")

    updated = PS.update("update-demo")
    assert updated["version"] == "1.3.0"
    assert updated["enabled"] is True
    backup = Path(updated["backup"])
    assert backup.is_dir() and (backup / "plugin.json").is_file()
    old_version = json.loads((backup / "plugin.json").read_text())["version"]
    assert old_version == "1.2.3"
    # hidden backup dir is not listed as an installed plugin
    assert [e["name"] for e in PS.installed_entries()] == ["update-demo"]

    manifest_path = PS.installed_root() / "update-demo" / "plugin.json"
    m = json.loads(manifest_path.read_text())
    m.pop("source", None)
    manifest_path.write_text(json.dumps(m), encoding="utf-8")
    with pytest.raises(ValueError, match="no recorded source"):
        PS.update("update-demo")


def test_rollback_restores_previous_version(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("AGENT3_HOME", str(tmp_path / "home"))
    src = _plugin_src(tmp_path, "rollback-demo")
    PS.install(str(src), enable=True)
    old_version = json.loads((src / "plugin.json").read_text())["version"]
    data = json.loads((src / "plugin.json").read_text())
    data["version"] = "2.0.0"
    (src / "plugin.json").write_text(json.dumps(data), encoding="utf-8")
    py = (src / "plugin.py").read_text().replace("installed:", "installed-v2:")
    (src / "plugin.py").write_text(py, encoding="utf-8")
    PS.update("rollback-demo")
    assert PS.get_installed("rollback-demo")["version"] == "2.0.0"
    assert PS.list_backups("rollback-demo")

    restored = PS.rollback("rollback-demo")
    assert restored["version"] == old_version
    assert restored["enabled"] is True
    assert restored["restored_from"]
    entry = PS.get_installed("rollback-demo")
    assert entry["valid"] is True and entry["version"] == old_version
    assert PS.list_backups("rollback-demo")  # the rolled-back 2.0.0 is preserved

    with pytest.raises(ValueError, match="invalid backup name"):
        PS.rollback("rollback-demo", backup="../evil")
    fresh = _plugin_src(tmp_path, "no-backup-demo")
    PS.install(str(fresh))
    with pytest.raises(ValueError, match="has no backups"):
        PS.rollback("no-backup-demo")


def test_installed_plugin_permissions_are_enforced(tmp_path: Path, monkeypatch, caplog) -> None:
    import logging

    monkeypatch.setenv("AGENT3_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("AGENT3_INSTALLED_PLUGINS", "1")
    src = _plugin_src(tmp_path, "perm-deny")
    data = json.loads((src / "plugin.json").read_text())
    data["permissions"] = []
    (src / "plugin.json").write_text(json.dumps(data), encoding="utf-8")
    PS.install(str(src), enable=True)
    with caplog.at_level(logging.WARNING, logger="agent3.hooks"):
        tools = hooks.load_plugin_tools(None, kinds=("installed",))
    assert tools == []
    assert "missing manifest permission 'tools'" in caplog.text


def test_install_rejects_builtin_name_and_bad_entry(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("AGENT3_HOME", str(tmp_path / "home"))
    src = _plugin_src(tmp_path, "clarify")
    with pytest.raises(ValueError, match="collides with a builtin"):
        PS.install(str(src))

    bad = tmp_path / "bad"
    bad.mkdir()
    (bad / "plugin.json").write_text(
        json.dumps({"name": "bad-one", "version": "0.1", "entry": "../escape.py"}),
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="relative path"):
        PS.install(str(bad))

    bad2 = tmp_path / "bad2"
    bad2.mkdir()
    (bad2 / "plugin.json").write_text(
        json.dumps(
            {
                "name": "bad-two",
                "version": "0.1",
                "entry": "missing.py",
                "permissions": ["tools"],
            }
        ),
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="entry file not found"):
        PS.install(str(bad2))


def test_plugin_cli_install_enable_list_info_uninstall(tmp_path: Path, monkeypatch, capsys) -> None:
    from agent3.cli.plugins import cmd_plugins

    monkeypatch.setenv("AGENT3_HOME", str(tmp_path / "home"))
    src = _plugin_src(tmp_path, "cli-demo")
    assert cmd_plugins(["install", str(src), "--json"]) == 0
    data = json.loads(capsys.readouterr().out)
    assert data["name"] == "cli-demo" and data["enabled"] is False

    assert cmd_plugins(["enable", "cli-demo"]) == 0
    out = capsys.readouterr().out
    assert "enabled cli-demo" in out and "AGENT3_INSTALLED_PLUGINS=1" in out

    assert cmd_plugins(["list", "--json"]) == 0
    listed = json.loads(capsys.readouterr().out)
    assert any(e["name"] == "cli-demo" and e["enabled"] for e in listed["installed"])

    assert cmd_plugins(["info", "cli-demo", "--json"]) == 0
    info = json.loads(capsys.readouterr().out)
    assert info["name"] == "cli-demo" and info["valid"] is True

    data = json.loads((src / "plugin.json").read_text())
    data["version"] = "1.4.0"
    (src / "plugin.json").write_text(json.dumps(data), encoding="utf-8")
    assert cmd_plugins(["update", "cli-demo", "--json"]) == 0
    upd = json.loads(capsys.readouterr().out)
    assert upd["version"] == "1.4.0" and upd["enabled"] is True and upd["backup"]

    assert cmd_plugins(["disable", "cli-demo"]) == 0
    capsys.readouterr()
    assert cmd_plugins(["uninstall", "cli-demo"]) == 0
    capsys.readouterr()
    assert PS.get_installed("cli-demo") is None
    assert cmd_plugins(["info", "cli-demo"]) == 1


def test_compatibility_eviction_retry_and_doctor(tmp_path: Path, monkeypatch) -> None:
    from agent3.cli import doctor as D

    monkeypatch.setenv("AGENT3_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("AGENT3_INSTALLED_PLUGINS", "1")
    bad = _plugin_src(tmp_path / "bad", "bad-spec")
    doc = json.loads((bad / "plugin.json").read_text())
    doc["requires_agent3"] = ">=>"
    (bad / "plugin.json").write_text(json.dumps(doc), encoding="utf-8")
    with pytest.raises(ValueError, match="version specifier"):
        PS.install(str(bad))

    src = _plugin_src(tmp_path, "compat-demo")
    doc = json.loads((src / "plugin.json").read_text())
    doc["requires_agent3"] = ">=99.0"
    doc["requires_python"] = ">=3.9"
    (src / "plugin.json").write_text(json.dumps(doc), encoding="utf-8")
    with pytest.raises(ValueError, match="incompatible"):
        PS.install(str(src), enable=True)

    doc["requires_agent3"] = ">=0.1"
    (src / "plugin.json").write_text(json.dumps(doc), encoding="utf-8")
    installed = PS.install(str(src), enable=True)
    assert installed["requires_agent3"] == ">=0.1"
    assert installed["requires_python"] == ">=3.9"
    assert [t.name for t in hooks.load_plugin_tools(None, kinds=("installed",))] == [
        "installed_ping"
    ]

    monkeypatch.setattr(PS, "current_agent3_version", lambda: "0.0.1")
    entry = PS.get_installed("compat-demo")
    assert entry["compat_errors"] and "requires agent3 >=0.1" in entry["compat_errors"][0]
    assert D.check_plugins().status == D.FAIL
    summary = PS.reconcile_evictions()
    assert summary["evicted"] == ["compat-demo"]
    entry = PS.get_installed("compat-demo")
    assert entry["enabled"] is False and entry["evicted"] is True
    assert hooks.load_plugin_tools(None, kinds=("installed",)) == []
    ledger = PS.read_evictions()
    assert ledger["compat-demo"]["enabled"] is True
    assert "requires agent3 >=0.1" in ledger["compat-demo"]["reason"]
    assert (PS.eviction_file().stat().st_mode & 0o777) == 0o600
    check = D.check_plugins_disabled_by_update()
    assert check.status == D.WARN and "compat-demo" in check.detail

    retry = PS.retry_evicted(fetch_updates=False)
    assert retry["pending"] and not retry["restored"]
    monkeypatch.setattr(PS, "current_agent3_version", lambda: "0.261.0")
    retry = PS.retry_evicted(fetch_updates=False)
    assert retry["restored"] == ["compat-demo"]
    entry = PS.get_installed("compat-demo")
    assert entry["enabled"] is True and entry["evicted"] is False
    assert D.check_plugins_disabled_by_update().status == D.OK


def test_update_retries_evicted_plugin_from_source(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("AGENT3_HOME", str(tmp_path / "home"))
    src = _plugin_src(tmp_path, "retry-update")
    doc = json.loads((src / "plugin.json").read_text())
    doc["requires_agent3"] = ">=0.261"
    (src / "plugin.json").write_text(json.dumps(doc), encoding="utf-8")
    PS.install(str(src), enable=True)

    monkeypatch.setattr(PS, "current_agent3_version", lambda: "0.260.0")
    assert PS.reconcile_evictions()["evicted"] == ["retry-update"]
    assert "retry-update" in PS.read_evictions()

    doc = json.loads((src / "plugin.json").read_text())
    doc["version"] = "2.0.0"
    doc["requires_agent3"] = ">=0.260"
    (src / "plugin.json").write_text(json.dumps(doc), encoding="utf-8")
    updated = PS.update("retry-update")
    assert updated["version"] == "2.0.0" and updated["enabled"] is True
    assert PS.read_evictions() == {}


def test_manual_disable_clears_eviction_record(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("AGENT3_HOME", str(tmp_path / "home"))
    src = _plugin_src(tmp_path, "manual-off")
    doc = json.loads((src / "plugin.json").read_text())
    doc["requires_agent3"] = ">=0.1"
    (src / "plugin.json").write_text(json.dumps(doc), encoding="utf-8")
    PS.install(str(src), enable=True)
    monkeypatch.setattr(PS, "current_agent3_version", lambda: "0.0.1")
    PS.reconcile_evictions()
    assert "manual-off" in PS.read_evictions()
    PS.set_enabled("manual-off", False)
    assert "manual-off" not in PS.read_evictions()
