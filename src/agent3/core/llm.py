"""LLM access for agent³ (stage 1): OpenAI-compatible chat model.

Credentials come from environment variables first:

    AGENT3_LLM_BASE_URL   e.g. https://api.deepseek.com/v1
    AGENT3_LLM_API_KEY    the key
    AGENT3_MODEL          default model id (deepseek-flash)

For local development we fall back to the Hermes provider config
(``~/.hermes/config.yaml`` → ``providers.deepseek``) so no key is duplicated.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from ..infra import config
from . import secret_scope

#: Approximate list prices (CNY per 1M tokens: input, output) used only for the
#: cost readout.  Sources: aimeld mdl_pricing model 3 (deepseek-v4.1-flash) note
#: "官方 1.0 / 4.0 元/M".
PRICES_CNY_PER_M: dict[str, tuple[float, float]] = {
    "deepseek-flash": (1.0, 4.0),
    "deepseek-v4.1-flash": (1.0, 4.0),
}

#: A cache-hit input token costs 1/10 of a miss on DeepSeek (¥0.1/M vs ¥1/M), and a
#: long agent session re-sends the same prefix on every turn, so the list price is a
#: large over-estimate of the bill.  Providers that do not cache report zero cache
#: reads, which leaves the old figure untouched.
CACHE_HIT_RATIO = 0.1


@dataclass(frozen=True)
class Credentials:
    base_url: str
    api_key: str


def _from_env() -> Credentials | None:
    base = (secret_scope.get_secret("AGENT3_LLM_BASE_URL") or "").strip()
    key = (secret_scope.get_secret("AGENT3_LLM_API_KEY") or "").strip()
    if base and key:
        return Credentials(base, key)
    return None


def _from_hermes_config() -> Credentials | None:
    if secret_scope.is_multiplex_active():
        return None
    doc = config.load_hermes_config()
    prov = (doc.get("providers") or {}).get("deepseek") or {}
    base = str(prov.get("base_url") or "https://api.deepseek.com/v1")
    key = str(prov.get("api_key") or "")
    return Credentials(base, key) if key else None


def resolve_credentials() -> Credentials:
    creds = _from_env() or _from_hermes_config()
    if creds is None:
        raise RuntimeError(
            "No LLM credentials: set AGENT3_LLM_BASE_URL and AGENT3_LLM_API_KEY "
            "(or provide providers.deepseek in ~/.hermes/config.yaml)"
        )
    return creds


def default_model() -> str:
    return config.default_model()


def llm_retries() -> int:
    """HTTP-level retry budget for LLM calls (``AGENT3_LLM_RETRIES``, default 2)."""
    try:
        return max(0, int(config.env("AGENT3_LLM_RETRIES") or "2"))
    except ValueError:
        return 2


def make_chat_model(
    model: str | None = None,
    *,
    temperature: float = 0.2,
    timeout: int = 180,
    max_retries: int | None = None,
    base_url: str = "",
    api_key: str = "",
    extra_body: dict[str, Any] | None = None,
    streaming: bool = False,
):
    """Build a native LangChain chat model (lazy imports).

    ``openai`` → ``ChatOpenAI`` (OpenAI-compatible vendors/proxies), ``anthropic`` →
    ``ChatAnthropic``, ``gemini`` → ``ChatGoogleGenerativeAI``.  These are the
    LangChain integrations deepagents itself uses.

    ``base_url`` / ``api_key`` override the resolved primary credentials (used by the
    fallback model, which may live on another provider — see ``config.fallback_model_spec``).

    ``max_retries`` (env ``AGENT3_LLM_RETRIES``, default 2) is handled inside the
    provider client: only the failed HTTP request is retried (429 / 5xx /
    connection errors), never a whole agent turn — so tool side effects are not
    replayed.
    """
    from pydantic import SecretStr

    from . import providers

    resolved = providers.resolve_model_spec(
        model or default_model(), base_url=base_url, api_key=api_key
    )
    retries = llm_retries() if max_retries is None else max(0, int(max_retries))
    mode = resolved.api_mode
    if mode == "anthropic":
        try:
            from langchain_anthropic import ChatAnthropic
        except ImportError as exc:
            raise RuntimeError(
                f"provider '{resolved.provider}' uses langchain-anthropic; "
                "install it with: pip install 'agent3[providers]'"
            ) from exc
        if not resolved.api_key:
            raise RuntimeError(
                f"provider '{resolved.provider}': missing credentials — "
                f"{providers.key_hint(resolved.spec)}"
            )
        anthropic_kwargs: dict[str, Any] = {
            "model": resolved.model_id,
            "api_key": SecretStr(resolved.api_key),
            "temperature": temperature,
            "timeout": timeout,
            "max_retries": retries,
        }
        if resolved.base_url:
            anthropic_kwargs["base_url"] = resolved.base_url
        return ChatAnthropic(**anthropic_kwargs)

    if mode == "gemini":
        try:
            from langchain_google_genai import ChatGoogleGenerativeAI
        except ImportError as exc:
            raise RuntimeError(
                f"provider '{resolved.provider}' uses langchain-google-genai; "
                "install it with: pip install 'agent3[providers]'"
            ) from exc
        if not resolved.api_key:
            raise RuntimeError(
                f"provider '{resolved.provider}': missing credentials — "
                f"{providers.key_hint(resolved.spec)}"
            )
        return ChatGoogleGenerativeAI(
            model=resolved.model_id,
            api_key=SecretStr(resolved.api_key),
            temperature=temperature,
            request_timeout=timeout,
            retries=retries,
        )

    from langchain_openai import ChatOpenAI

    eff_base, eff_key = resolved.base_url, resolved.api_key
    if resolved.provider == "deepseek":
        # legacy path (env AGENT3_LLM_*, Hermes providers.deepseek) stays the source of
        # truth unless the provider was explicitly configured in ~/.agent3/providers.yaml
        legacy = resolved.spec.source in ("builtin", "hermes")
        if (not resolved.explicit_provider and legacy and not (base_url or api_key)) or (
            not eff_base or not eff_key
        ):
            creds = resolve_credentials()
            if not (base_url or api_key):
                eff_base, eff_key = creds.base_url, creds.api_key
            else:
                eff_base = eff_base or creds.base_url
                eff_key = eff_key or creds.api_key
    if not eff_base or not eff_key:
        raise RuntimeError(
            f"provider '{resolved.provider}': missing credentials — {providers.key_hint(resolved.spec)}"
        )
    extra: dict[str, Any] = {}
    if extra_body:
        extra["extra_body"] = dict(extra_body)

    return ChatOpenAI(
        model=resolved.model_id,
        base_url=eff_base,
        api_key=SecretStr(eff_key),
        temperature=temperature,
        timeout=timeout,
        max_retries=retries,
        streaming=streaming,
        **extra,
    )


def price_for_model(model: str) -> tuple[float, float] | None:
    """CNY per 1M tokens (input, output): provider table > built-in table > None."""
    from . import providers

    resolved = None
    try:
        resolved = providers.resolve_model_spec(model)
    except Exception:
        resolved = None
    if resolved is not None:
        price = resolved.spec.price_cny.get(resolved.model_id)
        if price is not None:
            return price
    if model in PRICES_CNY_PER_M:
        return PRICES_CNY_PER_M[model]
    if resolved is not None and resolved.model_id in PRICES_CNY_PER_M:
        return PRICES_CNY_PER_M[resolved.model_id]
    return None


def provider_for_model(model: str) -> str:
    from . import providers

    return providers.provider_for_model(model)


def cost_cny(
    model: str,
    prompt_tokens: int,
    completion_tokens: int,
    cache_read_tokens: int = 0,
) -> float:
    """Billed cost in CNY; ``cache_read_tokens`` is the cached part of ``prompt_tokens``."""
    p_in, p_out = price_for_model(model) or (1.0, 4.0)
    pt = int(prompt_tokens or 0)
    hit = max(0, min(int(cache_read_tokens or 0), pt))
    billed_in = (pt - hit) + hit * CACHE_HIT_RATIO
    return round(billed_in / 1_000_000 * p_in + int(completion_tokens or 0) / 1_000_000 * p_out, 4)


def cache_read_of(usage: dict[str, Any] | None) -> int:
    """Cached input tokens inside a usage_metadata-shaped dict (0 when not reported)."""
    u = usage or {}
    details = u.get("input_token_details") or {}
    try:
        return int(details.get("cache_read") or 0)
    except (TypeError, ValueError):
        return 0


def sum_usage(messages) -> dict[str, int]:
    """Sum usage_metadata across AIMessages (prompt / completion / cache-read / total)."""
    pt = ct = cr = 0
    for m in messages:
        u = getattr(m, "usage_metadata", None) or {}
        pt += int(u.get("input_tokens") or 0)
        ct += int(u.get("output_tokens") or 0)
        cr += cache_read_of(u)
    return {
        "prompt_tokens": pt,
        "completion_tokens": ct,
        "cache_read_tokens": cr,
        "total_tokens": pt + ct,
    }
