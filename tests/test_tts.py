"""TTS tool tests (no network: _synth is monkeypatched)."""

from __future__ import annotations

from pathlib import Path

import pytest

from agent3.tools import tts


def test_pick_voice() -> None:
    assert tts.pick_voice("你好") == tts.DEFAULT_VOICE_ZH
    assert tts.pick_voice("hello") == tts.DEFAULT_VOICE_EN
    assert tts.pick_voice("hello", "x-voice") == "x-voice"


def test_synthesize_and_tool(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    async def fake_synth(text, voice, out_path, rate, volume):
        out_path.write_bytes(b"ID3" + b"0" * 200)

    monkeypatch.setattr(tts, "_synth", fake_synth)
    monkeypatch.chdir(tmp_path)
    out = tts.synthesize("你好世界")
    assert out.is_file() and out.suffix == ".mp3"

    tool = tts.make_tts_tools()[0]
    res = tool.invoke({"text": "你好世界"})
    assert res.startswith("MEDIA:") and Path(res[6:]).is_file()
    assert "tts error" in tool.invoke({"text": "   "})
