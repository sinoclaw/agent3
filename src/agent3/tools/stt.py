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
import os
import shutil
import subprocess
import threading
from pathlib import Path
from typing import Any

import httpx

from ..core import secret_scope
from ..infra import config

MAX_AUDIO_BYTES = 25 * 1024 * 1024
DEFAULT_BASE = "https://api.openai.com/v1"
DEFAULT_MODEL = "whisper-1"
DEFAULT_LOCAL_MODEL = "small"
DEFAULT_LOCAL_PROMPT = "以下是普通话语音消息，可能涉及日志、服务器、重启等技术词。"
_LOCAL_MODELS: dict[tuple[str, str], Any] = {}
_LOCAL_LOCK = threading.Lock()


def stt_settings() -> dict[str, str]:
    api_key = secret_scope.get_secret("AGENT3_STT_API_KEY")
    base_url = secret_scope.get_secret("AGENT3_STT_BASE_URL")
    model = secret_scope.get_secret("AGENT3_STT_MODEL")
    provider_name = secret_scope.get_secret("AGENT3_STT_PROVIDER") or "openai"
    if not api_key or not base_url:
        try:
            from ..core import providers

            spec = providers.get_provider(provider_name)
            api_key = api_key or spec.api_key
            base_url = base_url or spec.base_url
        except Exception:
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


def stt_backend() -> str:
    """Resolve ``AGENT3_STT_BACKEND``: auto / api / local.

    ``auto`` (the default) uses an API endpoint when configured, otherwise the
    local faster-whisper fallback (if installed).
    """
    raw = (secret_scope.get_secret("AGENT3_STT_BACKEND") or "auto").strip().lower()
    if raw not in ("auto", "api", "local"):
        raise ValueError(f"invalid AGENT3_STT_BACKEND={raw!r} (expected auto, api or local)")
    if raw == "auto":
        try:
            stt_settings()
        except RuntimeError:
            return "local"
        return "api"
    return raw


def local_stt_settings() -> dict[str, str]:
    model = (secret_scope.get_secret("AGENT3_STT_LOCAL_MODEL") or DEFAULT_LOCAL_MODEL).strip()
    model_dir = (
        secret_scope.get_secret("AGENT3_STT_LOCAL_MODEL_DIR")
        or str(config.agent3_home() / "models" / "faster-whisper")
    ).strip()
    prompt_raw = (secret_scope.get_secret("AGENT3_STT_LOCAL_PROMPT") or "").strip()
    if not prompt_raw:
        prompt = DEFAULT_LOCAL_PROMPT
    elif prompt_raw.lower() in ("off", "none", "-"):
        prompt = ""
    else:
        prompt = prompt_raw
    return {"model": model, "model_dir": model_dir, "prompt": prompt}


def _get_local_model(model: str, model_dir: str) -> Any:
    try:
        from faster_whisper import WhisperModel
    except ImportError as exc:  # pragma: no cover - exercised in production only
        raise RuntimeError(
            "local speech-to-text unavailable: install the optional extra "
            "`agent3[stt]` (faster-whisper) or configure AGENT3_STT_API_KEY"
        ) from exc
    cache_key = (str(Path(model)), str(Path(model_dir)))
    with _LOCAL_LOCK:
        hit = _LOCAL_MODELS.get(cache_key)
        if hit is not None:
            return hit
        # A direct model directory (e.g. downloaded with faster_whisper.download_model)
        # wins over a name that would otherwise trigger a Hugging Face lookup.
        model_arg = model
        download_root: str | None = model_dir
        if Path(model).is_dir():
            model_arg = model
            download_root = None
        elif (Path(model_dir) / "model.bin").is_file():
            model_arg = model_dir
            download_root = None
        elif (Path(model_dir) / model / "model.bin").is_file():
            model_arg = str(Path(model_dir) / model)
            download_root = None
        else:
            os.environ.setdefault("HF_ENDPOINT", "https://hf-mirror.com")
        loaded = WhisperModel(
            model_arg,
            device="cpu",
            compute_type="int8",
            cpu_threads=4,
            download_root=download_root,
        )
        _LOCAL_MODELS[cache_key] = loaded
        return loaded


def _decode_audio_ffmpeg(p: Path) -> Any:
    """Decode to 16 kHz mono float32 via ffmpeg (avoids PyAV API drift/bugs)."""
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        return None
    import numpy as np

    proc = subprocess.run(
        [
            ffmpeg,
            "-nostdin",
            "-v",
            "error",
            "-i",
            str(p),
            "-f",
            "f32le",
            "-ac",
            "1",
            "-ar",
            "16000",
            "-",
        ],
        capture_output=True,
        timeout=60,
        check=False,
    )
    if proc.returncode != 0 or not proc.stdout:
        raise RuntimeError(
            "local STT audio decode failed: "
            + (proc.stderr.decode("utf-8", "replace").strip()[:300] or "ffmpeg error")
        )
    return np.frombuffer(proc.stdout, dtype=np.float32)


def _transcribe_local(p: Path, language: str) -> str:
    settings = local_stt_settings()
    model = _get_local_model(settings["model"], settings["model_dir"])
    audio: Any = _decode_audio_ffmpeg(p)
    if audio is None:
        audio = str(p)
    segments, _info = model.transcribe(
        audio,
        language=str(language).strip() or None,
        beam_size=5,
        vad_filter=True,
        condition_on_previous_text=False,
        initial_prompt=settings.get("prompt") or None,
    )
    text = "".join(getattr(seg, "text", "") for seg in segments).strip()
    if not text:
        raise RuntimeError("local STT returned no text")
    return text


def _transcribe_api(p: Path, language: str, timeout: float) -> str:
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


def transcribe_audio(
    path: str | Path,
    *,
    language: str = "",
    timeout: float = 120.0,
) -> str:
    """Transcribe an audio file (API or local faster-whisper); return the text."""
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
    if stt_backend() == "local":
        return _transcribe_local(p, language)
    return _transcribe_api(p, language, timeout)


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
        except Exception as exc:
            return f"stt error: {type(exc).__name__}: {exc}"

    return [transcribe_audio_tool]
