"""Inbound QQ media: audio / file / video saving + gateway prompt notes."""

from __future__ import annotations

import asyncio
import base64
from pathlib import Path

from agent3.channels import media
from agent3.channels.gateway import Agent3Processor


def test_save_inbound_attachments_audio_file(tmp_path: Path) -> None:
    from octop_gateway.models import AudioContent, FileContent, TextContent

    wav = b"RIFF" + b"\x00" * 40
    pdf = b"%PDF-1.4 fake"
    msg = type(
        "M",
        (),
        {
            "content": [
                TextContent(text="hi"),
                AudioContent(data=base64.b64encode(wav).decode(), mime_type="audio/wav"),
                FileContent(
                    data=base64.b64encode(pdf).decode(),
                    filename="report.pdf",
                    mime_type="application/pdf",
                ),
                FileContent(
                    data=base64.b64encode(pdf).decode(),
                    filename="report.pdf",
                    mime_type="application/pdf",
                ),
            ]
        },
    )()
    saved = media.save_inbound_attachments(msg, tmp_path / "sess", key="k")
    assert len(saved["audio"]) == 1 and saved["audio"][0].parent.name == "audio"
    assert saved["audio"][0].suffix == ".wav" and saved["audio"][0].read_bytes() == wav
    assert len(saved["files"]) == 2 and saved["files"][0] == saved["files"][1]
    assert saved["files"][0].parent.name == "files"
    assert saved["files"][0].suffix == ".pdf" and saved["files"][0].read_bytes() == pdf
    assert saved["images"] == []
    # empty payload is ignored
    empty = type("M", (), {"content": [AudioContent(data="")]})()
    assert media.save_inbound_attachments(empty, tmp_path / "s2")["audio"] == []


def test_gateway_prompt_has_audio_and_file_notes(tmp_path: Path, monkeypatch) -> None:
    from octop_gateway.models import (
        AudioContent,
        ChannelSubject,
        FileContent,
        InboundMessage,
        TextContent,
    )

    proc = Agent3Processor(output_dir=tmp_path)
    seen: dict = {}

    def fake_turn(key: str, text: str) -> str:
        seen["text"] = text
        return "ok"

    monkeypatch.setattr(proc, "_run_turn", fake_turn)
    raw_audio = b"OGG" + b"\x00" * 20
    raw_file = b"%PDF-1.4"
    msg = InboundMessage(
        channel_id="qq-main",
        channel_type="qq",
        channel_subject=ChannelSubject(subject_id="media-user", chat_type="direct"),
        content=[
            TextContent(text=""),
            AudioContent(data=base64.b64encode(raw_audio).decode(), mime_type="audio/ogg"),
            FileContent(
                data=base64.b64encode(raw_file).decode(),
                filename="doc.pdf",
                mime_type="application/pdf",
            ),
        ],
    )

    async def collect():
        return [ev async for ev in proc(msg)]

    asyncio.run(collect())
    text = seen.get("text", "")
    assert "[用户发送了语音/音频" in text and "transcribe_audio(path=" in text
    assert "[用户发送了文件" in text
    assert "用 execute 或 execute_code" in text
    assert "read_file 仅作用于会话虚拟工作区" in text
    att = proc._inbound_attachments(msg, "qq-main:media-user")
    assert len(att["audio"]) == 1 and len(att["files"]) == 1
    assert str(att["audio"][0]) in text and str(att["files"][0]) in text


def test_part_payload_local_url_error_and_ext_fallbacks(tmp_path: Path, monkeypatch) -> None:
    from types import SimpleNamespace

    f = tmp_path / "clip.bin"
    f.write_bytes(b"audio-bytes")
    part = SimpleNamespace(type="audio", local_path=str(f), mime_type="")
    raw, mime = media._part_payload(part)
    assert raw == b"audio-bytes" and mime == "application/octet-stream"

    monkeypatch.setattr(
        media.http, "fetch_bytes", lambda url, timeout=30.0: (b"u", "application/octet-stream")
    )
    raw2, mime2 = media._part_payload(SimpleNamespace(type="file", url="http://x/a", mime_type=""))
    assert raw2 == b"u" and mime2 == "application/octet-stream"

    def boom(url, timeout=30.0):
        raise OSError("net down")

    monkeypatch.setattr(media.http, "fetch_bytes", boom)
    assert media._part_payload(SimpleNamespace(type="file", url="http://x/b")) is None
    assert media._part_payload(SimpleNamespace(type="file")) is None

    assert media._safe_ext(SimpleNamespace(), "unknown/xyz") == ".bin"
    assert media._safe_ext(SimpleNamespace(), "image/weird") in (".png", ".jpg")
