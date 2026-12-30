"""Media helpers for the IM gateway: inbound image saving, MEDIA: mentions, outbound parts."""

from __future__ import annotations

import base64
import hashlib
import logging
import mimetypes
from pathlib import Path
from typing import Any

from ..infra import http

log = logging.getLogger("agent3.gateway")


def mime_ext(mime: str) -> str:
    return mimetypes.guess_extension(mime or "") or ".png"


def split_media_mentions(answer: str) -> tuple[str, list[Path]]:
    """Pull ``MEDIA:/abs/path`` lines out of an assistant answer (attachment convention)."""
    keep: list[str] = []
    media: list[Path] = []
    for line in answer.splitlines():
        stripped = line.strip()
        if stripped.startswith("MEDIA:"):
            candidate = Path(stripped[len("MEDIA:") :].strip()).expanduser()
            if candidate.is_file():
                media.append(candidate)
                continue
        keep.append(line)
    return "\n".join(keep).strip(), media


def image_bytes(part: Any) -> tuple[bytes, str] | None:
    """Decode one inbound image content part (data / local_path / url) → (raw, mime)."""
    data = getattr(part, "data", None)
    url = getattr(part, "url", "") or ""
    local_path = getattr(part, "local_path", None)
    mime = getattr(part, "mime_type", "") or "image/png"
    try:
        if data:
            return base64.b64decode(data), mime
        if local_path and Path(local_path).is_file():
            raw = Path(local_path).read_bytes()
            return raw, mimetypes.guess_type(local_path)[0] or mime
        if url:
            raw, downloaded_mime = http.fetch_bytes(url, timeout=30.0)
            return raw, downloaded_mime or mime
    except Exception:  # noqa: BLE001
        log.exception("image download failed url=%.80s", url)
        return None
    return None


def save_inbound_images(message: Any, session_dir: Path | str, key: str = "") -> list[Path]:
    """Save image parts of an inbound message under ``<session>/images/`` → paths."""
    parts = getattr(message, "content", None) or []
    img_dir = Path(session_dir) / "images"
    saved: list[Path] = []
    for part in parts:
        if getattr(part, "type", "") != "image":
            continue
        decoded = image_bytes(part)
        if not decoded:
            continue
        raw, mime = decoded
        if not raw:
            continue
        img_dir.mkdir(parents=True, exist_ok=True)
        digest = hashlib.sha1(raw).hexdigest()[:12]
        target = img_dir / f"img-{digest}{mime_ext(mime)}"
        if not target.exists():
            http.save_bytes(target, raw)
        saved.append(target.resolve())
        log.info("inbound image session=%s path=%s bytes=%d mime=%s", key, target, len(raw), mime)
    return saved


def outbound_part(path: Path, max_bytes: int = 0) -> Any:
    """Build an octop-gateway content part (ImageContent/AudioContent/FileContent) for ``path``."""
    from octop_gateway.models import AudioContent, FileContent, ImageContent

    mime = mimetypes.guess_type(str(path))[0] or "application/octet-stream"
    raw = path.read_bytes()
    payload = base64.b64encode(raw).decode()
    if mime.startswith("image/"):
        return ImageContent(data=payload, mime_type=mime)
    if mime.startswith("audio/"):
        return AudioContent(data=payload, mime_type=mime)
    return FileContent(data=payload, mime_type=mime, filename=path.name)
