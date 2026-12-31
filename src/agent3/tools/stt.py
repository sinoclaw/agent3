"""Speech-to-text for agent³ — OpenAI-compatible ``/audio/transcriptions``.

Settings (first hit wins per field):

* ``AGENT3_STT_API_KEY`` / ``AGENT3_STT_BASE_URL`` / ``AGENT3_STT_MODEL``
* provider ``$AGENT3_STT_PROVIDER`` (default ``openai``) from the provider registry
  (``~/.agent3/providers.yaml`` / Hermes providers / ``AGENT3_PROVIDER_<NAME>_*``)

Sends only the audio file + model name; never logs the API key; refuses files over
25 MB (OpenAI Whisper limit) with an actionable error.
"""

from __future__ import annotations

import mimetypes
from pathlib import Path
from typing import Any

import httpx

from ..infra import config

MAX_AUDIO_BYTES = 25 * 1024 * 1024
DEFAULT_BASE = "https://api.openai.com/v1"
DEFAULT_MODEL = "whisper-1"


def stt_settings() -> dict[str, str]:
    api_key = config.env("AGENT3_STT_API_KEY")
    base_url = config.env("AGENT3_STT_BASE_URL")
    model = config.env("AGENT3_STT_MODEL")
    provider_name = config.env("AGENT3_STT_PROVIDER") or "openai"
    if not api_key or not base_url:
        try:
            from ..core import providers

            spec = providers.get_provider(provider_name)
            api_key = api_key or spec.api_key
            base_url = base_url or spec.base_url
        except Exception:  # noqa: BLE001
            pass
    if not api_key:
        raise RuntimeError(
            "speech-to-text not configured (set AGENT3_STT_API_KEY or configure "
            f"provider '{provider_name}' in ~/.agent3/providers.yaml)"
        )
    return {
        "api_key": api_key,
        "base_url": (base_url or DEFAULT_BASE).rstrip("/"),
        "model": model or DEFAULT_MODEL,
    }


def transcribe_audio(
    path: str | Path,
    *,
    language: str = "",
    timeout: float = 120.0,
) -> str:
    """Transcribe an audio file via an OpenAI-compatible endpoint; return the text."""
    p = Path(str(path)).expanduser()
    if not p.is_file():
        raise FileNotFoundError(f"audio file not found: {p}")
    size = p.stat().st_size
    if size == 0:
        raise ValueError(f"audio file is empty: {p}")
    if size > MAX_AUDIO_BYTES:
        raise ValueError(
            f"audio file too large ({size} bytes; max {MAX_AUDIO_BYTES} bytes / 25 MB)"
        )
    st = stt_settings()
    mime = mimetypes.guess_type(p.name)[0] or "application/octet-stream"
    data: dict[str, str] = {"model": st["model"], "response_format": "json"}
    if language:
        data["language"] = str(language).strip()
    with httpx.Client(timeout=timeout) as client:
        resp = client.post(
            st["base_url"] + "/audio/transcriptions",
            headers={"Authorization": f"Bearer {st['api_key']}"},
            data=data,
            files={"file": (p.name, p.read_bytes(), mime)},
        )
    if resp.status_code >= 400:
        raise RuntimeError(f"stt API error {resp.status_code}: {resp.text[:300]}")
    body = resp.json()
    text = str(body.get("text") or "").strip() if isinstance(body, dict) else ""
    if not text:
        raise RuntimeError("stt API returned no text")
    return text


def make_stt_tools() -> list[Any]:
    from langchain_core.tools import tool

    @tool("transcribe_audio")
    def transcribe_audio_tool(path: str, language: str = "") -> str:
        """Transcribe an audio file (voice note / recording) to text.

        path: local path to the audio file (mp3/wav/m4a/ogg, max 25 MB).
        language: optional ISO code hint (e.g. 'zh', 'en').
        """
        try:
            return transcribe_audio(path, language=language)
        except Exception as exc:  # noqa: BLE001
            return f"stt error: {type(exc).__name__}: {exc}"

    return [transcribe_audio_tool]
