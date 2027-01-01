"""Video generation for agent³ — OpenAI-compatible ``/videos`` async jobs.

Provider shape: ``POST {base}/videos`` → poll ``GET {base}/videos/{id}`` until
``completed``/``succeeded`` → download ``/videos/{id}/content`` (or a URL in ``data``).
Works with any OpenAI-compatible video endpoint (DeepInfra / OpenRouter / Sora-style).

Settings: ``AGENT3_VIDEO_API_KEY`` / ``AGENT3_VIDEO_BASE_URL`` / ``AGENT3_VIDEO_MODEL``
else provider ``$AGENT3_VIDEO_PROVIDER`` (default ``openai``) from the provider registry.
Model must be configured (``AGENT3_VIDEO_MODEL``) unless the provider spec lists models.
"""

from __future__ import annotations

import time
from pathlib import Path
from typing import Any

import httpx

from ..core import secret_scope

DEFAULT_BASE = "https://api.openai.com/v1"
TERMINAL = {"completed", "succeeded", "failed", "error", "cancelled", "canceled"}


def video_settings() -> dict[str, str]:
    api_key = secret_scope.get_secret("AGENT3_VIDEO_API_KEY")
    base_url = secret_scope.get_secret("AGENT3_VIDEO_BASE_URL")
    model = secret_scope.get_secret("AGENT3_VIDEO_MODEL")
    provider_name = secret_scope.get_secret("AGENT3_VIDEO_PROVIDER") or "openai"
    if not api_key or not base_url or not model:
        try:
            from ..core import providers

            spec = providers.get_provider(provider_name)
            api_key = api_key or spec.api_key
            base_url = base_url or spec.base_url
            if not model and spec.models:
                model = spec.models[0]
        except Exception:
            pass
    if not api_key:
        raise RuntimeError(
            "video generation not configured (set AGENT3_VIDEO_API_KEY or configure "
            f"provider '{provider_name}' in ~/.agent3/providers.yaml)"
        )
    if not model:
        raise RuntimeError(
            "video model not configured (set AGENT3_VIDEO_MODEL or list models for "
            f"provider '{provider_name}')"
        )
    return {
        "api_key": api_key,
        "base_url": (base_url or DEFAULT_BASE).rstrip("/"),
        "model": model,
    }


def _download_url(url: str, timeout: float) -> bytes:
    with httpx.Client(timeout=timeout, follow_redirects=True) as client:
        r = client.get(url)
    if r.status_code >= 400:
        raise RuntimeError(f"video download error {r.status_code}")
    return r.content


def generate_video(
    prompt: str,
    *,
    image_url: str = "",
    duration: int | None = 5,
    aspect_ratio: str = "16:9",
    resolution: str = "720p",
    model: str = "",
    out_dir: Path | str | None = None,
    timeout: float | None = None,
    poll_interval: float | None = None,
) -> Path:
    """Create a video job, poll to completion and save the MP4; returns the path."""
    prompt = str(prompt or "").strip()
    if not prompt:
        raise ValueError("generate_video: prompt is empty")
    st = video_settings()
    model_id = str(model or st["model"]).strip() or st["model"]
    poll = (
        float(secret_scope.get_secret("AGENT3_VIDEO_POLL_INTERVAL") or 5.0)
        if poll_interval is None
        else poll_interval
    )
    deadline_s = (
        float(secret_scope.get_secret("AGENT3_VIDEO_TIMEOUT") or 600.0)
        if timeout is None
        else timeout
    )
    headers = {"Authorization": f"Bearer {st['api_key']}", "Content-Type": "application/json"}
    payload: dict[str, Any] = {"model": model_id, "prompt": prompt}
    if duration:
        payload["seconds"] = str(int(duration))
    if resolution:
        payload["size"] = resolution
    if aspect_ratio:
        payload["aspect_ratio"] = aspect_ratio
    if image_url:
        payload["image_url"] = image_url
    timeout_http = min(max(deadline_s, 30.0), 180.0)
    with httpx.Client(timeout=timeout_http) as client:
        resp = client.post(st["base_url"] + "/videos", headers=headers, json=payload)
        if resp.status_code >= 400:
            raise RuntimeError(f"video API error {resp.status_code}: {resp.text[:300]}")
        body = resp.json() if isinstance(resp.json(), dict) else {}
        job_id = str(body.get("id") or "")
        status = str(body.get("status") or "")
        deadline = time.monotonic() + deadline_s
        while status not in TERMINAL:
            if not job_id:
                raise RuntimeError("video API response has no job id")
            if time.monotonic() >= deadline:
                raise TimeoutError(
                    f"video job {job_id} did not finish within {deadline_s:g}s (status={status!r})"
                )
            time.sleep(max(0.0, poll))
            body = client.get(st["base_url"] + f"/videos/{job_id}", headers=headers).json()
            if not isinstance(body, dict):
                raise RuntimeError("video API returned a non-object poll response")
            status = str(body.get("status") or "")
        if status not in ("completed", "succeeded"):
            err = body.get("error")
            raise RuntimeError(f"video job {job_id or '?'} ended with status={status!r}: {err}")
        url = ""
        data = body.get("data")
        if isinstance(data, list):
            for item in data:
                if isinstance(item, dict) and item.get("url"):
                    url = str(item["url"])
                    break
        if not url:
            url = str(body.get("url") or body.get("video_url") or "")
        if url:
            raw = _download_url(url, timeout_http)
        else:
            if not job_id:
                raise RuntimeError("video job succeeded without id or url")
            content = client.get(st["base_url"] + f"/videos/{job_id}/content", headers=headers)
            if content.status_code >= 400:
                raise RuntimeError(f"video content download error {content.status_code}")
            raw = content.content
    if not raw:
        raise RuntimeError("video API returned empty content")
    directory = Path(out_dir) if out_dir else Path.cwd() / "videos"
    directory.mkdir(parents=True, exist_ok=True)
    out = (directory / f"video-{int(time.time() * 1000)}.mp4").resolve()
    out.write_bytes(raw)
    return out


def make_video_tools() -> list[Any]:
    from langchain_core.tools import tool

    @tool("generate_video")
    def generate_video_tool(
        prompt: str,
        image_url: str = "",
        duration: int = 5,
        aspect_ratio: str = "16:9",
        resolution: str = "720p",
        model: str = "",
    ) -> str:
        """Generate a video from a text prompt (or animate image_url) via the configured endpoint.

        Returns a `MEDIA:<path>` line — put it in your reply to send the video in chat.
        duration: seconds; aspect_ratio: e.g. '16:9' or '9:16'; resolution: e.g. '720p'.
        """
        try:
            path = generate_video(
                prompt,
                image_url=image_url,
                duration=duration or None,
                aspect_ratio=aspect_ratio,
                resolution=resolution,
                model=model,
            )
            return f"MEDIA:{path}"
        except Exception as exc:
            return f"video error: {type(exc).__name__}: {exc}"

    return [generate_video_tool]
