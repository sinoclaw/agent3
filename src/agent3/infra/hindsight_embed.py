"""Embedded Hindsight deployment adapter.

Runs the official ``hindsight-api`` server locally with Hindsight's embedded
PostgreSQL (``pg0``), started on demand by agent3 instead of a separate systemd
service.  The server process runs as the unprivileged ``hindsight`` user because
PostgreSQL's ``initdb`` refuses to run as root.
"""

from __future__ import annotations

import logging
import os
import pwd
import subprocess
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

from . import config

log = logging.getLogger(__name__)

DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 18899
DEFAULT_API_BIN = "/data/envs/hindsight/bin/hindsight-api"
DEFAULT_DATA_DIR = "/data/hindsight"
HINDSIGHT_USER = "hindsight"

_LOCK = threading.Lock()


def _enabled_value() -> bool:
    return str(config.env("AGENT3_HINDSIGHT_EMBEDDED", "1")).lower() not in {
        "0",
        "false",
        "off",
        "no",
    }


def enabled() -> bool:
    """False when an explicit external URL is configured or embedded mode is disabled."""
    if config.env("AGENT3_HINDSIGHT_URL", "").strip():
        return False
    return _enabled_value()


def _port() -> int:
    try:
        return int(config.env("AGENT3_HINDSIGHT_PORT", str(DEFAULT_PORT)))
    except ValueError:
        return DEFAULT_PORT


def _host() -> str:
    return config.env("AGENT3_HINDSIGHT_HOST", DEFAULT_HOST)


def base_url() -> str:
    return f"http://{_host()}:{_port()}"


def _data_root() -> Path:
    return Path(config.env("AGENT3_HINDSIGHT_DATA_DIR", DEFAULT_DATA_DIR))


def _api_bin() -> Path:
    return Path(config.env("AGENT3_HINDSIGHT_API_BIN", DEFAULT_API_BIN))


def _env_value(key: str) -> str:
    from ..core import secret_scope as _ss

    if _ss.current_secret_scope() is not None or _ss.is_multiplex_active():
        return str(_ss.get_secret(key) or "").strip()
    value = os.environ.get(key, "").strip()
    if value:
        return value
    config_paths = [
        config.gateway_env_file(raw)
        for raw in (
            config.env("AGENT3_GATEWAY_CONFIG", ""),
            config.env("AGENT3_CONFIG_FILE", ""),
        )
        if raw
    ]
    config_paths.append(config.gateway_env_file())
    config_paths.append(Path("/data/agent3/agent3-gateway.env"))
    for path in dict.fromkeys(config_paths):
        try:
            for raw_line in path.read_text(encoding="utf-8", errors="replace").splitlines():
                stripped = raw_line.strip()
                if not stripped or stripped.startswith("#") or "=" not in stripped:
                    continue
                if stripped.startswith("export "):
                    stripped = stripped[7:]
                name, _, raw = stripped.partition("=")
                if name.strip() == key:
                    val = raw.strip()
                    if len(val) >= 2 and val[0] == val[-1] and val[0] in "'\"":
                        val = val[1:-1]
                    return val.strip()
        except OSError:
            continue
    return ""


def _llm_api_key() -> str:
    for name in (
        "HINDSIGHT_API_LLM_API_KEY",
        "AGENT3_PROVIDER_DEEPSEEK_API_KEY",
        "AGENT3_LLM_API_KEY",
    ):
        value = _env_value(name)
        if value:
            return value
    return ""


def _prepare_dirs(root: Path) -> None:
    for rel in ("tmp", "pg0", "hf-cache", ".cache", ".config", ".local/share"):
        (root / rel).mkdir(parents=True, exist_ok=True)
    if os.geteuid() == 0:
        try:
            pw = pwd.getpwnam(HINDSIGHT_USER)
        except KeyError as exc:
            raise RuntimeError(
                f"embedded Hindsight needs unprivileged user '{HINDSIGHT_USER}' "
                "(run scripts/hindsight_embed_setup.sh)"
            ) from exc
        for rel in ("", "tmp", "pg0", "hf-cache", ".cache", ".config", ".local/share"):
            target = root / rel if rel else root
            try:
                os.chown(target, pw.pw_uid, pw.pw_gid)
            except OSError:
                log.debug("chown failed for %s", target, exc_info=True)


_SECRET_ENV_HINTS = ("API_KEY", "TOKEN", "SECRET", "PASSWORD", "PASSWD", "CREDENTIAL")


def _looks_secret_env(name: str) -> bool:
    upper = name.upper()
    return any(hint in upper for hint in _SECRET_ENV_HINTS)


def _build_env(root: Path) -> dict[str, str]:
    from ..core import secret_scope as _ss

    scope = _ss.current_secret_scope()
    env = {
        k: v
        for k, v in os.environ.items()
        if k
        not in {
            "PYTHONPATH",
            "VIRTUAL_ENV",
            "CONDA_PREFIX",
            "PGPASSFILE",
            "PSQLRC",
            "HINDSIGHT_API_DATABASE_URL",
            "HINDSIGHT_API_DAEMON_LOG",
        }
        and not (scope is not None and _looks_secret_env(k))
    }
    if scope is not None:
        env.update({str(k): str(v) for k, v in scope.items() if str(v)})
    env.update(
        {
            "HOME": str(root),
            "TMPDIR": str(root / "tmp"),
            "TMP": str(root / "tmp"),
            "TEMP": str(root / "tmp"),
            "XDG_CACHE_HOME": str(root / ".cache"),
            "XDG_CONFIG_HOME": str(root / ".config"),
            "XDG_DATA_HOME": str(root / ".local/share"),
            "HF_HOME": str(root / "hf-cache"),
            "HF_HUB_OFFLINE": "1",
            "TRANSFORMERS_OFFLINE": "1",
            "HF_ENDPOINT": "https://hf-mirror.com",
            "HINDSIGHT_API_HOST": _host(),
            "HINDSIGHT_API_PORT": str(_port()),
            "HINDSIGHT_API_LLM_PROVIDER": config.env("AGENT3_HINDSIGHT_LLM_PROVIDER", "deepseek"),
            "HINDSIGHT_API_LLM_API_KEY": _llm_api_key(),
            "HINDSIGHT_API_LLM_MODEL": config.env("AGENT3_HINDSIGHT_LLM_MODEL", "deepseek-flash"),
            "HINDSIGHT_API_EMBEDDINGS_PROVIDER": "onnx",
            "HINDSIGHT_API_RERANKER_PROVIDER": config.env(
                "AGENT3_HINDSIGHT_RERANKER_PROVIDER", "local"
            ),
            "HINDSIGHT_API_RERANKER_LOCAL_MODEL": config.env(
                "AGENT3_HINDSIGHT_RERANKER_MODEL", "hindsight-ai/hs-rerank-1"
            ),
            "HINDSIGHT_API_RERANKER_LOCAL_FORCE_CPU": config.env(
                "AGENT3_HINDSIGHT_RERANKER_FORCE_CPU", "1"
            ),
            "HINDSIGHT_API_RERANKER_MAX_CANDIDATES": config.env(
                "AGENT3_HINDSIGHT_RERANKER_MAX_CANDIDATES", "80"
            ),
            "HINDSIGHT_API_RERANKER_LOCAL_BUCKET_BATCHING": config.env(
                "AGENT3_HINDSIGHT_RERANKER_BUCKET_BATCHING", "1"
            ),
            "HINDSIGHT_API_DATABASE_URL": f"pg0?data_dir={root / 'pg0'}",
            "HINDSIGHT_API_LOG_LEVEL": config.env("AGENT3_HINDSIGHT_LOG_LEVEL", "info"),
        }
    )
    llm_base = _env_value("AGENT3_HINDSIGHT_LLM_BASE_URL") or _env_value("AGENT3_LLM_BASE_URL")
    if llm_base:
        env["HINDSIGHT_API_LLM_BASE_URL"] = llm_base
    return env


def _healthy() -> bool:
    try:
        with urllib.request.urlopen(f"{base_url()}/version", timeout=3) as resp:  # noqa: S310
            return resp.status == 200
    except (urllib.error.URLError, OSError, ValueError):
        return False


def _daemon_log(root: Path) -> Path:
    return root / "hindsight-daemon.log"


def ensure_running() -> str:
    """Return the embedded Hindsight URL, starting the local daemon if needed."""
    if not enabled():
        return base_url()
    with _LOCK:
        if _healthy():
            return base_url()
        root = _data_root()
        _prepare_dirs(root)
        api_bin = _api_bin()
        if not api_bin.exists():
            raise RuntimeError(f"hindsight-api binary not found: {api_bin}")
        env = _build_env(root)
        log_path = _daemon_log(root)
        log_path.parent.mkdir(parents=True, exist_ok=True)
        cmd = [str(api_bin), "--host", _host(), "--port", str(_port())]
        kwargs: dict = {
            "stdin": subprocess.DEVNULL,
            "stdout": None,
            "stderr": subprocess.STDOUT,
            "start_new_session": True,
            "close_fds": True,
            "env": env,
        }
        if os.geteuid() == 0:
            pw = pwd.getpwnam(HINDSIGHT_USER)
            kwargs.update(user=pw.pw_uid, group=pw.pw_gid, extra_groups=[])
        with open(log_path, "ab") as log_fd:
            kwargs["stdout"] = log_fd
            try:
                proc = subprocess.Popen(cmd, **kwargs)
            except OSError as exc:
                raise RuntimeError(f"failed to start embedded hindsight-api: {exc}") from exc
        (root / "hindsight-daemon.pid").write_text(str(proc.pid), encoding="utf-8")
        timeout = float(config.env("AGENT3_HINDSIGHT_START_TIMEOUT", "150"))
        deadline = time.time() + timeout
        while time.time() < deadline:
            if _healthy():
                url = base_url()
                log.info("embedded Hindsight started pid=%s url=%s", proc.pid, url)
                return url
            if proc.poll() is not None:
                tail = ""
                try:
                    tail = log_path.read_text(errors="replace")[-1500:]
                except OSError:
                    pass
                raise RuntimeError(f"embedded hindsight-api exited rc={proc.returncode}: {tail}")
            time.sleep(0.5)
        proc.terminate()
        raise RuntimeError(f"embedded hindsight-api did not become healthy within {timeout:.0f}s")
