"""LLM access for agent³ (stage 1): OpenAI-compatible chat model.

Credentials come from environment variables first:

    AGENT3_LLM_BASE_URL   e.g. https://api.deepseek.com/v1
    AGENT3_LLM_API_KEY    the key
    AGENT3_MODEL          default model id (deepseek-flash)

For local development we fall back to the Hermes provider config
(``~/.hermes/config.yaml`` → ``providers.deepseek``) so no key is duplicated.
"""

from __future__ import annotations

import os
from dataclasses import dataclass

from ..infra import config

#: Approximate list prices (CNY per 1M tokens: input, output) used only for the
#: cost readout.  Sources: aimeld mdl_pricing model 3 (deepseek-v4.1-flash) note
#: "官方 1.0 / 4.0 元/M".
PRICES_CNY_PER_M: dict[str, tuple[float, float]] = {
    "deepseek-flash": (1.0, 4.0),
    "deepseek-v4.1-flash": (1.0, 4.0),
}


@dataclass(frozen=True)
class Credentials:
    base_url: str
    api_key: str


def _from_env() -> Credentials | None:
    base = (os.environ.get("AGENT3_LLM_BASE_URL") or "").strip()
    key = (os.environ.get("AGENT3_LLM_API_KEY") or "").strip()
    if base and key:
        return Credentials(base, key)
    return None


def _from_hermes_config() -> Credentials | None:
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
):
    """Build an OpenAI-compatible LangChain chat model (lazy imports).

    ``base_url`` / ``api_key`` override the resolved primary credentials (used by the
    fallback model, which may live on another provider — see ``config.fallback_model_spec``).

    ``max_retries`` (env ``AGENT3_LLM_RETRIES``, default 2) is handled inside the
    OpenAI SDK client: only the failed HTTP request is retried (429 / 5xx /
    connection errors), never a whole agent turn — so tool side effects are not
    replayed.
    """
    from langchain_openai import ChatOpenAI

    creds = resolve_credentials()
    return ChatOpenAI(
        model=model or default_model(),
        base_url=base_url or creds.base_url,
        api_key=api_key or creds.api_key,
        temperature=temperature,
        timeout=timeout,
        max_retries=llm_retries() if max_retries is None else max(0, int(max_retries)),
    )


def cost_cny(model: str, prompt_tokens: int, completion_tokens: int) -> float:
    p_in, p_out = PRICES_CNY_PER_M.get(model, (1.0, 4.0))
    return round(prompt_tokens / 1_000_000 * p_in + completion_tokens / 1_000_000 * p_out, 4)


def sum_usage(messages) -> dict[str, int]:  # noqa: ANN001
    """Sum usage_metadata across AIMessages (prompt / completion / total tokens)."""
    pt = ct = 0
    for m in messages:
        u = getattr(m, "usage_metadata", None) or {}
        pt += int(u.get("input_tokens") or 0)
        ct += int(u.get("output_tokens") or 0)
    return {"prompt_tokens": pt, "completion_tokens": ct, "total_tokens": pt + ct}
