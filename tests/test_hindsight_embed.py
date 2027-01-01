"""Embedded Hindsight launcher tests (no real daemon or pg0)."""

from __future__ import annotations

from pathlib import Path

from agent3.infra import hindsight_embed as he


def test_enabled_and_url_resolution(monkeypatch) -> None:
    monkeypatch.delenv("AGENT3_HINDSIGHT_URL", raising=False)
    monkeypatch.delenv("AGENT3_HINDSIGHT_EMBEDDED", raising=False)
    assert he.enabled() is True
    assert he.base_url() == "http://127.0.0.1:18899"

    monkeypatch.setenv("AGENT3_HINDSIGHT_URL", "http://example:1234")
    assert he.enabled() is False
    monkeypatch.delenv("AGENT3_HINDSIGHT_URL")
    monkeypatch.setenv("AGENT3_HINDSIGHT_EMBEDDED", "0")
    assert he.enabled() is False
    monkeypatch.setenv("AGENT3_HINDSIGHT_EMBEDDED", "1")
    monkeypatch.setenv("AGENT3_HINDSIGHT_PORT", "19999")
    monkeypatch.setenv("AGENT3_HINDSIGHT_HOST", "127.0.0.2")
    assert he.base_url() == "http://127.0.0.2:19999"


def test_llm_key_and_build_env(monkeypatch, tmp_path: Path) -> None:
    env_file = tmp_path / "gateway.env"
    env_file.write_text(
        "AGENT3_PROVIDER_DEEPSEEK_API_KEY=secret-from-file\nAGENT3_LLM_BASE_URL=http://llm.local\n",
        encoding="utf-8",
    )
    monkeypatch.setenv("AGENT3_HINDSIGHT_DATA_DIR", str(tmp_path / "hs"))
    monkeypatch.delenv("HINDSIGHT_API_LLM_API_KEY", raising=False)
    monkeypatch.delenv("AGENT3_PROVIDER_DEEPSEEK_API_KEY", raising=False)
    monkeypatch.delenv("AGENT3_LLM_API_KEY", raising=False)
    monkeypatch.setenv("PYTHONPATH", "/bad/path")
    monkeypatch.setattr(he.config, "gateway_env_file", lambda *a, **k: env_file)
    assert he._llm_api_key() == "secret-from-file"
    env = he._build_env(tmp_path / "hs")
    assert env["HINDSIGHT_API_LLM_API_KEY"] == "secret-from-file"
    assert env["HINDSIGHT_API_LLM_BASE_URL"] == "http://llm.local"
    assert env["HINDSIGHT_API_DATABASE_URL"].startswith("pg0?data_dir=")
    assert env["HINDSIGHT_API_EMBEDDINGS_PROVIDER"] == "onnx"
    assert env["HINDSIGHT_API_RERANKER_PROVIDER"] == "local"
    assert env["HINDSIGHT_API_RERANKER_LOCAL_MODEL"] == "hindsight-ai/hs-rerank-1"
    assert env["HINDSIGHT_API_RERANKER_LOCAL_FORCE_CPU"] == "1"
    assert env["HINDSIGHT_API_RERANKER_MAX_CANDIDATES"] == "80"
    assert env["HINDSIGHT_API_RERANKER_LOCAL_BUCKET_BATCHING"] == "1"
    assert "PYTHONPATH" not in env
    assert env["HF_HUB_OFFLINE"] == "1"
    monkeypatch.setenv("HINDSIGHT_API_LLM_API_KEY", "env-key")
    assert he._llm_api_key() == "env-key"


def test_ensure_running_healthy_short_circuit(monkeypatch) -> None:
    monkeypatch.setenv("AGENT3_HINDSIGHT_EMBEDDED", "1")
    monkeypatch.delenv("AGENT3_HINDSIGHT_URL", raising=False)
    monkeypatch.setattr(he, "_healthy", lambda: True)
    assert he.ensure_running() == "http://127.0.0.1:18899"


def test_ensure_running_starts_and_waits(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.setenv("AGENT3_HINDSIGHT_EMBEDDED", "1")
    monkeypatch.delenv("AGENT3_HINDSIGHT_URL", raising=False)
    monkeypatch.setenv("AGENT3_HINDSIGHT_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("AGENT3_HINDSIGHT_START_TIMEOUT", "2")
    api = tmp_path / "hindsight-api"
    api.write_text("#!/bin/sh\n", encoding="utf-8")
    monkeypatch.setenv("AGENT3_HINDSIGHT_API_BIN", str(api))
    calls = {"n": 0}

    def healthy() -> bool:
        calls["n"] += 1
        return calls["n"] > 1

    class Proc:
        pid = 4242

        def poll(self):
            return None

        def terminate(self):
            pass

    seen: dict = {}

    def fake_popen(cmd, **kwargs):
        seen["cmd"] = cmd
        seen["kwargs"] = kwargs
        return Proc()

    monkeypatch.setattr(he, "_prepare_dirs", lambda root: None)
    monkeypatch.setattr(he, "_healthy", healthy)
    monkeypatch.setattr(he.subprocess, "Popen", fake_popen)
    monkeypatch.setattr(he.time, "sleep", lambda s: None)
    assert he.ensure_running() == "http://127.0.0.1:18899"
    assert seen["cmd"][-2:] == ["--port", "18899"]
    assert seen["kwargs"]["start_new_session"] is True
    assert (tmp_path / "hindsight-daemon.pid").read_text() == "4242"


def test_ensure_running_reports_early_exit(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.setenv("AGENT3_HINDSIGHT_EMBEDDED", "1")
    monkeypatch.delenv("AGENT3_HINDSIGHT_URL", raising=False)
    monkeypatch.setenv("AGENT3_HINDSIGHT_DATA_DIR", str(tmp_path))
    api = tmp_path / "hindsight-api"
    api.write_text("#!/bin/sh\n", encoding="utf-8")
    monkeypatch.setenv("AGENT3_HINDSIGHT_API_BIN", str(api))
    monkeypatch.setattr(he, "_prepare_dirs", lambda root: None)
    monkeypatch.setattr(he, "_healthy", lambda: False)

    class Proc:
        pid = 7
        returncode = 3

        def poll(self):
            return 3

        def terminate(self):
            pass

    monkeypatch.setattr(he.subprocess, "Popen", lambda cmd, **kw: Proc())
    try:
        he.ensure_running()
        raise AssertionError("should raise")
    except RuntimeError as exc:
        assert "rc=3" in str(exc)


def test_healthy_probe(monkeypatch) -> None:
    class Resp:
        status = 200

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    monkeypatch.setattr(he.urllib.request, "urlopen", lambda url, timeout=3: Resp())
    assert he._healthy() is True
    monkeypatch.setattr(
        he.urllib.request,
        "urlopen",
        lambda url, timeout=3: (_ for _ in ()).throw(OSError("down")),
    )
    assert he._healthy() is False


def test_bad_port_falls_back_to_the_default(monkeypatch) -> None:
    monkeypatch.setenv("AGENT3_HINDSIGHT_PORT", "not-a-port")
    assert he._port() == he.DEFAULT_PORT


def test_env_file_handles_export_and_quotes(monkeypatch, tmp_path: Path) -> None:
    env_file = tmp_path / "gateway.env"
    env_file.write_text(
        "# comment\nexport HINDSIGHT_API_LLM_API_KEY='quoted-key'\nno-equals-line\n",
        encoding="utf-8",
    )
    monkeypatch.delenv("HINDSIGHT_API_LLM_API_KEY", raising=False)
    monkeypatch.delenv("AGENT3_PROVIDER_DEEPSEEK_API_KEY", raising=False)
    monkeypatch.delenv("AGENT3_LLM_API_KEY", raising=False)
    monkeypatch.setattr(he.config, "gateway_env_file", lambda *a, **k: env_file)
    assert he._llm_api_key() == "quoted-key"


def test_prepare_dirs_chowns_to_the_hindsight_user(monkeypatch, tmp_path: Path) -> None:
    chowned: list[tuple] = []
    monkeypatch.setattr(he.os, "geteuid", lambda: 0)
    monkeypatch.setattr(
        he.pwd, "getpwnam", lambda name: type("P", (), {"pw_uid": 900, "pw_gid": 901})()
    )
    monkeypatch.setattr(
        he.os, "chown", lambda path, uid, gid: chowned.append((Path(path).name, uid, gid))
    )
    he._prepare_dirs(tmp_path)
    assert (tmp_path / "pg0").is_dir() and ("pg0", 900, 901) in chowned

    monkeypatch.setattr(he.pwd, "getpwnam", lambda name: (_ for _ in ()).throw(KeyError(name)))
    try:
        he._prepare_dirs(tmp_path)
    except RuntimeError as exc:
        assert "hindsight" in str(exc)
    else:  # pragma: no cover
        raise AssertionError("expected RuntimeError")


def test_ensure_running_reports_a_missing_binary(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.setenv("AGENT3_HINDSIGHT_EMBEDDED", "1")
    monkeypatch.delenv("AGENT3_HINDSIGHT_URL", raising=False)
    monkeypatch.setenv("AGENT3_HINDSIGHT_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("AGENT3_HINDSIGHT_API_BIN", str(tmp_path / "nope"))
    monkeypatch.setattr(he, "_healthy", lambda: False)
    try:
        he.ensure_running()
    except RuntimeError as exc:
        assert "not found" in str(exc)
    else:  # pragma: no cover
        raise AssertionError("expected RuntimeError")


def test_ensure_running_reports_a_spawn_failure_and_a_timeout(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.setenv("AGENT3_HINDSIGHT_EMBEDDED", "1")
    monkeypatch.delenv("AGENT3_HINDSIGHT_URL", raising=False)
    monkeypatch.setenv("AGENT3_HINDSIGHT_DATA_DIR", str(tmp_path))
    api = tmp_path / "hindsight-api"
    api.write_text("#!/bin/sh\n", encoding="utf-8")
    monkeypatch.setenv("AGENT3_HINDSIGHT_API_BIN", str(api))
    monkeypatch.setattr(he, "_healthy", lambda: False)
    monkeypatch.setattr(he, "_prepare_dirs", lambda root: None)

    def boom(cmd, **kw):
        raise OSError("cannot spawn")

    monkeypatch.setattr(he.subprocess, "Popen", boom)
    try:
        he.ensure_running()
    except RuntimeError as exc:
        assert "failed to start" in str(exc)
    else:  # pragma: no cover
        raise AssertionError("expected RuntimeError")

    class Proc:
        pid = 5

        def poll(self):
            return None

        def terminate(self):
            pass

    monkeypatch.setattr(he.subprocess, "Popen", lambda cmd, **kw: Proc())
    monkeypatch.setenv("AGENT3_HINDSIGHT_START_TIMEOUT", "0.05")
    monkeypatch.setattr(he.time, "sleep", lambda s: None)
    ticks = iter([0.0, 0.0, 1.0, 1.0])
    monkeypatch.setattr(he.time, "time", lambda: next(ticks))
    try:
        he.ensure_running()
    except RuntimeError as exc:
        assert "did not become healthy" in str(exc)
    else:  # pragma: no cover
        raise AssertionError("expected RuntimeError")


def test_ensure_running_is_a_noop_when_embedded_is_disabled(monkeypatch) -> None:
    monkeypatch.setenv("AGENT3_HINDSIGHT_EMBEDDED", "0")
    monkeypatch.delenv("AGENT3_HINDSIGHT_URL", raising=False)
    assert he.ensure_running() == "http://127.0.0.1:18899"


def test_prepare_dirs_tolerates_chown_failures(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.setattr(he.os, "geteuid", lambda: 0)
    monkeypatch.setattr(
        he.pwd, "getpwnam", lambda name: type("P", (), {"pw_uid": 1, "pw_gid": 2})()
    )
    monkeypatch.setattr(he.os, "chown", lambda *a: (_ for _ in ()).throw(OSError("nope")))
    he._prepare_dirs(tmp_path)  # must not raise
    assert (tmp_path / "tmp").is_dir()
