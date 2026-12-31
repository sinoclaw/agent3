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


def _part_payload(part: Any) -> tuple[bytes, str] | None:
    """Decode any inbound media part (image/audio/file/video) → (raw, mime) or None."""
    mime = (
        getattr(part, "mime_type", None)
        or getattr(part, "mime", None)
        or getattr(part, "media_type", None)
        or ""
    )
    try:
        data = getattr(part, "data", None)
        if data:
            raw = data if isinstance(data, bytes) else base64.b64decode(data)
            return raw, mime or "application/octet-stream"
        local_path = getattr(part, "local_path", None)
        if local_path and Path(local_path).is_file():
            raw = Path(local_path).read_bytes()
            m = mime or mimetypes.guess_type(str(local_path))[0] or "application/octet-stream"
            return raw, m
        url = getattr(part, "url", "") or ""
        if url:
            raw, downloaded_mime = http.fetch_bytes(url, timeout=30.0)
            return raw, mime or downloaded_mime or "application/octet-stream"
    except Exception:  # noqa: BLE001
        log.exception("media download failed url=%.80s", getattr(part, "url", ""))
        return None
    return None


def _safe_ext(part: Any, mime: str) -> str:
    name = (
        getattr(part, "filename", None)
        or getattr(part, "file_name", None)
        or getattr(part, "name", None)
        or ""
    )
    if name:
        ext = Path(str(name)).suffix.lower()
        if ext and len(ext) <= 10 and ext[1:].isalnum():
            return ext
    guessed = mimetypes.guess_extension((mime or "").split(";")[0].strip())
    if guessed:
        return guessed
    if mime in ("audio/wav", "audio/x-wav"):
        return ".wav"
    if mime.startswith("image/"):
        return mime_ext(mime)
    if mime == "application/pdf":
        return ".pdf"
    return ".bin"


def save_inbound_attachments(
    message: Any, session_dir: Path | str, key: str = ""
) -> dict[str, list[Path]]:
    """Save inbound images / audio / files under ``<session>/<kind>/``.

    Returns ``{"images": [...], "audio": [...], "files": [...]}``; duplicate
    payloads hash to the same file. Files larger than 50 MB are skipped.
    """
    parts = getattr(message, "content", None) or []
    out: dict[str, list[Path]] = {"images": [], "audio": [], "files": []}
    prefixes = {"images": "img-", "audio": "aud-", "files": ""}
    for part in parts:
        kind_raw = str(getattr(part, "type", "") or "").lower()
        if kind_raw in ("image", "image_url"):
            kind = "images"
        elif kind_raw in ("audio", "voice", "audio_file", "voice_message"):
            kind = "audio"
        elif kind_raw in ("file", "document", "attachment", "video"):
            kind = "files"
        else:
            continue
        decoded = _part_payload(part)
        if not decoded:
            continue
        raw, mime = decoded
        if not raw or len(raw) > 50 * 1024 * 1024:
            continue
        target_dir = Path(session_dir) / kind
        target_dir.mkdir(parents=True, exist_ok=True)
        digest = hashlib.sha1(raw).hexdigest()[:12]
        target = target_dir / f"{prefixes[kind]}{digest}{_safe_ext(part, mime)}"
        if not target.exists():
            http.save_bytes(target, raw)
        out[kind].append(target.resolve())
        log.info(
            "inbound %s session=%s path=%s bytes=%d mime=%s", kind[:-1], key, target, len(raw), mime
        )
    return out


def save_inbound_images(message: Any, session_dir: Path | str, key: str = "") -> list[Path]:
    """Save image parts of an inbound message under ``<session>/images/`` → paths."""
    return save_inbound_attachments(message, session_dir, key=key)["images"]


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
