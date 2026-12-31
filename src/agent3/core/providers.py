"""Multi-provider registry — ``provider/model`` specs → credentials + adapter.

Resolution order (per provider field): environment overrides
(``AGENT3_PROVIDER_<NAME>_BASE_URL|API_KEY|API_MODE|LITELLM_PREFIX``) > the agent3
providers file (``~/.agent3/providers.yaml`` or ``$AGENT3_PROVIDERS_FILE``) > Hermes
``providers:`` entries in ``~/.hermes/config.yaml`` > built-in defaults.

Two adapter modes:

* ``openai``  — OpenAI-compatible ``ChatOpenAI`` (the existing production path; no extra
  dependency). Used for DeepSeek and any OpenAI-compatible vendor/proxy.
* ``litellm`` — ``ChatLiteLLM`` from the optional ``providers`` extra (litellm SDK), for
  the long tail of native protocols and vendors (Anthropic, Gemini, Bedrock, Vertex,
  OpenRouter, Moonshot, ...). The model passed to litellm is
  ``<litellm_prefix>/<model_id>``.

Secrets never appear in ``list_public()`` / CLI output.  Missing keys fail loudly with
the env var to set — never fall back to a guessed identity.
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from ..infra import config

#: built-in providers: defaults for the common vendors; any other provider can be added
#: in ``~/.agent3/providers.yaml``.  ``key_env`` is the conventional env var name.
BUILTINS: dict[str, dict[str, Any]] = {
    "deepseek": {
        "api_mode": "openai",
        "base_url": "https://api.deepseek.com/v1",
        "key_env": "DEEPSEEK_API_KEY",
        "models": ("deepseek-flash", "deepseek-chat", "deepseek-v4.1-flash"),
    },
    "openai": {
        "api_mode": "openai",
        "base_url": "https://api.openai.com/v1",
        "key_env": "OPENAI_API_KEY",
    },
    "anthropic": {
        "api_mode": "litellm",
        "litellm_prefix": "anthropic",
        "key_env": "ANTHROPIC_API_KEY",
    },
    "gemini": {"api_mode": "litellm", "litellm_prefix": "gemini", "key_env": "GEMINI_API_KEY"},
    "openrouter": {
        "api_mode": "litellm",
        "litellm_prefix": "openrouter",
        "base_url": "https://openrouter.ai/api/v1",
        "key_env": "OPENROUTER_API_KEY",
    },
    "moonshot": {
        "api_mode": "litellm",
        "litellm_prefix": "moonshot",
        "key_env": "MOONSHOT_API_KEY",
        "base_url": "https://api.moonshot.cn/v1",
    },
    "zai": {"api_mode": "litellm", "litellm_prefix": "zai", "key_env": "ZAI_API_KEY"},
    "groq": {"api_mode": "litellm", "litellm_prefix": "groq", "key_env": "GROQ_API_KEY"},
    "mistral": {"api_mode": "litellm", "litellm_prefix": "mistral", "key_env": "MISTRAL_API_KEY"},
    "xai": {"api_mode": "litellm", "litellm_prefix": "xai", "key_env": "XAI_API_KEY"},
}

#: convenient aliases for a few well-known providers
ALIASES: dict[str, str] = {
    "kimi": "moonshot",
    "google": "gemini",
    "claude": "anthropic",
}

DEFAULT_PROVIDER = "deepseek"
_ENV_REF = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)\}")


def providers_file() -> Path:
    raw = config.env("AGENT3_PROVIDERS_FILE")
    if raw:
        return Path(raw).expanduser()
    return config.agent3_home() / "providers.yaml"


def agent3_config_file() -> Path:
    raw = config.env("AGENT3_CONFIG_FILE")
    if raw:
        return Path(raw).expanduser()
    return config.agent3_home() / "config.yaml"


def _expand(value: Any) -> str:
    text = str(value or "")
    if not text:
        return ""

    def repl(m: re.Match[str]) -> str:
        return os.environ.get(m.group(1), "")

    return _ENV_REF.sub(repl, text).strip()


@dataclass(frozen=True)
class ProviderSpec:
    name: str
    api_mode: str = "openai"
    base_url: str = ""
    api_key: str = field(default="", repr=False)
    key_env: str = ""
    litellm_prefix: str = ""
    models: tuple[str, ...] = ()
    # model id → (input CNY / 1M, output CNY / 1M)
    price_cny: dict[str, tuple[float, float]] = field(default_factory=dict)
    source: str = "builtin"  # builtin | hermes | agent3 | env


@dataclass(frozen=True)
class ResolvedModel:
    raw: str
    provider: str
    model_id: str
    explicit_provider: bool
    spec: ProviderSpec
    base_url: str = ""
    api_key: str = field(default="", repr=False)

    @property
    def api_mode(self) -> str:
        return self.spec.api_mode

    @property
    def litellm_model(self) -> str:
        if self.spec.api_mode != "litellm":
            return self.model_id
        prefix = self.spec.litellm_prefix or self.spec.name
        if self.model_id.startswith(prefix + "/"):
            return self.model_id
        return f"{prefix}/{self.model_id}"


def _norm_name(name: str) -> str:
    lowered = str(name or "").strip().lower()
    return ALIASES.get(lowered, lowered)


def _merge_hermes(entries: dict[str, dict[str, Any]]) -> None:
    doc = config.load_hermes_config()
    providers = doc.get("providers") if isinstance(doc, dict) else None
    if not isinstance(providers, dict):
        return
    for raw_name, raw in providers.items():
        if not isinstance(raw, dict):
            continue
        name = _norm_name(raw_name)
        base = entries.get(name, {})
        entry = dict(base)
        if "base_url" in raw:
            entry["base_url"] = _expand(raw.get("base_url"))
        # Hermes stores literal keys; keep it but let the provider file / env override
        if "api_key" in raw:
            entry["api_key"] = _expand(raw.get("api_key"))
        if "key_env" in raw:
            entry["key_env"] = str(raw.get("key_env") or "")
        if "api_mode" in raw:
            entry["api_mode"] = str(raw.get("api_mode") or "")
        if raw.get("models"):
            entry["models"] = tuple(str(x) for x in raw.get("models") or ())
        entry.setdefault("api_mode", "openai")
        entries[name] = entry
        entries[name]["_source"] = "hermes"


def _merge_agent3(entries: dict[str, dict[str, Any]]) -> None:
    path = providers_file()
    doc = config.load_yaml(path)
    providers = doc.get("providers") if isinstance(doc, dict) else None
    if not isinstance(providers, dict):
        return
    for raw_name, raw in providers.items():
        if not isinstance(raw, dict):
            continue
        name = _norm_name(raw_name)
        entry = dict(entries.get(name, {}))
        entry.setdefault("api_mode", "openai")
        for key in ("api_mode", "litellm_prefix", "key_env", "api_key", "base_url"):
            if key in raw:
                entry[key] = _expand(raw.get(key))
        if raw.get("models"):
            entry["models"] = tuple(str(x) for x in raw.get("models") or ())
        if isinstance(raw.get("price_cny"), dict):
            parsed: dict[str, tuple[float, float]] = dict(entry.get("price_cny") or {})
            for model_id, pair in raw["price_cny"].items():
                try:
                    pin, pout = float(pair[0]), float(pair[1])
                except Exception:  # noqa: S112  (malformed price entry: skip it)
                    continue
                parsed[str(model_id)] = (pin, pout)
            entry["price_cny"] = parsed
        entry["_source"] = "agent3"
        entries[name] = entry


def _build_spec(name: str, entry: dict[str, Any]) -> ProviderSpec:
    key_env = str(entry.get("key_env") or "")
    api_key = _expand(entry.get("api_key"))
    if not api_key and key_env:
        api_key = os.environ.get(key_env, "").strip()
    upper = name.upper()
    env_key = config.env(f"AGENT3_PROVIDER_{upper}_API_KEY")
    env_base = config.env(f"AGENT3_PROVIDER_{upper}_BASE_URL")
    env_mode = config.env(f"AGENT3_PROVIDER_{upper}_API_MODE")
    env_prefix = config.env(f"AGENT3_PROVIDER_{upper}_LITELLM_PREFIX")
    source = str(entry.get("_source") or "builtin")
    if env_key or env_base or env_mode or env_prefix:
        source = "env"
    api_mode = str(env_mode or entry.get("api_mode") or "openai").lower()
    if api_mode not in ("openai", "litellm"):
        api_mode = "openai"
    litellm_prefix = str(env_prefix or entry.get("litellm_prefix") or "").strip()
    if api_mode == "litellm" and not litellm_prefix:
        litellm_prefix = name
    price_raw = entry.get("price_cny") or {}
    price: dict[str, tuple[float, float]] = {}
    if isinstance(price_raw, dict):
        for model_id, pair in price_raw.items():
            try:
                price[str(model_id)] = (float(pair[0]), float(pair[1]))
            except Exception:  # noqa: S112  (malformed price entry: skip it)
                continue
    models_raw = entry.get("models") or ()
    return ProviderSpec(
        name=name,
        api_mode=api_mode,
        base_url=str(env_base or _expand(entry.get("base_url")) or "").rstrip("/"),
        api_key=(env_key or api_key).strip(),
        key_env=key_env,
        litellm_prefix=litellm_prefix,
        models=tuple(str(x) for x in models_raw),
        price_cny=price,
        source=source,
    )


def load_registry() -> dict[str, ProviderSpec]:
    """Build the current provider registry (fresh read; tiny YAML files)."""
    entries: dict[str, dict[str, Any]] = {
        name: {**spec, "models": tuple(spec.get("models") or ())} for name, spec in BUILTINS.items()
    }
    _merge_hermes(entries)
    _merge_agent3(entries)
    return {name: _build_spec(name, entry) for name, entry in entries.items()}


def get_provider(name: str) -> ProviderSpec:
    registry = load_registry()
    norm = _norm_name(name)
    if norm not in registry:
        known = ", ".join(sorted(registry))
        raise ValueError(
            f"unknown provider '{name}' (known: {known}); add it in {providers_file()}"
        )
    return registry[norm]


def default_provider_name() -> str:
    raw = config.env("AGENT3_PROVIDER")
    return _norm_name(raw) if raw else DEFAULT_PROVIDER


def parse_explicit_provider(model: str) -> tuple[str | None, str]:
    """Return ``(provider, model_id)`` when the prefix is a known provider, else ``(None, model)``."""
    raw = str(model or "").strip()
    if "/" not in raw:
        return None, raw
    head, _, rest = raw.partition("/")
    registry = load_registry()
    norm = _norm_name(head)
    if norm in registry and rest:
        return norm, rest
    return None, raw


def resolve_model_spec(
    model: str,
    *,
    base_url: str = "",
    api_key: str = "",
) -> ResolvedModel:
    """``provider/model`` (or a plain model id on the default provider) → ResolvedModel."""
    raw = str(model or "").strip()
    if not raw:
        raise ValueError("empty model name")
    provider, model_id = parse_explicit_provider(raw)
    explicit = provider is not None
    if provider is None:
        provider = default_provider_name()
        model_id = raw
    spec = get_provider(provider)
    eff_base = (base_url or spec.base_url or "").rstrip("/")
    eff_key = (api_key or spec.api_key or "").strip()
    return ResolvedModel(
        raw=raw,
        provider=spec.name,
        model_id=model_id,
        explicit_provider=explicit,
        spec=spec,
        base_url=eff_base,
        api_key=eff_key,
    )


def provider_for_model(model: str) -> str:
    try:
        return resolve_model_spec(model).provider
    except Exception:
        return ""


def list_public() -> list[dict[str, Any]]:
    """Public registry view (no secrets) for ``agent3 model list`` / doctor."""
    out: list[dict[str, Any]] = []
    for name, spec in sorted(load_registry().items()):
        out.append(
            {
                "name": name,
                "api_mode": spec.api_mode,
                "base_url": spec.base_url,
                "litellm_prefix": spec.litellm_prefix,
                "models": list(spec.models),
                "price_cny": {k: list(v) for k, v in spec.price_cny.items()},
                "has_key": bool(spec.api_key),
                "key_env": spec.key_env,
                "source": spec.source,
            }
        )
    return out


def saved_model() -> str:
    doc = config.load_yaml(agent3_config_file())
    if isinstance(doc, dict):
        return str(doc.get("model") or "").strip()
    return ""


def set_saved_model(spec: str) -> Path:
    """Persist the default model spec in ``~/.agent3/config.yaml`` (0600, atomic)."""
    from ..infra import store

    cleaned = str(spec or "").strip()
    if not cleaned:
        raise ValueError("empty model spec")
    path = agent3_config_file()
    doc = config.load_yaml(path)
    data = dict(doc) if isinstance(doc, dict) else {}
    data["model"] = cleaned
    path.parent.mkdir(parents=True, exist_ok=True)
    import yaml

    text = yaml.safe_dump(data, allow_unicode=True, sort_keys=True)
    store.atomic_write_text(path, text)
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass
    return path


def key_hint(spec: ProviderSpec) -> str:
    """Actionable hint for a provider with no credentials configured."""
    env_name = f"AGENT3_PROVIDER_{spec.name.upper()}_API_KEY"
    parts = [f"set {env_name}"]
    if spec.key_env:
        parts.append(f"(or {spec.key_env})")
    parts.append("or configure ~/.agent3/providers.yaml")
    return " ".join(parts)


__all__ = [
    "ALIASES",
    "BUILTINS",
    "DEFAULT_PROVIDER",
    "ProviderSpec",
    "ResolvedModel",
    "agent3_config_file",
    "default_provider_name",
    "get_provider",
    "key_hint",
    "list_public",
    "load_registry",
    "parse_explicit_provider",
    "provider_for_model",
    "providers_file",
    "resolve_model_spec",
    "saved_model",
    "set_saved_model",
]
