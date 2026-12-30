"""Text-to-speech for agent³ — edge-tts (free, no API key, needs network).

Voice pick: explicit arg → ``$AGENT3_TTS_VOICE`` → language auto-pick
(Chinese if the text has CJK, else English).  Output is an MP3 file; include a
``MEDIA:<path>`` line in the reply to send it through the IM gateway.
"""

from __future__ import annotations

import asyncio
import os
import re
import time
from pathlib import Path
from typing import Any

DEFAULT_VOICE_ZH = "zh-CN-XiaoxiaoNeural"
DEFAULT_VOICE_EN = "en-US-AriaNeural"
_CJK = re.compile(r"[\u4e00-\u9fff]")


def pick_voice(text: str, voice: str | None = None) -> str:
    if voice:
        return voice
    env = os.environ.get("AGENT3_TTS_VOICE", "").strip()
    if env:
        return env
    return DEFAULT_VOICE_ZH if _CJK.search(text) else DEFAULT_VOICE_EN


async def _synth(text: str, voice: str, out_path: Path, rate: str, volume: str) -> None:
    import edge_tts

    comm = edge_tts.Communicate(text, voice, rate=rate, volume=volume)
    await comm.save(str(out_path))


def synthesize(
    text: str,
    voice: str | None = None,
    rate: str = "+0%",
    volume: str = "+0%",
    out_dir: Path | str | None = None,
) -> Path:
    """Synthesise ``text`` into an mp3 file and return its absolute path."""
    text = (text or "").strip()
    if not text:
        raise ValueError("text_to_speech: text is empty")
    if len(text) > 5000:
        text = text[:5000]
    v = pick_voice(text, voice)
    directory = Path(out_dir) if out_dir else Path.cwd() / "tts"
    directory.mkdir(parents=True, exist_ok=True)
    out = (directory / f"tts-{int(time.time() * 1000)}.mp3").resolve()
    asyncio.run(_synth(text, v, out, rate, volume))
    if not out.is_file() or out.stat().st_size < 100:
        raise RuntimeError("tts produced no audio")
    return out


def make_tts_tools() -> list[Any]:
    from langchain_core.tools import tool

    @tool
    def text_to_speech(text: str, voice: str = "", rate: str = "+0%") -> str:
        """Convert text to speech (MP3, Chinese/English auto voice).

        Returns the absolute file path. To send it to the user in chat, put a line
        `MEDIA:<path>` in your reply. rate: e.g. '+10%' faster, '-10%' slower.
        """
        try:
            path = synthesize(text, voice=voice or None, rate=rate or "+0%")
            return f"MEDIA:{path}"
        except Exception as exc:  # noqa: BLE001
            return f"tts error: {type(exc).__name__}: {exc}"

    return [text_to_speech]
