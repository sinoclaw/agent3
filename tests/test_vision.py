"""Vision tool + inbound/outbound image plumbing tests."""

from __future__ import annotations

import base64
import io
from pathlib import Path

import pytest

from agent3.channels.gateway import Agent3Processor, split_media_mentions
from agent3.tools import vision


def _png_bytes(size=(64, 48), color=(200, 30, 30)) -> bytes:
    from PIL import Image

    buf = io.BytesIO()
    Image.new("RGB", size, color).save(buf, format="PNG")
    return buf.getvalue()


def test_prepare_image_downscales_large_image() -> None:
    from PIL import Image

    big = _png_bytes(size=(3000, 2000))
    b64, mime = vision.prepare_image(big, "image/png")
    assert mime == "image/jpeg"
    img = Image.open(io.BytesIO(base64.b64decode(b64)))
    assert max(img.size) == 1536


def test_vision_tool_reports_error_when_not_configured(monkeypatch: pytest.MonkeyPatch) -> None:
    def boom():
        raise RuntimeError("no vision config")

    monkeypatch.setattr(vision, "vision_settings", boom)
    tool = vision.make_vision_tools()[0]
    out = tool.invoke({"image": "/tmp/nope.png"})
    assert out.startswith("vision error: RuntimeError: no vision config")


def test_split_media_mentions(tmp_path: Path) -> None:
    shot = tmp_path / "shot.png"
    shot.write_bytes(_png_bytes())
    body, media = split_media_mentions(f"结果如下\nMEDIA:{shot}\n完毕")
    assert media == [shot] and "MEDIA:" not in body and "完毕" in body


def test_inbound_images_saved_to_session_dir(tmp_path: Path) -> None:
    from octop_gateway.models import ChannelSubject, ImageContent, InboundMessage, TextContent

    proc = Agent3Processor(output_dir=tmp_path)
    raw = _png_bytes()
    msg = InboundMessage(
        channel_id="qq-main",
        channel_type="qq",
        channel_subject=ChannelSubject(subject_id="img-user", chat_type="direct"),
        content=[
            TextContent(text="看看这张图"),
            ImageContent(data=base64.b64encode(raw).decode(), mime_type="image/png"),
        ],
    )
    saved = proc._inbound_images(msg, "qq-main:img-user")
    assert len(saved) == 1 and saved[0].is_file() and saved[0].read_bytes() == raw
    assert saved[0].parent.name == "images"


def test_call_yields_outbound_media_event(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import asyncio

    from octop_gateway.models import ChannelSubject, InboundMessage, TextContent

    proc = Agent3Processor(output_dir=tmp_path)
    shot = tmp_path / "shot.png"
    shot.write_bytes(_png_bytes())
    monkeypatch.setattr(proc, "_run_turn", lambda key, text: f"图在这里\nMEDIA:{shot}")
    msg = InboundMessage(
        channel_id="qq-main",
        channel_type="qq",
        channel_subject=ChannelSubject(subject_id="img-user", chat_type="direct"),
        content=[TextContent(text="发张图")],
    )

    async def collect():
        return [ev async for ev in proc(msg)]

    events = asyncio.run(collect())
    kinds = [ev.content[0].type for ev in events if ev.content]
    assert "text" in kinds and "image" in kinds
    assert all(
        "MEDIA:" not in str(getattr(ev.content[0], "text", "")) for ev in events if ev.content
    )
