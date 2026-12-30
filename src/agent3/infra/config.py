"""Central configuration helpers for agent³.

One place for every path, env var and YAML loader the rest of the runtime needs.
Modules ask this file instead of hard-coding ``/root/.hermes/...`` or reading
``os.environ`` directly, so a deployment can relocate everything with env vars:

    AGENT3_HOME            ~/.agent3          (tokens, peers, cron store)
    HERMES_HOME            ~/.hermes          (shared provider config)
    AGENT3_HERMES_CONFIG   $HERMES_HOME/config.yaml
    AGENT3_HERMES_ENV      $HERMES_HOME/.env
    AGENT3_CRON_FILE       $AGENT3_HOME/cron.json
    AGENT3_APPROVAL_TIMEOUT 300               (seconds)
    AGENT3_MODEL           deepseek-flash
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from typing import Any, Iterable

#: repository root (agent3's own source code) — src/agent3/infra/config.py → repo root
REPO_ROOT = Path(__file__).resolve().parents[3]
#: default self-harness shipped with the repo (systemprompt.md + skills/ + plugin/)
DEFAULT_SELF_DIR = REPO_ROOT / "self"
#: the python venv that runs agent3 (lets the agent run `pytest` on its own tests)
DEFAULT_VENV_BIN = Path("/data/envs/agent3/bin")

SECURITY_MODES = ("off", "standard", "strict", "system")


def env(name: str, default: str = "") -> str:
    """Stripped environment value or ``default``."""
    return (os.environ.get(name) or default).strip()


def agent3_home() -> Path:
    return Path(env("AGENT3_HOME") or (Path.home() / ".agent3")).expanduser()


def hermes_home() -> Path:
    return Path(env("HERMES_HOME") or (Path.home() / ".hermes")).expanduser()


def hermes_config_path() -> Path:
    return Path(env("AGENT3_HERMES_CONFIG") or (hermes_home() / "config.yaml")).expanduser()


def hermes_env_path() -> Path:
    return Path(env("AGENT3_HERMES_ENV") or (hermes_home() / ".env")).expanduser()


def a2a_token_file() -> Path:
    return agent3_home() / "a2a_token"


def a2a_peers_file() -> Path:
    return agent3_home() / "a2a_peers.json"


def cron_file() -> Path:
    return Path(env("AGENT3_CRON_FILE") or (agent3_home() / "cron.json")).expanduser()


def approval_timeout() -> float:
    raw = env("AGENT3_APPROVAL_TIMEOUT", "300")
    try:
        value = float(raw)
    except ValueError:
        return 300.0
    return value if value > 0 else 300.0


def default_model() -> str:
    return env("AGENT3_MODEL") or "deepseek-flash"


@lru_cache(maxsize=8)
def _read_yaml(path_str: str, mtime_ns: int) -> dict[str, Any]:
    path = Path(path_str)
    try:
        import yaml

        doc = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    except Exception:  # noqa: BLE001  (missing yaml / malformed file → empty config)
        return {}
    return doc if isinstance(doc, dict) else {}


def load_yaml(path: Path | str) -> dict[str, Any]:
    """Load a YAML mapping with mtime-keyed caching (bad/missing file → {})."""
    p = Path(path).expanduser()
    try:
        mtime = p.stat().st_mtime_ns
    except OSError:
        return {}
    return _read_yaml(str(p), mtime)


def load_hermes_config() -> dict[str, Any]:
    """The shared Hermes provider config (never raises)."""
    return load_yaml(hermes_config_path())


def hermes_dotenv(key: str) -> str:
    """``key`` from the environment, else from ``$HERMES_HOME/.env`` (read-only)."""
    val = env(key)
    if val:
        return val
    path = hermes_env_path()
    if not path.is_file():
        return ""
    try:
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return ""
    for line in lines:
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export "):
            line = line[7:]
        name, sep, value = line.partition("=")
        if sep and name.strip() == key:
            return value.strip().strip('"').strip("'")
    return ""


# -- gateway YAML schema ---------------------------------------------------------


@dataclass(frozen=True)
class ChannelSpec:
    """One ``channels:`` entry of the gateway YAML."""

    type: str
    id: str | None = None
    tenant_id: str | None = None
    config: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class GatewayConfig:
    """Validated gateway YAML: ``channels: [{type, id?, tenant_id?, config?}]``."""

    channels: tuple[ChannelSpec, ...]

    @classmethod
    def from_mapping(cls, doc: Any) -> "GatewayConfig":
        if not isinstance(doc, dict):
            raise ValueError("gateway config must be a YAML mapping")
        raw = doc.get("channels")
        if not isinstance(raw, list) or not raw:
            raise ValueError("gateway config needs a non-empty `channels:` list")
        specs: list[ChannelSpec] = []
        seen: set[str] = set()
        for i, entry in enumerate(raw):
            if not isinstance(entry, dict):
                raise ValueError(f"channels[{i}] must be a mapping")
            ctype = str(entry.get("type") or "").strip()
            if not ctype:
                raise ValueError(f"channels[{i}].type is required")
            cid = entry.get("id")
            if cid is not None:
                cid = str(cid)
                if cid in seen:
                    raise ValueError(f"duplicate channel id {cid!r}")
                seen.add(cid)
            cfg = entry.get("config") or {}
            if not isinstance(cfg, dict):
                raise ValueError(f"channels[{i}].config must be a mapping")
            tenant = entry.get("tenant_id")
            specs.append(
                ChannelSpec(type=ctype, id=cid, tenant_id=str(tenant) if tenant is not None else None, config=cfg)
            )
        return cls(channels=tuple(specs))

    @classmethod
    def load(cls, path: Path | str) -> "GatewayConfig":
        p = Path(path).expanduser()
        if not p.is_file():
            raise FileNotFoundError(f"gateway config not found: {p}")
        doc = load_yaml(p)
        if not doc:
            raise ValueError(f"gateway config is empty or not valid YAML: {p}")
        return cls.from_mapping(doc)


#: default gateway whitelist: shell tools whose ``ask`` is approved without a chat round-trip
DEFAULT_AUTO_APPROVE_TOOLS = "execute,process_start"


def parse_tool_names(raw: str | Iterable[str] | None) -> tuple[str, ...]:
    """Parse a tool whitelist (``"execute,process_start"``) into a tuple of names.

    ``off`` / ``none`` / ``-`` / empty → ``()`` (approval stays interactive).
    """
    if raw is None:
        return ()
    items = [raw] if isinstance(raw, str) else list(raw)
    names: list[str] = []
    for item in items:
        for tok in str(item).replace(";", ",").replace(" ", ",").split(","):
            tok = tok.strip()
            if tok:
                names.append(tok)
    if {n.lower() for n in names} & {"off", "none", "-", "0", "false", "no"}:
        return ()
    return tuple(dict.fromkeys(names))


def validate_security_mode(mode: str) -> str:
    if mode not in SECURITY_MODES:
        raise ValueError(f"unknown security mode {mode!r} (choose from {', '.join(SECURITY_MODES)})")
    return mode
