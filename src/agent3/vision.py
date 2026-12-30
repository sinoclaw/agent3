"""Vision tool for agent³ — image understanding through an OpenAI-compatible VLM.

Settings resolution (first hit wins):
  1. env: ``AGENT3_VISION_API_KEY`` / ``AGENT3_VISION_BASE_URL`` / ``AGENT3_VISION_MODEL``
  2. ``/root/.hermes/config.yaml`` → ``auxiliary.vision`` {api_key, base_url, model}

Images may be a local path, an ``http(s)://`` URL or a ``data:`` URI.  Large
images are downscaled with Pillow (max edge 1536) before base64 encoding so a
phone photo doesn't blow the request size.
"""

from __future__ import annotations

import base64
import io
import mimetypes
import os
from pathlib import Path
from typing import Any

_HERMES_CONFIG = Path("/root/.hermes/config.yaml")
_MAX_EDGE = 1536


def vision_settings() -> dict[str, str]:
    """Return {base_url, model, api_key} for the vision model."""
    base_url = os.environ.get("AGENT3_VISION_BASE_URL", "").strip()
    model = os.environ.get("AGENT3_VISION_MODEL", "").strip()
    api_key = os.environ.get("AGENT3_VISION_API_KEY", "").strip()
    if api_key and base_url and model:
        return {"base_url": base_url, "model": model, "api_key": api_key}
    if _HERMES_CONFIG.is_file():
        try:
            import yaml

            cfg = yaml.safe_load(_HERMES_CONFIG.read_text(encoding="utf-8")) or {}
            aux = ((cfg.get("auxiliary") or {}).get("vision")) or {}
            base_url = base_url or str(aux.get("base_url") or "").strip()
            model = model or str(aux.get("model") or "").strip()
            api_key = api_key or str(aux.get("api_key") or "").strip()
        except Exception:  # noqa: BLE001
            pass
    if not (api_key and base_url and model):
        raise RuntimeError(
            "vision settings missing: set AGENT3_VISION_* or auxiliary.vision in /root/.hermes/config.yaml"
        )
    return {"base_url": base_url.rstrip("/"), "model": model, "api_key": api_key}


def _load_bytes(image: str, timeout: float = 30.0) -> tuple[bytes, str]:
    """Load raw bytes + mime type from a path / URL / data URI."""
    image = str(image).strip()
    if image.startswith("data:"):
        header, _, b64 = image.partition(",")
        mime = header[5:].split(";")[0] or "image/png"
        return base64.b64decode(b64), mime
    if image.startswith(("http://", "https://")):
        import httpx

        resp = httpx.get(image, follow_redirects=True, timeout=timeout)
        resp.raise_for_status()
        return resp.content, resp.headers.get("content-type", "image/png").split(";")[0]
    path = Path(image).expanduser()
    if not path.is_file():
        raise FileNotFoundError(f"image not found: {image}")
    mime = mimetypes.guess_type(str(path))[0] or "image/png"
    return path.read_bytes(), mime


def prepare_image(raw: bytes, mime: str, max_edge: int = _MAX_EDGE, region: list[int] | None = None) -> tuple[str, str]:
    """Downscale (and optionally crop) to a JPEG/PNG base64 data URL + mime."""
    try:
        from PIL import Image

        img = Image.open(io.BytesIO(raw))
        if region and len(region) == 4:
            img = img.crop(tuple(int(v) for v in region))  # type: ignore[arg-type]
        if img.mode not in ("RGB", "L"):
            img = img.convert("RGB")
        w, h = img.size
        if max(w, h) > max_edge:
            scale = max_edge / float(max(w, h))
            img = img.resize((max(1, int(w * scale)), max(1, int(h * scale))), Image.LANCZOS)
        buf = io.BytesIO()
        img.save(buf, format="JPEG", quality=85)
        return base64.b64encode(buf.getvalue()).decode(), "image/jpeg"
    except Exception:  # noqa: BLE001
        return base64.b64encode(raw).decode(), mime or "image/png"


def analyze_image(
    image: str,
    question: str = "请详细描述这张图片的内容",
    region: list[int] | None = None,
    timeout: float = 120.0,
) -> str:
    """Ask the vision model about an image (path / URL / data URI). Returns the answer text."""
    import httpx

    st = vision_settings()
    raw, mime = _load_bytes(image)
    b64, mime = prepare_image(raw, mime, region=region)
    payload: dict[str, Any] = {
        "model": st["model"],
        "messages": [
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": question},
                    {"type": "image_url", "image_url": {"url": f"data:{mime};base64,{b64}"}},
                ],
            }
        ],
        "max_tokens": 1024,
    }
    resp = httpx.post(
        st["base_url"] + "/chat/completions",
        headers={"Authorization": f"Bearer {st['api_key']}", "Content-Type": "application/json"},
        json=payload,
        timeout=timeout,
    )
    resp.raise_for_status()
    data = resp.json()
    msg = ((data.get("choices") or [{}])[0].get("message") or {})
    return str(msg.get("content") or msg.get("reasoning") or "").strip() or "(vision model returned no text)"


def make_vision_tools() -> list[Any]:
    from langchain_core.tools import tool

    @tool
    def vision_analyze(image: str, question: str = "请详细描述这张图片的内容", region: list[int] | None = None) -> str:
        """Look at an image with a vision model.

        image: local file path, http(s) URL, or data: URI.
        region: optional [x1, y1, x2, y2] crop in the original image's pixels (zoom into small text).
        """
        try:
            return analyze_image(image, question=question, region=region)
        except Exception as exc:  # noqa: BLE001
            return f"vision error: {type(exc).__name__}: {exc}"

    return [vision_analyze]
