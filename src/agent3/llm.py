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
from pathlib import Path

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
    path = Path.home() / ".hermes" / "config.yaml"
    if not path.is_file():
        return None
    try:
        import yaml

        doc = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        prov = (doc.get("providers") or {}).get("deepseek") or {}
        base = str(prov.get("base_url") or "https://api.deepseek.com/v1")
        key = str(prov.get("api_key") or "")
        return Credentials(base, key) if key else None
    except Exception:  # noqa: BLE001
        return None


def resolve_credentials() -> Credentials:
    creds = _from_env() or _from_hermes_config()
    if creds is None:
        raise RuntimeError(
            "No LLM credentials: set AGENT3_LLM_BASE_URL and AGENT3_LLM_API_KEY "
            "(or provide providers.deepseek in ~/.hermes/config.yaml)"
        )
    return creds


def default_model() -> str:
    return os.environ.get("AGENT3_MODEL") or "deepseek-flash"


def make_chat_model(model: str | None = None, *, temperature: float = 0.2, timeout: int = 180):
    """Build an OpenAI-compatible LangChain chat model (lazy imports)."""
    from langchain_openai import ChatOpenAI

    creds = resolve_credentials()
    return ChatOpenAI(
        model=model or default_model(),
        base_url=creds.base_url,
        api_key=creds.api_key,
        temperature=temperature,
        timeout=timeout,
        max_retries=2,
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
