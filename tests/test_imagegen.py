"""Image generation tool tests (httpx.post monkeypatched)."""

from __future__ import annotations

import base64
import io
from pathlib import Path

import pytest

from agent3.tools import imagegen


def _png_b64() -> str:
    import os

    from PIL import Image

    buf = io.BytesIO()
    Image.frombytes("RGB", (64, 64), os.urandom(64 * 64 * 3)).save(buf, format="PNG")
    return base64.b64encode(buf.getvalue()).decode()


def test_generate_image_parses_b64(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    class Resp:
        status_code = 200
        text = ""

        def json(self):
            return {"data": [{"b64_json": _png_b64()}]}

    calls = {}

    def fake_post(url, headers=None, json=None, timeout=None, **kwargs):
        calls["url"] = url
        calls["json"] = json
        return Resp()

    monkeypatch.setattr(imagegen.http, "post", fake_post)
    monkeypatch.setattr(
        imagegen,
        "imagegen_settings",
        lambda: {"api_key": "k", "base_url": "https://x/v1", "model": "m"},
    )
    out = imagegen.generate_image("a cat", out_dir=tmp_path)
    assert out.is_file() and out.suffix == ".png"
    assert calls["url"] == "https://x/v1/images/generations"
    assert calls["json"] == {"model": "m", "prompt": "a cat", "size": "1024x1024", "n": 1}

    tool = imagegen.make_image_tools()[0]
    assert tool.name == "generate_image"
    res = tool.invoke({"prompt": "a cat"})
    assert "MEDIA:" in res or res.startswith("image error")
