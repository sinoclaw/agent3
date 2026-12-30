"""Image generation for agent³ — Sensenova (OpenAI-compatible ``/images/generations``).

Settings: env ``AGENT3_IMAGE_API_KEY`` / ``AGENT3_IMAGE_BASE_URL`` / ``AGENT3_IMAGE_MODEL``
else ``/root/.hermes/config.yaml`` → ``image_gen.sensenova`` {api_key} (base URL
``https://token.sensenova.cn/v1``; the configured ``sensenova-u1-fast`` is gone
from the provider's /models list, so the default is ``sensenova-u1.6-lite``,
the only image-output model currently offered).

Returns the path of a saved PNG; put ``MEDIA:<path>`` in the reply to send it.
"""

from __future__ import annotations

import base64
import os
import time
from pathlib import Path
from typing import Any

_DEFAULT_BASE = "https://token.sensenova.cn/v1"
_DEFAULT_MODEL = "sensenova-u1.6-lite"
_HERMES_CONFIG = Path("/root/.hermes/config.yaml")


def imagegen_settings() -> dict[str, str]:
    api_key = os.environ.get("AGENT3_IMAGE_API_KEY", "").strip()
    base_url = os.environ.get("AGENT3_IMAGE_BASE_URL", "").strip()
    model = os.environ.get("AGENT3_IMAGE_MODEL", "").strip()
    if _HERMES_CONFIG.is_file():
        try:
            import yaml

            cfg = yaml.safe_load(_HERMES_CONFIG.read_text(encoding="utf-8")) or {}
            ig = cfg.get("image_gen") or {}
            sen = ig.get("sensenova") or {}
            api_key = api_key or str(sen.get("api_key") or ig.get("api_key") or "").strip()
        except Exception:  # noqa: BLE001
            pass
    if not api_key:
        raise RuntimeError("image generation not configured (set AGENT3_IMAGE_API_KEY or image_gen.sensenova.api_key)")
    return {
        "api_key": api_key,
        "base_url": (base_url or _DEFAULT_BASE).rstrip("/"),
        "model": model or _DEFAULT_MODEL,
    }


def generate_image(
    prompt: str,
    size: str = "1024x1024",
    out_dir: Path | str | None = None,
    timeout: float = 180.0,
) -> Path:
    """Generate one image from ``prompt`` and return the saved PNG path."""
    prompt = (prompt or "").strip()
    if not prompt:
        raise ValueError("generate_image: prompt is empty")
    import httpx

    st = imagegen_settings()
    resp = httpx.post(
        st["base_url"] + "/images/generations",
        headers={"Authorization": f"Bearer {st['api_key']}", "Content-Type": "application/json"},
        json={"model": st["model"], "prompt": prompt, "size": size, "n": 1},
        timeout=timeout,
    )
    if resp.status_code >= 400:
        raise RuntimeError(f"image API {resp.status_code}: {resp.text[:300]}")
    data = resp.json().get("data") or []
    if not data:
        raise RuntimeError("image API returned no data")
    item = data[0]
    directory = Path(out_dir) if out_dir else Path.cwd() / "images"
    directory.mkdir(parents=True, exist_ok=True)
    out = (directory / f"img-{int(time.time() * 1000)}.png").resolve()
    if item.get("b64_json"):
        out.write_bytes(base64.b64decode(item["b64_json"]))
    elif item.get("url"):
        img = httpx.get(item["url"], follow_redirects=True, timeout=timeout)
        img.raise_for_status()
        out.write_bytes(img.content)
    else:
        raise RuntimeError(f"image API item has neither b64_json nor url: {list(item)}")
    if out.stat().st_size < 100:
        raise RuntimeError("image file looks empty")
    return out


def make_image_tools() -> list[Any]:
    from langchain_core.tools import tool

    @tool("generate_image")
    def generate_image_tool(prompt: str, size: str = "1024x1024") -> str:
        """Generate an image from a text prompt (sensenova-u1.6-lite).

        Returns a `MEDIA:<path>` line — put it in your reply to send the picture
        to the user in chat. size: e.g. '1024x1024'.
        """
        try:
            path = generate_image(prompt, size=size)
            return f"MEDIA:{path}"
        except Exception as exc:  # noqa: BLE001
            return f"image error: {type(exc).__name__}: {exc}"

    return [generate_image_tool]
