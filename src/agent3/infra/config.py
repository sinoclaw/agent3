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
import re
import sys
from collections.abc import Iterable
from contextvars import ContextVar, Token
from dataclasses import dataclass, field, fields, replace
from functools import lru_cache
from pathlib import Path
from typing import Any, cast

#: repository root (agent3's own source code) — src/agent3/infra/config.py → repo root
REPO_ROOT = Path(__file__).resolve().parents[3]


def coerce_config[TConfig](
    cls: type[TConfig], config: TConfig | None, overrides: dict[str, Any], owner: str
) -> TConfig:
    """Merge a dataclass config with ``**overrides`` keyword arguments.

    The big runtime objects accept ``(config=<dataclass>, **overrides)`` instead of a
    fifteen-parameter signature: every option is documented and typed once, in the
    dataclass, and callers may still pass individual keywords.  An unknown keyword
    raises ``TypeError`` so a typo never silently disappears.
    """
    cfg = cls() if config is None else config
    if not isinstance(cfg, cls):
        raise TypeError(f"{owner}: config must be {cls.__name__}, got {type(cfg).__name__}")
    if not overrides:
        return cfg
    known = {f.name for f in fields(cfg)}  # type: ignore[arg-type]
    unknown = sorted(set(overrides) - known)
    if unknown:
        raise TypeError(f"{owner}: unknown keyword argument(s): {', '.join(unknown)}")
    return replace(cast(Any, cfg), **overrides)


def _default_self_dir() -> Path:
    """Default harness (systemprompt.md + skills/ + plugin/).

    $AGENT3_SELF_DIR wins; then the repo checkout's ``self/``; then the copy the
    wheel installs under ``<prefix>/share/agent3/self`` (data-files in pyproject).
    """
    override = (os.environ.get("AGENT3_SELF_DIR") or "").strip()
    if override:
        return Path(override).expanduser()
    repo = REPO_ROOT / "self"
    if repo.is_dir():
        return repo
    return Path(sys.prefix) / "share" / "agent3" / "self"


#: default self-harness shipped with the repo (or installed by the wheel)
DEFAULT_SELF_DIR = _default_self_dir()


def _default_bundled_skills_dir() -> Path:
    """Hermes-style bundled skills root (repo ``skills/`` or ``share/agent3/skills``).

    $AGENT3_BUNDLED_SKILLS_DIR wins; then the repo checkout's ``skills/``; then the
    copy the wheel installs under ``<prefix>/share/agent3/skills``.
    """
    override = (os.environ.get("AGENT3_BUNDLED_SKILLS_DIR") or "").strip()
    if override:
        return Path(override).expanduser()
    repo = REPO_ROOT / "skills"
    if repo.is_dir():
        return repo
    return Path(sys.prefix) / "share" / "agent3" / "skills"


#: bundled skills source (analogous to Hermes' repo-level ``skills/``)
DEFAULT_BUNDLED_SKILLS_DIR = _default_bundled_skills_dir()


def bundled_skills_dir(self_dir: Path | None = None) -> Path:
    """Return the bundled-skills root, keeping custom self harnesses compatible.

    A custom ``AGENT3_SELF_DIR`` (or a test harness) may still carry its own
    ``skills/`` subdirectory; otherwise the repo/wheel-level ``skills/`` root is
    used.
    """
    base = Path(self_dir) if self_dir is not None else Path(DEFAULT_SELF_DIR)
    legacy = base / "skills"
    if legacy.is_dir():
        return legacy
    return DEFAULT_BUNDLED_SKILLS_DIR


#: the python venv that runs agent3 (lets the agent run `pytest` on its own tests)
DEFAULT_VENV_BIN = Path(sys.prefix) / "bin"


def venv_bin() -> Path:
    """Resolve the agent3 venv's ``bin`` directory from config/env, no fixed path.

    Order: ``AGENT3_VENV`` (venv root, e.g. ``/data/envs/agent3``) -> ``AGENT3_PYTHON``
    (interpreter path) -> the current interpreter's prefix (``sys.prefix``).  A value
    that already ends in ``/bin`` is accepted as-is for convenience.
    """
    root = env("AGENT3_VENV")
    if root:
        path = Path(root).expanduser()
        return path if path.name == "bin" else path / "bin"
    py = env("AGENT3_PYTHON")
    if py:
        return Path(py).expanduser().parent
    return Path(sys.prefix) / "bin"


SECURITY_MODES = ("off", "standard", "strict", "system")


_ENV_OVERRIDES: ContextVar[dict[str, str] | None] = ContextVar("agent3_env_overrides", default=None)


def set_context_env(overrides: dict[str, str] | None) -> Token[dict[str, str] | None]:
    """Bind context-local env overrides (profile sandbox/terminal policy)."""
    return _ENV_OVERRIDES.set(dict(overrides) if overrides is not None else None)


def reset_context_env(token: Token[dict[str, str] | None]) -> None:
    _ENV_OVERRIDES.reset(token)


def context_env_overrides() -> dict[str, str] | None:
    value = _ENV_OVERRIDES.get()
    return dict(value) if value is not None else None


def restore_context_env(value: dict[str, str] | None) -> None:
    _ENV_OVERRIDES.set(dict(value) if value is not None else None)


def env(name: str, default: str = "") -> str:
    """Stripped environment value or ``default`` (context override wins)."""
    overrides = _ENV_OVERRIDES.get()
    if overrides is not None and name in overrides:
        return (str(overrides[name]) or default).strip()
    return (os.environ.get(name) or default).strip()


_PROFILE_HOME_OVERRIDE: ContextVar[Path | None] = ContextVar(
    "agent3_profile_home_override", default=None
)
_PROFILE_NAME_OVERRIDE: ContextVar[str | None] = ContextVar(
    "agent3_profile_name_override", default=None
)


def set_context_profile(
    name: str, home: Path | None
) -> tuple[Token[Path | None], Token[str | None]]:
    """Bind a context-local profile (used by multiplexed routed turns)."""
    return _PROFILE_HOME_OVERRIDE.set(home), _PROFILE_NAME_OVERRIDE.set(name)


def reset_context_profile(home_token: Token[Path | None], name_token: Token[str | None]) -> None:
    _PROFILE_HOME_OVERRIDE.reset(home_token)
    _PROFILE_NAME_OVERRIDE.reset(name_token)


def context_profile() -> tuple[str | None, Path | None]:
    return _PROFILE_NAME_OVERRIDE.get(), _PROFILE_HOME_OVERRIDE.get()


def restore_context_profile(name: str | None, home: Path | None) -> None:
    _PROFILE_NAME_OVERRIDE.set(name)
    _PROFILE_HOME_OVERRIDE.set(home)


def base_agent3_home() -> Path:
    """Root agent3 home (before profile indirection) — ``$AGENT3_HOME`` or ~/.agent3."""
    return Path(env("AGENT3_HOME") or (Path.home() / ".agent3")).expanduser()


def profiles_root() -> Path:
    return base_agent3_home() / "profiles"


_PROFILE_NAME_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,31}$")


def validate_profile_name(name: str) -> str:
    """Validate a profile name (lowercase letters, digits, ``_``, ``-``; max 32)."""
    value = str(name or "").strip()
    if not _PROFILE_NAME_RE.match(value):
        raise ValueError("profile name must match [a-z0-9][a-z0-9_-]{0,31}")
    return value


def profile_home(name: str | None = None) -> Path:
    """Home directory for ``name`` (empty/default = the built-in default home)."""
    raw = str(name or "").strip()
    if not raw or raw == "default":
        return base_agent3_home()
    return profiles_root() / validate_profile_name(raw)


def current_profile() -> str:
    """Active profile name: ``$AGENT3_PROFILE`` > ``<base>/active_profile`` > ''.

    ``default`` is an alias for the built-in default home (empty string).
    """
    override = _PROFILE_NAME_OVERRIDE.get()
    if override is not None:
        return override
    profile = env("AGENT3_PROFILE")
    if profile:
        return "" if profile == "default" else validate_profile_name(profile)
    active = base_agent3_home() / "active_profile"
    try:
        if active.is_file():
            value = active.read_text(encoding="utf-8").strip()
            if value:
                return "" if value == "default" else validate_profile_name(value)
    except OSError:
        pass
    return ""


def agent3_home() -> Path:
    """agent³ home; context override → ``profiles/<name>`` → base."""
    override = _PROFILE_HOME_OVERRIDE.get()
    if override is not None:
        return override
    base = base_agent3_home()
    profile = current_profile()
    if profile:
        return base / "profiles" / profile
    return base


def profile_metadata(profile: str | None = None) -> dict[str, Any]:
    """Read ``profile.yaml`` for a profile (empty dict when missing/invalid)."""
    name = current_profile() if profile is None else str(profile).strip()
    home = profile_home(name) if name else base_agent3_home()
    doc = load_yaml(home / "profile.yaml")
    return doc if isinstance(doc, dict) else {}


def default_output_dir(kind: str) -> Path:
    """Default runs directory; a named profile keeps its runs inside its own home.

    The default profile (no active profile) keeps the legacy cwd-relative
    ``runs/<kind>`` path.  A named profile resolves to
    ``~/.agent3/profiles/<name>/runs/<kind>`` so separate gateways do not share
    sessions/ledgers unless they explicitly pass the same ``--output``.
    """
    rel = Path("runs") / str(kind or "").strip().strip("/\\")
    if current_profile():
        return agent3_home() / rel
    return rel


def default_gateway_config() -> Path:
    """Default gateway YAML in the current home (``<profile>/gateway.yaml``)."""
    return agent3_home() / "gateway.yaml"


def resolve_memory_bank(raw: str | None = None) -> str | None:
    """Effective Hindsight bank: explicit flag > AGENT3_MEMORY_BANK > profile default.

    Named profiles default to ``profile.yaml``'s ``memory_bank`` (normally
    ``agent3-<name>``) so two profiles do not share long-term memory unless the
    caller passes the same explicit bank.  The default profile keeps the legacy
    behaviour (no bank unless explicitly configured).
    """
    if raw is not None and str(raw).strip():
        return str(raw).strip()
    env_bank = env("AGENT3_MEMORY_BANK")
    if env_bank:
        return env_bank
    profile = current_profile()
    if not profile:
        return None
    return memory_bank_for_profile(profile)


def memory_bank_for_profile(profile: str) -> str:
    """Default Hindsight bank for a named profile (``profile.yaml`` may override)."""
    name = validate_profile_name(profile)
    meta = profile_metadata(name)
    bank = str(meta.get("memory_bank") or "").strip()
    return bank or f"agent3-{name}"


def default_model_for_home(home: Path) -> str:
    """Model from a specific home's ``config.yaml`` (empty when not configured)."""
    doc = load_yaml(Path(home) / "config.yaml")
    if isinstance(doc, dict):
        return str(doc.get("model") or "").strip()
    return ""


def hermes_home() -> Path:
    return Path(env("HERMES_HOME") or (Path.home() / ".hermes")).expanduser()


def user_skills_dir() -> Path:
    """User-installed skill library seeded over each session workspace (``$AGENT3_SKILLS_DIR``)."""
    raw = env("AGENT3_SKILLS_DIR")
    return Path(raw).expanduser() if raw else agent3_home() / "skills"


def agent3_config_path() -> Path:
    """Main per-home config (``$AGENT3_CONFIG_FILE`` > ``<home>/config.yaml``)."""
    raw = env("AGENT3_CONFIG_FILE")
    return Path(raw).expanduser() if raw else agent3_home() / "config.yaml"


def skills_config() -> dict[str, Any]:
    """``skills:`` mapping from the active home's config.yaml (empty when absent)."""
    doc = load_yaml(agent3_config_path())
    block = doc.get("skills") if isinstance(doc, dict) else None
    return dict(block) if isinstance(block, dict) else {}


def _expand_skill_dir(raw: Any) -> Path:
    text = os.path.expandvars(str(raw).strip())
    p = Path(text).expanduser()
    if not p.is_absolute():
        p = agent3_home() / p
    return p


def _split_path_list(raw: str) -> list[str]:
    return [part.strip() for part in re.split(rf"[,{re.escape(os.pathsep)}]", raw) if part.strip()]


def external_skills_dirs() -> list[Path]:
    """Configured read-only shared skill roots (``skills.external_dirs`` / env)."""
    raw_env = env("AGENT3_SKILLS_EXTERNAL_DIRS")
    entries: list[str] = _split_path_list(raw_env)
    if not entries:
        raw_cfg = skills_config().get("external_dirs")
        if isinstance(raw_cfg, str):
            entries = _split_path_list(raw_cfg)
        elif isinstance(raw_cfg, list):
            entries = [str(x).strip() for x in raw_cfg if str(x).strip()]
    try:
        local = user_skills_dir().resolve()
    except OSError:
        local = user_skills_dir()
    out: list[Path] = []
    seen: set[Path] = set()
    for entry in entries:
        p = _expand_skill_dir(entry)
        try:
            resolved = p.resolve()
        except OSError:
            continue
        if resolved == local or resolved in seen or not resolved.is_dir():
            continue
        seen.add(resolved)
        out.append(resolved)
    return out


def skill_create_dir() -> Path | None:
    """Optional directory where new/agent-created skills land (``skills.create_dir``)."""
    raw_env = env("AGENT3_SKILLS_CREATE_DIR")
    raw: Any = raw_env if raw_env else skills_config().get("create_dir", "")
    entry = str(raw).strip() if raw is not None else ""
    if not entry:
        return None
    try:
        resolved = _expand_skill_dir(entry).resolve()
    except OSError:
        resolved = _expand_skill_dir(entry)
    try:
        if resolved == user_skills_dir().resolve():
            return None
    except OSError:
        pass
    return resolved


def configured_auto_load_skills() -> list[str]:
    """Skills whose full text is injected into every new session prompt (``skills.auto_load``)."""
    if env("AGENT3_IGNORE_RULES").lower() in {"1", "true", "yes", "on"}:
        return []
    raw_env = env("AGENT3_SKILLS_AUTO_LOAD")
    entries: list[str] = _split_path_list(raw_env) if raw_env else []
    if not entries:
        raw_cfg = skills_config().get("auto_load")
        if isinstance(raw_cfg, str):
            entries = _split_path_list(raw_cfg)
        elif isinstance(raw_cfg, list):
            entries = [str(x).strip() for x in raw_cfg if str(x).strip()]
    out: list[str] = []
    for name in entries:
        if name and name not in out:
            out.append(name)
    return out


def configured_disabled_skills() -> set[str]:
    """Profile-wide disabled skill names (``skills.disabled`` / env), across read-only tiers."""
    raw_env = env("AGENT3_SKILLS_DISABLED")
    entries: list[str] = _split_path_list(raw_env)
    if not entries:
        raw_cfg = skills_config().get("disabled")
        if isinstance(raw_cfg, str):
            entries = _split_path_list(raw_cfg)
        elif isinstance(raw_cfg, list):
            entries = [str(x).strip() for x in raw_cfg if str(x).strip()]
    return {entry for entry in entries if entry}


def curator_config() -> dict[str, Any]:
    """``curator:`` mapping from the active home's config.yaml (empty when absent)."""
    doc = load_yaml(agent3_config_path())
    block = doc.get("curator") if isinstance(doc, dict) else None
    return dict(block) if isinstance(block, dict) else {}


def _curator_days(env_key: str, config_key: str, default: float) -> float:
    raw_env = env(env_key)
    raw: Any = raw_env if raw_env else curator_config().get(config_key, default)
    try:
        value = float(str(raw).strip())
    except (TypeError, ValueError):
        value = float(default)
    return max(0.0, value)


def curator_enabled() -> bool:
    """Whether the background skill curator loop is enabled (default false)."""
    raw_env = env("AGENT3_SKILL_CURATOR")
    raw_cfg = curator_config().get("enabled", False)
    raw: Any = raw_env if str(raw_env or "").strip() else raw_cfg
    if isinstance(raw, bool):
        return raw
    return str(raw).strip().lower() in {"1", "true", "yes", "on"}


def curator_interval_hours() -> float:
    """Hours between automatic curator runs (default 168, clamped 1..8760)."""
    raw = env("AGENT3_SKILL_CURATOR_INTERVAL_HOURS")
    if not str(raw or "").strip():
        raw = curator_config().get("interval_hours", 168)
    try:
        return max(1.0, min(float(str(raw).strip()), 24.0 * 365))
    except (TypeError, ValueError):
        return 168.0


def curator_consolidate() -> bool:
    """Whether the background curator runs the LLM duplicate-review pass (default false)."""
    raw_env = env("AGENT3_SKILL_CURATOR_CONSOLIDATE")
    raw_cfg = curator_config().get("consolidate", False)
    raw: Any = raw_env if str(raw_env or "").strip() else raw_cfg
    if isinstance(raw, bool):
        return raw
    return str(raw).strip().lower() in {"1", "true", "yes", "on"}


def curator_prune_builtins() -> bool:
    """Whether pruning bundled built-ins is allowed (default false, gates --apply)."""
    raw_env = env("AGENT3_CURATOR_PRUNE_BUILTINS")
    raw_cfg = curator_config().get("prune_builtins", False)
    raw: Any = raw_env if str(raw_env or "").strip() else raw_cfg
    if isinstance(raw, bool):
        return raw
    return str(raw).strip().lower() in {"1", "true", "yes", "on"}


def curator_backup_enabled() -> bool:
    """Whether curate --apply automatically creates a pre-backup (default true)."""
    raw_env = env("AGENT3_CURATOR_BACKUP_ENABLED")
    raw_cfg = (curator_config().get("backup") or {}).get("enabled", True)
    raw: Any = raw_env if str(raw_env or "").strip() else raw_cfg
    if isinstance(raw, bool):
        return raw
    return str(raw).strip().lower() in {"1", "true", "yes", "on"}


def curator_backup_keep() -> int:
    """How many skill backups to retain after creating one (0 = keep all)."""
    raw = env("AGENT3_CURATOR_BACKUP_KEEP")
    if not str(raw or "").strip():
        raw = (curator_config().get("backup") or {}).get("keep", 0)
    try:
        return max(0, int(float(str(raw).strip())))
    except (TypeError, ValueError):
        return 0


def curator_min_idle_hours() -> float:
    """Hours of user inactivity required before auto-curation runs (default 2, clamped 0..8760)."""
    raw = env("AGENT3_CURATOR_MIN_IDLE_HOURS")
    if not str(raw or "").strip():
        raw = curator_config().get("min_idle_hours", 2)
    try:
        return max(0.0, min(float(str(raw).strip()), 24.0 * 365))
    except (TypeError, ValueError):
        return 2.0


def curator_stale_after_days() -> float:
    return _curator_days("AGENT3_CURATOR_STALE_DAYS", "stale_after_days", 14.0)


def curator_archive_after_days() -> float:
    return _curator_days("AGENT3_CURATOR_ARCHIVE_DAYS", "archive_after_days", 30.0)


def curator_archive_ttl_days() -> float:
    return _curator_days("AGENT3_CURATOR_ARCHIVE_TTL_DAYS", "archive_ttl_days", 0.0)


def skill_index_desc_limit() -> int:
    """Skill-index description width, clamped 60..1024 (Hermes skills.index_desc_limit)."""
    raw_env = env("AGENT3_SKILLS_INDEX_DESC_LIMIT")
    raw: Any = raw_env if raw_env else skills_config().get("index_desc_limit", 60)
    try:
        value = int(str(raw).strip())
    except (TypeError, ValueError):
        value = 60
    return max(60, min(1024, value))


def skill_template_vars() -> bool:
    """Whether auto-loaded skill text expands ${AGENT3_SKILL_DIR} style variables (default true)."""
    raw_env = env("AGENT3_SKILLS_TEMPLATE_VARS")
    raw: Any = raw_env if str(raw_env or "").strip() else skills_config().get("template_vars", True)
    if isinstance(raw, bool):
        return raw
    return str(raw).strip().lower() in {"1", "true", "yes", "on"}


def write_approval_skills() -> bool:
    """Whether self-review / learn skill mutations are staged for approval (default false)."""
    raw_env = env("AGENT3_SKILLS_WRITE_APPROVAL")
    raw: Any = raw_env if raw_env else skills_config().get("write_approval", False)
    if isinstance(raw, bool):
        return raw
    return str(raw).strip().lower() in {"1", "true", "yes", "on"}


def guard_agent_created_skills() -> bool:
    """Whether self-review-created/patched skills must pass skills_guard (default false)."""
    raw_env = env("AGENT3_SKILLS_GUARD_AGENT_CREATED")
    raw: Any = raw_env if raw_env else skills_config().get("guard_agent_created", False)
    if isinstance(raw, bool):
        return raw
    return str(raw).strip().lower() in {"1", "true", "yes", "on"}


def trusted_project_dirs() -> list[Path]:
    """Trusted repo roots whose project-local skills may load."""
    raw_env = env("AGENT3_TRUSTED_PROJECT_DIRS")
    entries: list[str] = _split_path_list(raw_env)
    if not entries:
        raw_cfg = skills_config().get("trusted_project_dirs")
        if isinstance(raw_cfg, str):
            entries = _split_path_list(raw_cfg)
        elif isinstance(raw_cfg, list):
            entries = [str(x).strip() for x in raw_cfg if str(x).strip()]
    out: list[Path] = []
    seen: set[Path] = set()
    for entry in entries:
        try:
            p = _expand_skill_dir(entry).resolve()
        except OSError:
            continue
        if p in seen:
            continue
        seen.add(p)
        out.append(p)
    return out


def is_project_root_trusted(root: Path | str) -> bool:
    try:
        target = Path(root).expanduser().resolve()
    except OSError:
        return False
    return target in trusted_project_dirs()


def project_skills_discovery() -> bool:
    """Whether repo-local project skills may load (default true; trust still required)."""
    raw_env = env("AGENT3_SKILLS_PROJECT_DISCOVERY")
    raw: Any = raw_env if raw_env else skills_config().get("project_discovery", True)
    if isinstance(raw, bool):
        return raw
    text = str(raw).strip().lower()
    return text not in {"0", "false", "no", "off"}


def update_skills_config(updates: dict[str, Any]) -> Path:
    """Atomically update keys under ``skills:`` in the active home's config.yaml (0600)."""
    path = agent3_config_path()
    doc = load_yaml(path) if path.exists() else {}
    if not isinstance(doc, dict):
        doc = {}
    skills = doc.get("skills")
    if not isinstance(skills, dict):
        skills = {}
    skills.update(updates)
    doc["skills"] = skills
    path.parent.mkdir(parents=True, exist_ok=True)
    import yaml

    tmp = path.with_suffix(path.suffix + ".skills-tmp")
    tmp.write_text(yaml.safe_dump(doc, sort_keys=False, allow_unicode=True), encoding="utf-8")
    try:
        tmp.chmod(0o600)
    except OSError:
        pass
    tmp.replace(path)
    return path


def no_bundled_skills_marker() -> Path:
    return agent3_home() / ".no-bundled-skills"


def bundled_opt_out() -> bool:
    return no_bundled_skills_marker().is_file()


def known_session_workspaces() -> list[Path]:
    """Existing session workspaces under the conventional run output roots."""
    raw_env = env("AGENT3_SESSIONS_ROOT")
    cwd = Path.cwd()
    home = agent3_home()
    roots: list[Path] = ([Path(raw_env).expanduser()] if raw_env else []) + [
        cwd / "gateway_runs",
        cwd / "a2a_runs",
        home / "gateway_runs",
        home / "a2a_runs",
        home / "runs" / "gateway_runs",
        home / "runs" / "a2a_runs",
    ]
    out: list[Path] = []
    seen: set[Path] = set()
    for base in roots:
        sessions = base / "sessions"
        if not sessions.is_dir():
            continue
        try:
            children = sorted(sessions.iterdir())
        except OSError:
            continue
        for child in children:
            ws = child / "workspace"
            try:
                resolved = ws.resolve()
            except OSError:
                continue
            if ws.is_dir() and resolved not in seen:
                seen.add(resolved)
                out.append(resolved)
    return out


def hermes_config_path() -> Path:
    return Path(env("AGENT3_HERMES_CONFIG") or (hermes_home() / "config.yaml")).expanduser()


def hermes_env_path() -> Path:
    return Path(env("AGENT3_HERMES_ENV") or (hermes_home() / ".env")).expanduser()


def a2a_token_file() -> Path:
    return agent3_home() / "a2a_token"


def a2a_peers_file() -> Path:
    return agent3_home() / "a2a_peers.json"


def a2a_peer_tokens_file() -> Path:
    return agent3_home() / "a2a_peer_tokens.json"


def cron_file() -> Path:
    return Path(env("AGENT3_CRON_FILE") or (agent3_home() / "cron.json")).expanduser()


def approval_timeout() -> float:
    raw = env("AGENT3_APPROVAL_TIMEOUT", "300")
    try:
        value = float(raw)
    except ValueError:
        return 300.0
    return value if value > 0 else 300.0


def clarify_timeout() -> float:
    """How long the ``clarify`` tool waits for the user's chat answer (default 300s)."""
    raw = env("AGENT3_CLARIFY_TIMEOUT", "300")
    try:
        value = float(raw)
    except ValueError:
        return 300.0
    return value if value > 0 else 300.0


def default_model() -> str:
    """``AGENT3_MODEL`` env > ``~/.agent3/config.yaml`` ``model:`` > deepseek-flash."""
    raw = env("AGENT3_MODEL")
    if raw:
        return raw
    cfg_path = (
        Path(env("AGENT3_CONFIG_FILE")).expanduser()
        if env("AGENT3_CONFIG_FILE")
        else agent3_home() / "config.yaml"
    )
    doc = load_yaml(cfg_path)
    if isinstance(doc, dict):
        saved = str(doc.get("model") or "").strip()
        if saved:
            return saved
    return "deepseek-flash"


def fallback_model_spec() -> dict[str, str] | None:
    """The model to retry on once the primary invoke failed outright.

    Resolution order (each field independently):
    1. env ``AGENT3_FALLBACK_MODEL`` / ``AGENT3_FALLBACK_BASE_URL`` / ``AGENT3_FALLBACK_API_KEY``
    2. ``~/.hermes/config.yaml`` → ``fallback_model`` block (``model``/``provider``/``base_url``/
       ``api_key``), with the provider's ``base_url``/``api_key`` from ``providers.<provider>``
       when the block does not carry its own — the same shared-config pattern as the primary
       credentials in :mod:`agent3.core.llm`.

    Returns ``{"model", "base_url", "api_key"}`` (empty strings allowed) or ``None`` when no
    fallback model is configured.
    """
    doc = load_hermes_config()
    block = doc.get("fallback_model") if isinstance(doc, dict) else None
    block = block if isinstance(block, dict) else {}
    providers = doc.get("providers") if isinstance(doc, dict) else None
    providers = providers if isinstance(providers, dict) else {}
    provider = str(block.get("provider") or "")
    prov = providers.get(provider) if provider else None
    prov = prov if isinstance(prov, dict) else {}
    env_model = env("AGENT3_FALLBACK_MODEL")
    block_model = str(block.get("model") or "").strip()
    model = env_model or block_model
    if not model:
        return None
    # an env model that is NOT the configured block model is a deliberate override: the
    # block's endpoint/credentials belong to the block's model, so do not inherit them
    # (empty base_url/api_key ⇒ the primary credentials are used instead)
    inherit = bool(block_model) and (not env_model or env_model == block_model)
    base_url = env("AGENT3_FALLBACK_BASE_URL") or (
        (str(block.get("base_url") or "").strip() or str(prov.get("base_url") or "").strip())
        if inherit
        else ""
    )
    api_key = env("AGENT3_FALLBACK_API_KEY") or (
        (str(block.get("api_key") or "").strip() or str(prov.get("api_key") or "").strip())
        if inherit
        else ""
    )
    return {"model": model, "base_url": base_url, "api_key": api_key}


@lru_cache(maxsize=16)
def _read_yaml(path_str: str, mtime_ns: int, size: int) -> dict[str, Any]:
    path = Path(path_str)
    try:
        import yaml

        doc = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    except Exception:
        return {}
    return doc if isinstance(doc, dict) else {}


def load_yaml(path: Path | str) -> dict[str, Any]:
    """Load a YAML mapping with mtime-keyed caching (bad/missing file → {})."""
    p = Path(path).expanduser()
    try:
        st = p.stat()
    except OSError:
        return {}
    return _read_yaml(str(p), st.st_mtime_ns, st.st_size)


def read_env_file(path: Path | str) -> dict[str, str]:
    """Parse ``KEY=VALUE`` lines from an env file without touching ``os.environ``."""
    p = Path(path).expanduser()
    try:
        lines = p.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return {}
    parsed: dict[str, str] = {}
    for raw_line in lines:
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        if line.startswith("export "):
            line = line[len("export ") :].strip()
        key, _, value = line.partition("=")
        key, value = key.strip(), value.strip()
        if not key or not key.replace("_", "").isalnum():
            continue
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "'\"":
            value = value[1:-1]
        parsed[key] = value
    return parsed


def load_env_file(path: Path | str) -> int:
    """Load ``KEY=VALUE`` lines from an env file into ``os.environ``.

    Existing environment variables win (a systemd unit or the shell always beats the
    file).  Blank lines, ``#`` comments and a leading ``export `` are ignored; a value
    may be wrapped in matching quotes.  Returns the number of variables set.
    """
    loaded = 0
    for key, value in read_env_file(path).items():
        if key not in os.environ:
            os.environ[key] = value
            loaded += 1
    return loaded


def profile_secret_map(profile: str) -> dict[str, str]:
    """Credential mapping for a named profile (its ``.env`` + ``gateway.env``)."""
    name = validate_profile_name(profile)
    home = profiles_root() / name
    mapping = read_env_file(home / ".env")
    mapping.update(read_env_file(home / "gateway.env"))
    return mapping


def gateway_env_file(config_path: Path | str | None = None) -> Path:
    """Where the gateway reads extra env vars from (``KEY=VALUE``).

    ``<config>.env`` when a ``--config`` yaml is given (``/data/agent3/agent3-gateway.yaml``
    → ``/data/agent3/agent3-gateway.env``), else ``$AGENT3_HOME/gateway.env``.  This is how
    deployment knobs (fallback model, heartbeat, turn watchdog) are set without editing the
    systemd unit.
    """
    if config_path:
        p = Path(config_path).expanduser()
        return p.with_suffix(".env")
    return agent3_home() / "gateway.env"


def load_hermes_config() -> dict[str, Any]:
    """The shared Hermes provider config (never raises)."""
    return load_yaml(hermes_config_path())


def hermes_dotenv(key: str) -> str:
    """``key`` from the active secret scope, environment, else Hermes .env (read-only)."""
    from ..core import secret_scope as _ss

    if _ss.current_secret_scope() is not None or _ss.is_multiplex_active():
        return _ss.get_secret(key)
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
    for raw_line in lines:
        line = raw_line.strip()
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


def _coerce_route_id(value: Any, index: int, key: str) -> str:
    if value is None:
        return ""
    if isinstance(value, (bool, float)):
        raise ValueError(
            f"profile_routes[{index}].{key} must be a string or integer id "
            "(quote numeric ids in YAML; bool/float can never match)"
        )
    return str(value).strip()


@dataclass(frozen=True)
class ProfileRouteSpec:
    """One ``profile_routes:`` entry: route matching IM identities to a profile."""

    profile: str
    name: str = ""
    channel_id: str = ""
    channel_type: str = ""
    subject_id: str = ""
    chat_type: str = ""
    # Hermes-compatible route discriminators (mapped onto octop-gateway identities)
    platform: str = ""
    user_id: str = ""
    chat_id: str = ""
    thread_id: str = ""
    guild_id: str = ""
    enabled: bool = True
    bot_profile: str = ""

    @property
    def specificity(self) -> int:
        return (
            (16 if self.subject_id else 0)
            + (16 if self.user_id else 0)
            + (8 if self.chat_type else 0)
            + (8 if self.thread_id else 0)
            + (4 if self.channel_id else 0)
            + (4 if self.chat_id else 0)
            + (2 if self.channel_type else 0)
            + (2 if self.platform else 0)
            + (2 if self.guild_id else 0)
        )


@dataclass(frozen=True)
class GatewayConfig:
    """Validated gateway YAML: ``channels`` plus optional ``profile_routes``."""

    channels: tuple[ChannelSpec, ...]
    profile_routes: tuple[ProfileRouteSpec, ...] = ()

    @classmethod
    def from_mapping(cls, doc: Any) -> GatewayConfig:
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
                ChannelSpec(
                    type=ctype,
                    id=cid,
                    tenant_id=str(tenant) if tenant is not None else None,
                    config=cfg,
                )
            )
        routes: list[ProfileRouteSpec] = []
        raw_routes = doc.get("profile_routes") or []
        if not isinstance(raw_routes, list):
            raise ValueError("profile_routes must be a list")
        for i, entry in enumerate(raw_routes):
            if not isinstance(entry, dict):
                raise ValueError(f"profile_routes[{i}] must be a mapping")
            profile = str(entry.get("profile") or "").strip()
            if not profile:
                raise ValueError(f"profile_routes[{i}].profile is required")
            try:
                profile = validate_profile_name(profile)
            except ValueError as exc:
                raise ValueError(f"profile_routes[{i}]: {exc}") from exc

            enabled_raw = entry.get("enabled", True)
            if isinstance(enabled_raw, str):
                enabled = enabled_raw.strip().lower() not in {"0", "false", "no", "off"}
            else:
                enabled = bool(enabled_raw)
            route = ProfileRouteSpec(
                profile=profile,
                name=str(entry.get("name") or "").strip(),
                channel_id=_coerce_route_id(entry.get("channel_id"), i, "channel_id"),
                channel_type=_coerce_route_id(entry.get("channel_type"), i, "channel_type"),
                subject_id=_coerce_route_id(entry.get("subject_id"), i, "subject_id"),
                chat_type=_coerce_route_id(entry.get("chat_type"), i, "chat_type"),
                platform=_coerce_route_id(entry.get("platform"), i, "platform"),
                user_id=_coerce_route_id(entry.get("user_id"), i, "user_id"),
                chat_id=_coerce_route_id(entry.get("chat_id"), i, "chat_id"),
                thread_id=_coerce_route_id(entry.get("thread_id"), i, "thread_id"),
                guild_id=_coerce_route_id(entry.get("guild_id"), i, "guild_id"),
                enabled=enabled,
                bot_profile=_coerce_route_id(entry.get("bot_profile"), i, "bot_profile"),
            )
            if not any(
                (
                    route.channel_id,
                    route.channel_type,
                    route.subject_id,
                    route.chat_type,
                    route.platform,
                    route.user_id,
                    route.chat_id,
                    route.thread_id,
                    route.guild_id,
                )
            ):
                raise ValueError(
                    f"profile_routes[{i}] needs at least one route discriminator "
                    "(channel_id/channel_type/subject_id/chat_type/platform/user_id/"
                    "chat_id/thread_id/guild_id)"
                )
            routes.append(route)
        routes.sort(key=lambda r: r.specificity, reverse=True)
        return cls(channels=tuple(specs), profile_routes=tuple(routes))

    @classmethod
    def load(cls, path: Path | str) -> GatewayConfig:
        p = Path(path).expanduser()
        if not p.is_file():
            raise FileNotFoundError(f"gateway config not found: {p}")
        doc = load_yaml(p)
        if not doc:
            raise ValueError(f"gateway config is empty or not valid YAML: {p}")
        return cls.from_mapping(doc)


#: default gateway whitelist: shell tools whose ``ask`` is approved without a chat round-trip
DEFAULT_AUTO_APPROVE_TOOLS = "execute,execute_code,process_start"


def parse_tool_names(raw: str | Iterable[str] | None) -> tuple[str, ...]:
    """Parse a tool whitelist (``"execute,process_start"``) into a tuple of names.

    ``off`` / ``none`` / ``-`` / empty → ``()`` (approval stays interactive).
    """
    if raw is None:
        return ()
    items = [raw] if isinstance(raw, str) else list(raw)
    names: list[str] = []
    for item in items:
        for raw_tok in str(item).replace(";", ",").replace(" ", ",").split(","):
            tok = raw_tok.strip()
            if tok:
                names.append(tok)
    if {n.lower() for n in names} & {"off", "none", "-", "0", "false", "no"}:
        return ()
    return tuple(dict.fromkeys(names))


def validate_security_mode(mode: str) -> str:
    if mode not in SECURITY_MODES:
        raise ValueError(
            f"unknown security mode {mode!r} (choose from {', '.join(SECURITY_MODES)})"
        )
    return mode
