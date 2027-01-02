"""Builtin plugin: fetch YouTube transcripts as plain text.

Single-point capability plugin; ``youtube-transcript-api`` is imported lazily so
the plugin loads even when the optional ``agent3[youtube]`` extra is absent.
"""

from __future__ import annotations

import re
from typing import Any

from langchain_core.tools import tool

_VIDEO_ID_RE = re.compile(r"^[A-Za-z0-9_-]{11}$")
_URL_ID_PATTERNS = (
    re.compile(r"(?:youtube\.com/watch\?.*?[?&]?v=)([A-Za-z0-9_-]{11})"),
    re.compile(r"youtu\.be/([A-Za-z0-9_-]{11})"),
    re.compile(r"youtube\.com/(?:shorts|embed|live)/([A-Za-z0-9_-]{11})"),
)


def _video_id(value: str) -> str:
    raw = (value or "").strip()
    if _VIDEO_ID_RE.fullmatch(raw):
        return raw
    for pattern in _URL_ID_PATTERNS:
        match = pattern.search(raw)
        if match:
            return match.group(1)
    raise ValueError("not a YouTube URL or 11-character video id")


def _clamp(value: int, low: int, high: int) -> int:
    try:
        n = int(value)
    except (TypeError, ValueError):
        n = low
    return max(low, min(high, n))


def _format_ts(seconds: float) -> str:
    total = max(0, int(seconds))
    h, rem = divmod(total, 3600)
    m, s = divmod(rem, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m:02d}:{s:02d}"


@tool
def youtube_transcript(
    url_or_id: str,
    languages: str = "zh-Hans,zh-CN,zh,en",
    max_chars: int = 20000,
    timestamps: bool = False,
) -> str:
    """Fetch a YouTube video transcript as text (URL or 11-char video id).

    `languages` is a comma-separated preference list, e.g. "zh-Hans,zh,en".
    Set `timestamps=True` to prefix each caption snippet with mm:ss / h:mm:ss.
    `max_chars` caps returned text (500..200000, default 20000).
    """
    try:
        vid = _video_id(url_or_id)
    except ValueError as exc:
        return f"error: {exc}"
    langs = tuple(part.strip() for part in str(languages).split(",") if part.strip()) or ("en",)
    limit = _clamp(max_chars, 500, 200_000)
    try:
        from youtube_transcript_api import YouTubeTranscriptApi

        fetched = YouTubeTranscriptApi().fetch(vid, languages=langs)
        snippets = list(getattr(fetched, "snippets", fetched))
    except ImportError as exc:
        return f"error: youtube-transcript-api is not installed ({exc}); install agent3[youtube]"
    except Exception as exc:
        return f"error: could not fetch transcript for {vid}: {exc}"
    lines: list[str] = []
    for item in snippets:
        text = " ".join(str(getattr(item, "text", "")).split())
        if not text:
            continue
        if timestamps:
            start = float(getattr(item, "start", 0) or 0)
            lines.append(f"[{_format_ts(start)}] {text}")
        else:
            lines.append(text)
    out = "\n".join(lines).strip()
    if not out:
        return f"error: transcript for {vid} is empty"
    total = len(out)
    if total > limit:
        out = out[:limit] + f"\n\n[truncated at {limit} chars; total {total}]"
    return f"video_id: {vid}\n\n{out}"


def register(api: Any) -> None:
    api.register_tool(youtube_transcript, default_on=True)
    api.register_prompt(
        "youtube_transcript(url_or_id, languages='zh-Hans,zh,en', timestamps=False) "
        "fetches YouTube captions; use it instead of scraping video pages."
    )


__all__ = ["register", "youtube_transcript"]
