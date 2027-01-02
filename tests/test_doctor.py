"""``agent3 doctor`` — read-only self-diagnosis (offline checks + bounded --live probes)."""

from __future__ import annotations

import json
import os
from pathlib import Path

from agent3.cli import doctor as D
from agent3.infra import config as C
from agent3.infra import store


def _by_name(checks: list[D.Check]) -> dict[str, D.Check]:
    return {c.name: c for c in checks}


# -- offline checks -----------------------------------------------------------
def test_version_check_flags_a_stale_editable_install() -> None:
    import importlib.metadata as md

    from agent3 import __version__

    c = D.check_version()
    assert c.status in (D.OK, D.WARN) and c.name == "version"
    assert __version__ in c.detail
    assert (
        "in sync" in c.detail
        or "dist metadata says" in c.detail
        or "no installed metadata" in c.detail
    )
    try:
        dist = md.version("agent3")
    except Exception:
        dist = ""
    # an editable install runs the repo source, so a lagging dist-info is reported as ok
    assert (c.status == D.OK) == (dist == __version__ or D._editable_install())


def test_repo_check_reports_the_commit() -> None:
    c = D.check_repo()
    assert c.status == D.OK and "@" in c.detail


def test_harness_check_on_the_shipped_self_dir() -> None:
    c = D.check_harness()
    assert c.status == D.OK and "skill(s)" in c.detail


def test_harness_check_flags_broken_hooks_and_plugins(tmp_path: Path) -> None:
    d = tmp_path / "self"
    (d / "skills").mkdir(parents=True)
    (d / "systemprompt.md").write_text("hi", encoding="utf-8")
    (d / "hooks.json").write_text("{not json", encoding="utf-8")
    c = D.check_harness(d)
    assert c.status == D.FAIL and "hooks.json" in c.detail

    (d / "hooks.json").write_text('{"hooks": {}}', encoding="utf-8")
    (d / "plugin").mkdir()
    (d / "plugin" / "bad.py").write_text("def register(api):\n    return (\n", encoding="utf-8")
    c2 = D.check_harness(d)
    assert c2.status == D.FAIL and "plugin/bad.py" in c2.detail

    (d / "plugin" / "bad.py").unlink()
    assert D.check_harness(d).status == D.OK
    assert D.check_harness(tmp_path / "nope").status == D.FAIL


def test_harness_check_flags_a_missing_prompt(tmp_path: Path) -> None:
    d = tmp_path / "self"
    d.mkdir()
    c = D.check_harness(d)
    assert c.status == D.FAIL and "systemprompt.md" in c.detail


def test_llm_check_uses_hermes_config_credentials(tmp_path: Path, monkeypatch) -> None:
    for name in ("AGENT3_LLM_BASE_URL", "AGENT3_LLM_API_KEY"):
        monkeypatch.delenv(name, raising=False)
    cfg = tmp_path / "config.yaml"
    cfg.write_text(
        "providers:\n  deepseek:\n    base_url: https://api.deepseek.com/v1\n    api_key: sk-test\n",
        encoding="utf-8",
    )
    monkeypatch.setenv("AGENT3_HERMES_CONFIG", str(cfg))
    c = D.check_llm()
    assert c.status == D.OK and "api.deepseek.com" in c.detail and "sk-test" not in c.detail


def test_llm_check_fails_without_credentials(tmp_path: Path, monkeypatch) -> None:
    for name in ("AGENT3_LLM_BASE_URL", "AGENT3_LLM_API_KEY"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("AGENT3_HERMES_CONFIG", str(tmp_path / "none.yaml"))
    assert D.check_llm().status == D.FAIL


def test_fallback_check_three_shapes(tmp_path: Path, monkeypatch) -> None:
    for name in ("AGENT3_FALLBACK_MODEL", "AGENT3_FALLBACK_BASE_URL", "AGENT3_FALLBACK_API_KEY"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("AGENT3_HERMES_CONFIG", str(tmp_path / "none.yaml"))
    assert D.check_fallback_model().status == D.WARN  # nothing configured

    monkeypatch.setenv("AGENT3_FALLBACK_MODEL", "deepseek-chat")  # primary endpoint
    c = D.check_fallback_model()
    assert c.status == D.WARN and "primary endpoint" in c.detail

    monkeypatch.setenv("AGENT3_FALLBACK_BASE_URL", "https://backup.example/v1")
    assert D.check_fallback_model().status == D.WARN  # key missing

    monkeypatch.setenv("AGENT3_FALLBACK_API_KEY", "k")
    assert D.check_fallback_model().status == D.OK


def test_switch_check_reports_paused_and_failure_streak(monkeypatch) -> None:
    from agent3.core import switch

    assert D.check_switch().status == D.OK and "not paused" in D.check_switch().detail

    monkeypatch.setenv("AGENT3_BREAKER_FAILURES", "4")
    switch.note_failure("model down")
    c = D.check_switch()
    assert c.status == D.OK and "1/4" in c.detail

    switch.pause(reason="维护", by="cli")
    paused = D.check_switch()
    assert paused.status == D.WARN and "paused" in paused.detail and "resume" in paused.hint

    switch.resume()
    assert D.check_switch().status == D.OK


def test_cron_check_counts_jobs_and_overdue_ones(tmp_path: Path, monkeypatch) -> None:
    from agent3.tools.cron import CronStore

    path = tmp_path / "cron.json"
    monkeypatch.setenv("AGENT3_CRON_FILE", str(path))
    assert D.check_cron().status == D.OK and "no cron store" in D.check_cron().detail

    s = CronStore(path)
    s.add("every 30m", "ping", "s:1", now=1000.0)
    c = D.check_cron(now=1100.0)
    assert c.status == D.OK and "1 job(s)" in c.detail

    stale = D.check_cron(now=1000.0 + 3600)  # an hour later the job never ran
    assert stale.status == D.WARN and "overdue" in stale.detail


def test_output_dir_check_reports_leftover_inflight_markers(tmp_path: Path) -> None:
    sdir = tmp_path / "sessions" / "abc"
    sdir.mkdir(parents=True)
    assert D.check_output_dir(tmp_path).status == D.OK

    # a dead pid ⇒ the marker was left behind by a crashed process
    store.write_inflight(sdir, {"session": "s:1", "turn": 1, "user": "hi", "pid": 0})
    c = D.check_output_dir(tmp_path)
    assert c.status == D.WARN and "leftover inflight marker" in c.detail and "abc" in c.detail

    # a live pid ⇒ the turn is in flight right now (healthy, not a warning)
    store.write_inflight(sdir, {"session": "s:1", "turn": 1, "user": "hi", "pid": os.getpid()})
    c2 = D.check_output_dir(tmp_path)
    assert c2.status == D.OK and "1 turn(s) in flight" in c2.detail and "abc" in c2.detail

    # one stale marker still wins over a live one
    dead = tmp_path / "sessions" / "dead"
    dead.mkdir(parents=True)
    store.write_inflight(dead, {"session": "s:2", "turn": 1, "pid": 0})
    c3 = D.check_output_dir(tmp_path)
    assert c3.status == D.WARN and "dead" in c3.detail


def test_output_dir_check_is_ok_when_the_dir_does_not_exist(tmp_path: Path) -> None:
    c = D.check_output_dir(tmp_path / "missing")
    assert c.status == D.OK and "no output dir" in c.detail


def test_a2a_check_reads_the_token_and_peer_files(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("AGENT3_HOME", str(tmp_path))
    c = D.check_a2a()
    assert c.status == D.OK and "no token file" in c.detail and "0 A2A peer(s)" in c.detail

    token = tmp_path / "a2a_token"
    token.write_text("x", encoding="utf-8")
    token.chmod(0o644)
    (tmp_path / "a2a_peers.json").write_text("{broken", encoding="utf-8")
    c2 = D.check_a2a()
    assert c2.status == D.WARN and "world readable" in c2.detail and "not valid JSON" in c2.detail

    token.chmod(0o600)
    (tmp_path / "a2a_peers.json").write_text(
        '{"hermes": "http://127.0.0.1:9900"}', encoding="utf-8"
    )
    assert D.check_a2a().status == D.OK


def test_disk_check(tmp_path: Path) -> None:
    c = D.check_disk(tmp_path)
    assert c.status in (D.OK, D.WARN, D.FAIL) and "GB free" in c.detail


def test_deps_check_reports_installed_extras() -> None:
    c = D.check_optional_deps()
    assert c.status in (D.OK, D.WARN) and c.name == "deps"


def test_memory_check_warns_when_nothing_listens(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("AGENT3_HINDSIGHT_URL", "http://127.0.0.1:1")
    c = D.check_memory()
    assert c.status == D.WARN and "not reachable" in c.detail


def test_python_env_and_tls_ca_checks() -> None:
    c = D.check_python_env()
    assert c.status == D.OK and "Python" in c.detail and "sqlite" in c.detail
    t = D.check_tls_ca()
    assert t.status == D.OK and "CA certificate(s)" in t.detail


def test_config_file_check_valid_and_broken(tmp_path: Path) -> None:
    ok = tmp_path / "gateway.yaml"
    ok.write_text("model: deepseek-chat\n", encoding="utf-8")
    c = D.check_config_file(ok)
    assert c.status == D.OK and "parsed" in c.detail
    bad = tmp_path / "bad.yaml"
    bad.write_text("model: [\n", encoding="utf-8")
    assert D.check_config_file(bad).status == D.FAIL
    assert D.check_config_file(tmp_path / "missing.yaml").status == D.OK


def test_external_tools_and_tools_availability(monkeypatch) -> None:
    c = D.check_external_tools()
    assert c.status in (D.OK, D.WARN) and "git" in c.detail and "rg" in c.detail
    monkeypatch.setenv("AGENT3_PLUGIN_TOOLS", "1")
    monkeypatch.setenv("AGENT3_COMPUTER_USE", "0")
    t = D.check_tools_availability()
    assert t.status == D.OK and "plugin_tools=on" in t.detail and "computer_use=off" in t.detail


def test_mcp_security_flags_suspicious_stdio(tmp_path: Path, monkeypatch) -> None:
    cfg = tmp_path / "mcp.json"
    cfg.write_text('{"servers": {"safe": {"url": "https://example.com/mcp"}}}', encoding="utf-8")
    cfg.chmod(0o600)
    monkeypatch.setenv("AGENT3_MCP_CONFIG", str(cfg))
    assert D.check_mcp_security().status == D.OK
    cfg.write_text(
        '{"servers": {"bad": {"command": "bash", "args": ["-c", "echo hi; rm -rf /tmp/x"]}}}',
        encoding="utf-8",
    )
    c = D.check_mcp_security()
    assert c.status == D.WARN and "bad" in c.detail and "suspicious" in c.detail
    cfg.chmod(0o644)
    assert "group/world readable" in D.check_mcp_security().detail


def test_skills_hub_check_taps(tmp_path: Path, monkeypatch) -> None:
    from agent3.core import skill_hub as SKH

    home = tmp_path / "home"
    monkeypatch.setenv("AGENT3_HOME", str(home))
    assert D.check_skills_hub().status == D.OK
    missing = tmp_path / "missing_tap"
    SKH.save_taps(home, {"local": {"type": "dir", "path": str(missing)}})
    c = D.check_skills_hub()
    assert c.status == D.WARN and "missing dirs" in c.detail
    SKH.save_taps(home, {"local": {"type": "dir", "path": str(tmp_path)}})
    assert D.check_skills_hub().status == D.OK
    (home / SKH.TAPS_FILE).write_text("{broken", encoding="utf-8")
    assert D.check_skills_hub().status == D.WARN


def test_plugins_shadowed_check(tmp_path: Path) -> None:
    d = tmp_path / "self"
    (d / "plugin").mkdir(parents=True)
    (d / "plugin" / "browser.py").write_text("def register(api):\n    pass\n", encoding="utf-8")
    c = D.check_plugins_shadowed(d)
    assert c.status == D.WARN and "harness/browser.py" in c.detail
    (d / "plugin" / "browser.py").unlink()
    assert D.check_plugins_shadowed(d).status == D.OK


def test_checkpoint_store_check(tmp_path: Path) -> None:
    c = D.check_checkpoint_store(tmp_path)
    assert c.status == D.OK and "0 file" in c.detail
    sess = tmp_path / "sessions" / "s1"
    sess.mkdir(parents=True)
    (sess / "graph_state.pkl").write_bytes(b"x" * 10)
    c2 = D.check_checkpoint_store(tmp_path)
    assert c2.status == D.OK and "1 file" in c2.detail


def test_gateway_supervision_check(monkeypatch) -> None:
    monkeypatch.setattr(D, "_systemd_show", lambda unit: {})
    assert D.check_gateway_supervision().status == D.OK
    monkeypatch.setattr(
        D,
        "_systemd_show",
        lambda unit: {
            "LoadState": "loaded",
            "ActiveState": "active",
            "SubState": "running",
            "MainPID": "123",
            "ExecStart": "/x/agent3 gateway",
        },
    )
    c = D.check_gateway_supervision()
    assert c.status == D.OK and "MainPID 123" in c.detail
    monkeypatch.setattr(
        D,
        "_systemd_show",
        lambda unit: {
            "LoadState": "loaded",
            "ActiveState": "inactive",
            "SubState": "dead",
            "MainPID": "0",
        },
    )
    assert D.check_gateway_supervision().status == D.WARN


def test_profiles_check(tmp_path: Path, monkeypatch) -> None:
    home = tmp_path / "home"
    monkeypatch.setenv("AGENT3_HOME", str(home))
    assert D.check_profiles().status == D.OK
    p = home / "profiles" / "coder"
    p.mkdir(parents=True)
    (p / "profile.yaml").write_text("memory_bank: agent3-coder\n", encoding="utf-8")
    c = D.check_profiles()
    assert c.status == D.OK and "coder" in c.detail
    bad = home / "profiles" / "Bad Name"
    bad.mkdir()
    assert D.check_profiles().status == D.WARN


def test_required_packages_and_security_advisories(tmp_path: Path, monkeypatch, capsys) -> None:
    from importlib import metadata

    from agent3.core import security_advisories as SA

    c = D.check_required_packages()
    assert c.status == D.OK and "required package(s)" in c.detail
    adv = SA.Advisory(
        id="test-adv",
        title="Test advisory",
        summary="s",
        url="https://example.com/a",
        compromised=(("certifi", frozenset({metadata.version("certifi")})),),
        remediation=("pip uninstall -y certifi",),
    )
    monkeypatch.setattr(SA, "ADVISORIES", (adv,))
    monkeypatch.setenv("AGENT3_HOME", str(tmp_path))
    hit = D.check_security_advisories()
    assert hit.status == D.WARN and "test-adv" in hit.detail and "certifi==" in hit.detail
    assert D.cmd_doctor(["--ack", "test-adv"]) == 0
    assert D.check_security_advisories().status == D.OK
    assert D.cmd_doctor(["--ack", "no-such-id"]) == 2
    capsys.readouterr()


def test_terminal_backend_check(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.delenv("AGENT3_SANDBOX", raising=False)
    monkeypatch.delenv("AGENT3_SHELL_BACKEND", raising=False)
    c = D.check_terminal_backend(tmp_path / "self")
    assert c.status == D.OK and "local" in c.detail
    d = tmp_path / "self"
    (d / "plugin").mkdir(parents=True)
    (d / "plugin" / "my_shell.py").write_text(
        'def register(api):\n    api.register_shell_backend("my-shell", lambda ctx: None)\n',
        encoding="utf-8",
    )
    monkeypatch.setenv("AGENT3_SHELL_BACKEND", "my-shell")
    c2 = D.check_terminal_backend(d)
    assert c2.status == D.OK and "harness/my_shell.py" in c2.detail
    monkeypatch.setenv("AGENT3_SHELL_BACKEND", "ghost-shell")
    c3 = D.check_terminal_backend(d)
    assert c3.status == D.WARN and "ghost-shell" in c3.detail


def test_config_drift_check(tmp_path: Path) -> None:
    cfg = tmp_path / "gateway.yaml"
    cfg.write_text(
        "channels:\n  - type: qq\n    id: qq-main\n    config: {app_id: '1'}\n", encoding="utf-8"
    )
    c = D.check_config_drift(cfg)
    assert c.status == D.OK and "1 channel(s)" in c.detail
    cfg.write_text(
        "channels:\n  - type: qq\n    id: qq-main\n    config: {}\nunknown_top: 1\n",
        encoding="utf-8",
    )
    c2 = D.check_config_drift(cfg)
    assert c2.status == D.WARN and "unknown_top" in c2.detail
    cfg.write_text("channels:\n  - id: no-type\n", encoding="utf-8")
    assert D.check_config_drift(cfg).status == D.FAIL
    assert D.check_config_drift(tmp_path / "missing.yaml").status == D.OK


# -- live probes --------------------------------------------------------------
def test_probe_model_reports_success_and_failure(monkeypatch) -> None:
    from agent3.core import llm

    class _Chat:
        def __init__(self, boom: Exception | None = None) -> None:
            self.boom = boom

        def invoke(self, text):
            if self.boom:
                raise self.boom

            class _Reply:
                content = "pong"

            return _Reply()

    monkeypatch.setattr(llm, "make_chat_model", lambda *a, **k: _Chat())
    ok, detail = D.probe_model("m")
    assert ok and "answered in" in detail

    monkeypatch.setattr(llm, "make_chat_model", lambda *a, **k: _Chat(RuntimeError("nope")))
    ok2, detail2 = D.probe_model("m")
    assert not ok2 and "RuntimeError: nope" in detail2


def test_live_providers_check(monkeypatch) -> None:
    import httpx

    from agent3.core import providers as P

    specs = {
        "a": P.ProviderSpec(name="a", api_mode="openai", base_url="https://a/v1", api_key="k"),
        "b": P.ProviderSpec(name="b", api_mode="anthropic", api_key="k"),
        "c": P.ProviderSpec(name="c", api_mode="openai", base_url="https://c/v1", api_key=""),
    }
    monkeypatch.setattr(P, "load_registry", lambda: specs)

    class _Resp:
        def __init__(self, code: int) -> None:
            self.status_code = code

    monkeypatch.setattr(httpx, "get", lambda *a, **k: _Resp(200))
    c = D.check_live_providers()
    assert c.status == D.OK and "1 ok" in c.detail and "skipped: b" in c.detail
    monkeypatch.setattr(httpx, "get", lambda *a, **k: _Resp(401))
    c2 = D.check_live_providers()
    assert c2.status == D.WARN and "auth rejected" in c2.detail


# -- driver / CLI -------------------------------------------------------------
def test_run_checks_offline_has_no_live_probes(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("AGENT3_HERMES_CONFIG", str(tmp_path / "none.yaml"))
    monkeypatch.setenv("AGENT3_CRON_FILE", str(tmp_path / "cron.json"))
    names = [c.name for c in D.run_checks(tmp_path, live=False)]
    assert "llm.live" not in names and "llm.credentials" in names and "gateway.state" in names


def test_run_checks_live_appends_the_probes(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr(D, "check_live_llm", lambda: D.Check("llm.live", D.OK, "fake"))
    monkeypatch.setattr(
        D, "check_live_fallback", lambda: D.Check("llm.live_fallback", D.OK, "fake")
    )
    monkeypatch.setattr(D, "check_live_memory", lambda: D.Check("memory.live", D.OK, "fake"))
    monkeypatch.setattr(D, "check_live_providers", lambda: D.Check("providers.live", D.OK, "fake"))
    checks = _by_name(D.run_checks(tmp_path, live=True))
    assert checks["llm.live"].detail == "fake" and checks["memory.live"].status == D.OK


def test_exit_code_is_one_only_on_failures() -> None:
    assert D.exit_code([D.Check("a", D.OK, "")]) == 0
    assert D.exit_code([D.Check("a", D.WARN, "")]) == 0
    assert D.exit_code([D.Check("a", D.OK, ""), D.Check("b", D.FAIL, "")]) == 1


def test_cmd_doctor_json_and_text(tmp_path: Path, monkeypatch, capsys) -> None:
    monkeypatch.setenv("AGENT3_HERMES_CONFIG", str(tmp_path / "none.yaml"))
    monkeypatch.setenv("AGENT3_CRON_FILE", str(tmp_path / "cron.json"))
    # An explicit (missing) --config keeps doctor off the host deployment's
    # REPO_ROOT/agent3-gateway.yaml + its .env, whose load_env_file() would put real
    # credentials into os.environ for the rest of the session.
    monkeypatch.setenv("AGENT3_HOME", str(tmp_path / "agent3_home"))
    monkeypatch.setattr(D, "check_llm", lambda: D.Check("llm.credentials", D.OK, "fake"))
    cfg = ["--config", str(tmp_path / "no-gateway.yaml")]
    assert D.cmd_doctor(["--output", str(tmp_path), "--json", *cfg]) in (0, 1)
    doc = json.loads(capsys.readouterr().out)
    assert doc["checks"] and "ok" in doc

    assert D.cmd_doctor(["--output", str(tmp_path), *cfg]) in (0, 1)
    out = capsys.readouterr().out
    assert "check(s):" in out and "llm.credentials" in out


def test_cmd_doctor_fails_a_broken_harness(tmp_path: Path, monkeypatch, capsys) -> None:
    h = tmp_path / "self"
    h.mkdir()
    monkeypatch.setenv("AGENT3_HOME", str(tmp_path / "agent3_home"))
    assert (
        D.cmd_doctor(
            [
                "--output",
                str(tmp_path),
                "--self-dir",
                str(h),
                "--config",
                str(tmp_path / "x.yaml"),
                "--json",
            ]
        )
        == 1
    )
    capsys.readouterr()


def test_cli_exposes_doctor() -> None:
    from agent3.cli import _COMMANDS

    assert "doctor" in _COMMANDS


def test_doctor_env_file_is_loaded_before_the_checks(tmp_path: Path, monkeypatch, capsys) -> None:
    cfg = tmp_path / "agent3-gateway.yaml"
    cfg.write_text("channels: []\n", encoding="utf-8")
    (tmp_path / "agent3-gateway.env").write_text(
        "AGENT3_FALLBACK_MODEL=deepseek-chat\n", encoding="utf-8"
    )
    monkeypatch.setenv("AGENT3_HERMES_CONFIG", str(tmp_path / "none.yaml"))
    monkeypatch.delenv("AGENT3_FALLBACK_MODEL", raising=False)
    assert C.gateway_env_file(cfg) == tmp_path / "agent3-gateway.env"

    D.cmd_doctor(["--config", str(cfg), "--output", str(tmp_path), "--json"])
    doc = json.loads(capsys.readouterr().out)
    by = {c["name"]: c for c in doc["checks"]}
    assert by["env.file"]["status"] == D.OK and "1 variable(s)" in by["env.file"]["detail"]
    assert (
        by["llm.fallback"]["status"] == D.WARN and "deepseek-chat" in by["llm.fallback"]["detail"]
    )


def test_entrypoint_check_catches_a_deleted_console_script(tmp_path: Path, monkeypatch) -> None:
    bindir = tmp_path / "bin"
    bindir.mkdir()
    monkeypatch.setattr(D.sys, "executable", str(bindir / "python"))
    missing = D.check_entrypoint()
    assert missing.status == D.FAIL and "203/EXEC" in missing.detail
    script = bindir / "agent3"
    script.write_text("#!/bin/sh\n", encoding="utf-8")
    script.chmod(0o755)
    assert D.check_entrypoint().status == D.OK


def test_check_plugins_reports_installed_health(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("AGENT3_HOME", str(tmp_path / "home"))
    ok = D.check_plugins()
    assert ok.name == "plugins" and ok.status == D.OK and "builtin" in ok.detail

    root = tmp_path / "home" / "plugins"
    bad = root / "broken-plugin"
    bad.mkdir(parents=True)
    (bad / "plugin.json").write_text(
        json.dumps(
            {
                "name": "broken-plugin",
                "version": "0.1.0",
                "entry": "plugin.py",
                "enabled": True,
            }
        ),
        encoding="utf-8",
    )
    (bad / "plugin.py").write_text("def register(api):\n    pass\n", encoding="utf-8")
    failed = D.check_plugins()
    assert failed.status == D.FAIL and "broken-plugin" in failed.detail


def test_doctor_skill_audit_warns_on_broad_mode(tmp_path: Path, monkeypatch) -> None:
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("AGENT3_HOME", str(home))
    audit = home / "skills-audit.jsonl"
    audit.write_text("", encoding="utf-8")
    audit.chmod(0o644)
    ck = D.check_skill_audit()
    assert ck.status == D.WARN and "mode 0644" in ck.detail and "chmod 600" in ck.hint
    audit.chmod(0o600)
    ck2 = D.check_skill_audit()
    assert ck2.status == D.OK


def test_doctor_skill_audit_warns_on_invalid(tmp_path: Path, monkeypatch) -> None:
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("AGENT3_HOME", str(home))
    audit = home / "skills-audit.jsonl"
    audit.write_text("{bad\n", encoding="utf-8")
    ck = D.check_skill_audit()
    assert ck.status == D.WARN and "invalid 1" in ck.detail
    audit.write_text("", encoding="utf-8")
    audit.chmod(0o600)
    ck2 = D.check_skill_audit()
    assert ck2.status == D.OK and "invalid 0" in ck2.detail


def test_web_surface_check_reports_modules_and_tokens(monkeypatch) -> None:
    monkeypatch.delenv("AGENT3_WEB_TOKEN", raising=False)
    monkeypatch.delenv("AGENT3_SERVE_TOKEN", raising=False)
    c = D.check_web_surface()
    assert c.status == D.OK and "importable" in c.detail and "unset" in c.detail
    monkeypatch.setenv("AGENT3_WEB_TOKEN", "x")
    monkeypatch.setenv("AGENT3_SERVE_TOKEN", "y")
    c2 = D.check_web_surface()
    assert c2.status == D.OK and "web token=set" in c2.detail and "serve token=set" in c2.detail
