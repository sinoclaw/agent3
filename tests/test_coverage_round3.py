"""Round-3 coverage: vision / webtools / media / sessions / cli memory|cron|a2a commands."""

from __future__ import annotations

import base64
import io
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

# ---- vision -------------------------------------------------------------------


def _png(size=(100, 50), mode="RGB") -> bytes:
    from PIL import Image

    img = Image.new(mode, size, color=(255, 0, 0) if mode == "RGB" else None)
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def test_vision_settings_and_load_bytes(tmp_path: Path, monkeypatch) -> None:
    from agent3.tools import vision

    monkeypatch.setattr(
        vision.config,
        "env",
        lambda k: {
            "AGENT3_VISION_API_KEY": "k",
            "AGENT3_VISION_BASE_URL": "http://v/",
            "AGENT3_VISION_MODEL": "m",
        }.get(k),
    )
    st = vision.vision_settings()
    assert st == {"base_url": "http://v", "model": "m", "api_key": "k"}

    monkeypatch.setattr(vision.config, "env", lambda k: {"AGENT3_VISION_API_KEY": "k"}.get(k))
    monkeypatch.setattr(
        vision.config,
        "load_hermes_config",
        lambda: {"auxiliary": {"vision": {"base_url": "http://aux/", "model": "mv"}}},
    )
    assert vision.vision_settings()["base_url"] == "http://aux"

    monkeypatch.setattr(vision.config, "env", lambda k: None)
    monkeypatch.setattr(vision.config, "load_hermes_config", lambda: {})
    with pytest.raises(RuntimeError, match="vision settings missing"):
        vision.vision_settings()

    raw = _png()
    b64, mime = vision._load_bytes("data:image/png;base64," + base64.b64encode(raw).decode())
    assert mime == "image/png" and b64 == raw
    # default mime for bare data URI
    _, m2 = vision._load_bytes("data:,aGVsbG8=")
    assert m2 == "image/png"

    f = tmp_path / "a.png"
    f.write_bytes(raw)
    assert vision._load_bytes(str(f))[1] == "image/png"
    with pytest.raises(FileNotFoundError):
        vision._load_bytes(str(tmp_path / "missing.png"))

    monkeypatch.setattr(vision.http, "fetch_bytes", lambda url, timeout=30.0: (raw, "image/webp"))
    assert vision._load_bytes("https://x/y.png") == (raw, "image/webp")


def test_vision_prepare_image_crop_resize_convert_and_fallback() -> None:
    from agent3.tools import vision

    raw = _png((80, 40))
    b64, mime = vision.prepare_image(raw, "image/png", region=[0, 0, 20, 10])
    assert mime == "image/jpeg" and base64.b64decode(b64)[:2] == b"\xff\xd8"

    from PIL import Image

    big = _png((400, 100))
    b64_big, _ = vision.prepare_image(big, "image/png", max_edge=50)
    img = Image.open(io.BytesIO(base64.b64decode(b64_big)))
    assert max(img.size) == 50

    rgba = _png((10, 10), mode="RGBA")
    _, mime3 = vision.prepare_image(rgba, "image/png")
    assert mime3 == "image/jpeg"

    fallback_b64, fallback_mime = vision.prepare_image(b"not-an-image", "")
    assert base64.b64decode(fallback_b64) == b"not-an-image" and fallback_mime == "image/png"


def test_vision_analyze_and_tool(tmp_path: Path, monkeypatch) -> None:
    from agent3.tools import vision

    f = tmp_path / "x.png"
    f.write_bytes(_png())
    monkeypatch.setattr(
        vision, "vision_settings", lambda: {"base_url": "http://v", "model": "m", "api_key": "k"}
    )
    captured: dict = {}

    class Resp:
        def __init__(self, payload):  # noqa: ANN001
            self.payload = payload

        def json(self):  # noqa: ANN201
            return self.payload

    def fake_post(url, headers=None, json=None, timeout=None):  # noqa: ANN001, ANN003, ARG001
        captured.update(url=url, headers=headers, json=json, timeout=timeout)
        return Resp({"choices": [{"message": {"content": "  a cat  "}}]})

    monkeypatch.setattr(vision.http, "post", fake_post)
    out = vision.analyze_image(str(f), question="what?", region=[1, 1, 30, 20])
    assert out == "a cat"
    assert captured["url"] == "http://v/chat/completions"
    assert (
        captured["json"]["model"] == "m"
        and "data:image/jpeg;base64,"
        in captured["json"]["messages"][0]["content"][1]["image_url"]["url"]
    )

    monkeypatch.setattr(
        vision.http, "post", lambda *a, **k: Resp({"choices": [{"message": {"reasoning": "r"}}]})
    )
    assert vision.analyze_image(str(f)) == "r"
    monkeypatch.setattr(vision.http, "post", lambda *a, **k: Resp({"choices": []}))
    assert vision.analyze_image(str(f)) == "(vision model returned no text)"

    tool = vision.make_vision_tools()[0]
    assert tool.invoke({"image": str(tmp_path / "missing.png")}).startswith(
        "vision error: FileNotFoundError"
    )
    monkeypatch.setattr(vision.http, "post", fake_post)
    assert tool.invoke({"image": str(f), "question": "q"}) == "a cat"


# ---- webtools -----------------------------------------------------------------


def test_web_search_text_and_html_to_text(monkeypatch) -> None:
    from agent3.tools import webtools
    from agent3.tools.mcp import McpError

    calls: dict = {}

    class Client:
        def call_tool(self, name, args):  # noqa: ANN001, ANN202
            calls.update(name=name, args=args)
            return "result-text " * 20

    monkeypatch.setattr(webtools, "baidu_search_client", lambda: Client())
    out = webtools.web_search_text("hello", top_k=99, max_chars=20)
    assert (
        out == ("result-text " * 20)[:20]
        and calls["args"]["resource_type_filter"][0]["top_k"] == 10
    )
    webtools.web_search_text("q", top_k=0)
    assert calls["args"]["resource_type_filter"][0]["top_k"] == 1

    class Boom:
        def call_tool(self, *a, **k):  # noqa: ANN001, ANN003, ANN002
            raise McpError("down")

    monkeypatch.setattr(webtools, "baidu_search_client", lambda: Boom())
    assert webtools.web_search_text("q") == "search error: down"
    monkeypatch.setattr(
        webtools, "baidu_search_client", lambda: SimpleNamespace(call_tool=lambda n, a: "")
    )
    assert webtools.web_search_text("q") == "(no results)"

    html = "<html><head><title>T &amp; X</title><style>.a{}</style></head><body><article><p>Hello&nbsp;<b>World</b></p><script>x()</script></article></body></html>"
    txt = webtools.html_to_text(html)
    assert txt.startswith("T & X") and "Hello World" in txt and "x()" not in txt and ".a" not in txt
    assert webtools.html_to_text("<p>no title</p>") == "no title"


def test_web_extract_text_and_tools(monkeypatch) -> None:
    from agent3.tools import webtools

    assert webtools.web_extract_text("ftp://x") == "web_extract only accepts http(s) URLs"

    def boom(*a, **k):  # noqa: ANN002, ANN003, ANN202
        raise RuntimeError("dns")

    monkeypatch.setattr(webtools._http, "get", boom)
    assert webtools.web_extract_text("http://x") == "fetch failed: RuntimeError: dns"

    class Resp:
        headers = {"content-type": "text/html; charset=utf-8"}
        text = "<html><title>T</title><body>Body text</body></html>"

    seen: dict = {}

    def fake_get(url, timeout=None, headers=None, retries=None):  # noqa: ANN001, ANN003
        seen.update(url=url, timeout=timeout, headers=headers, retries=retries)
        return Resp()

    monkeypatch.setattr(webtools._http, "get", fake_get)
    assert webtools.web_extract_text(" http://x/a ") == "T\nT Body text"
    assert seen["url"] == "http://x/a" and "Mozilla" in seen["headers"]["User-Agent"]

    class Plain:
        headers = {"content-type": "text/plain"}
        text = "plain body"

    monkeypatch.setattr(webtools._http, "get", lambda *a, **k: Plain())
    assert webtools.web_extract_text("http://x", max_chars=5) == "plain"

    tools = {t.name: t for t in webtools.make_web_tools()}
    monkeypatch.setattr(webtools, "web_search_text", lambda q, top_k=8: "S")
    monkeypatch.setattr(webtools, "web_extract_text", lambda url, max_chars=6000: "E")
    assert tools["web_search"].invoke({"query": "q"}) == "S"
    assert tools["web_extract"].invoke({"url": "http://x"}) == "E"


# ---- media --------------------------------------------------------------------


def test_media_helpers(tmp_path: Path, monkeypatch) -> None:
    from agent3.channels import media

    img = tmp_path / "a.png"
    img.write_bytes(_png())
    keep, found = media.split_media_mentions(
        f"line1\nMEDIA:{img}\nMEDIA:{tmp_path / 'missing.png'}\nline2"
    )
    assert found == [img] and "line1" in keep and "line2" in keep and "missing.png" in keep

    assert media.mime_ext("image/jpeg") in (".jpg", ".jpeg") and media.mime_ext("") == ".png"

    part = SimpleNamespace(data=base64.b64encode(b"abc").decode(), mime_type="image/png")
    assert media.image_bytes(part) == (b"abc", "image/png")
    local = SimpleNamespace(url="", local_path=str(img))
    assert media.image_bytes(local) == (img.read_bytes(), "image/png")
    assert media.image_bytes(SimpleNamespace()) is None
    monkeypatch.setattr(media.http, "fetch_bytes", lambda url, timeout=30.0: (b"net", "image/gif"))
    assert media.image_bytes(SimpleNamespace(url="http://x/i.gif")) == (b"net", "image/gif")
    monkeypatch.setattr(
        media.http, "fetch_bytes", lambda url, timeout=30.0: (_ for _ in ()).throw(OSError("x"))
    )
    assert media.image_bytes(SimpleNamespace(url="http://x/i.gif")) is None

    msg = SimpleNamespace(
        content=[
            SimpleNamespace(type="text"),
            SimpleNamespace(type="image", data="", url="", local_path=""),
            SimpleNamespace(type="image", data=""),  # empty bytes after decode
            SimpleNamespace(
                type="image", data=base64.b64encode(b"img-bytes").decode(), mime_type="image/png"
            ),
            SimpleNamespace(
                type="image", data=base64.b64encode(b"img-bytes").decode(), mime_type="image/png"
            ),
        ]
    )
    saved = media.save_inbound_images(msg, tmp_path / "sess", key="k")
    assert (
        len(saved) == 2
        and saved[0] == saved[1]
        and saved[0].is_file()
        and saved[0].read_bytes() == b"img-bytes"
    )
    assert saved[0].parent.name == "images"


def test_media_outbound_part(tmp_path: Path) -> None:
    from agent3.channels import media

    png = tmp_path / "x.png"
    png.write_bytes(_png())
    mp3 = tmp_path / "x.mp3"
    mp3.write_bytes(b"ID3" + b"0" * 200)
    txt = tmp_path / "x.bin"
    txt.write_bytes(b"data")
    assert type(media.outbound_part(png)).__name__ == "ImageContent"
    assert type(media.outbound_part(mp3)).__name__ == "AudioContent"
    part = media.outbound_part(txt)
    assert type(part).__name__ == "FileContent" and getattr(part, "filename", "x.bin") == "x.bin"


# ---- sessions -----------------------------------------------------------------


def _write_session(
    base: Path, sid: str, key: str | None, rows: list[dict], *, bad_meta: bool = False
) -> Path:
    sd = base / sid
    sd.mkdir(parents=True)
    if bad_meta:
        (sd / "session.json").write_text("{bad", encoding="utf-8")
    elif key is not None:
        (sd / "session.json").write_text(json.dumps({"session": key}), encoding="utf-8")
    with (sd / "transcript.jsonl").open("w", encoding="utf-8") as fh:
        for r in rows:
            fh.write(json.dumps(r) + "\n")
        fh.write("not json\n\n")
    return sd


def test_sessions_search_and_read_edges(tmp_path: Path) -> None:
    from agent3.tools import sessions

    base = tmp_path / "runs"
    base.mkdir()
    (base / "notadir.txt").write_text("x", encoding="utf-8")
    (base / "no_transcript").mkdir()
    _write_session(
        base,
        "s1",
        "qq-main:u1",
        [
            {"turn": 1, "user": "hello world", "assistant": "hi there"},
            {"turn": 2, "user": "second alpha", "assistant": "beta answer " + "x" * 400},
        ],
    )
    _write_session(
        base, "s2", None, [{"turn": 1, "user": "only here", "assistant": "ok"}], bad_meta=True
    )
    dirs = [tmp_path / "missing-dir", base]

    assert sessions.search_sessions("   ", dirs) == "session_search: empty query"
    assert "(no past conversation matches 'zzz')" in sessions.search_sessions("zzz", dirs)
    hit = sessions.search_sessions("alpha beta", dirs)
    assert "session=qq-main:u1 turn=2" in hit and "…" in hit
    assert "session=qq-main:u1 turn=1" not in hit
    limited = sessions.search_sessions("hello", dirs, limit=1)
    assert limited.count("---") == 0
    # bad meta → fallback to sid as key
    assert "session=s2 turn=1" in sessions.search_sessions("only", dirs)

    assert sessions.read_session("", dirs) == "read_session: empty session"
    part = sessions.read_session("qq-main", dirs, limit=1)
    assert "showing last 1" in part and "turn 2" in part and "turn 1" not in part
    assert "sid=s2" in sessions.read_session("s2", dirs)
    assert sessions.read_session("nope", dirs) == "(no session matching 'nope')"

    tools = {t.name: t for t in sessions.make_session_tools(dirs, default_session="qq-main:u1")}
    assert "turn 2" in tools["session_read"].invoke({})
    assert "session=qq-main:u1" in tools["session_search"].invoke({"query": "alpha"})


# ---- serve commands -----------------------------------------------------------


def test_cli_memory_actions(capsys, monkeypatch) -> None:
    from agent3 import cli
    from agent3.tools import memory

    monkeypatch.setattr(
        memory, "recall_text", lambda text, bank_id=None, url=None: f"R:{text}:{bank_id}:{url}"
    )
    monkeypatch.setattr(
        memory, "retain_text", lambda text, bank_id=None, url=None: f"S:{text}:{bank_id}:{url}"
    )
    monkeypatch.setattr(
        memory, "reflect_text", lambda text, bank_id=None, url=None: f"F:{text}:{bank_id}:{url}"
    )
    assert cli.main(["memory", "recall", "q", "--bank", "b", "--url", "u"]) == 0
    assert "R:q:b:u" in capsys.readouterr().out
    cli.main(["memory", "save", "s"])
    assert "S:s:None:None" in capsys.readouterr().out
    cli.main(["memory", "reflect", "r"])
    assert "F:r:None:None" in capsys.readouterr().out


def test_cli_cron_actions(capsys, monkeypatch) -> None:
    from agent3 import cli
    from agent3.tools import cron as cron_mod

    class FakeStore:
        jobs: list = []

        def __init__(self) -> None:
            pass

        def add(self, schedule, prompt, session, channel, label=""):  # noqa: ANN001, ANN003
            if schedule == "bad":
                raise ValueError("bad schedule")
            job = SimpleNamespace(
                id="j1",
                schedule=schedule,
                prompt=prompt,
                session=session,
                channel=channel,
                next_run=0,
            )
            FakeStore.jobs.append(job)
            return job

        def list(self):  # noqa: ANN201
            return FakeStore.jobs

        def remove(self, jid):  # noqa: ANN001, ANN201
            return jid == "j1"

    monkeypatch.setattr(cron_mod, "CronStore", FakeStore)
    monkeypatch.setattr(cron_mod, "fmt_time", lambda t: "T")
    monkeypatch.setattr(cron_mod, "fmt_job", lambda job: f"JOB {job.id} {job.schedule}")

    assert cli.main(["cron", "list"]) == 0 and "(no scheduled tasks)" in capsys.readouterr().out
    assert (
        cli.main(
            [
                "cron",
                "add",
                "every 30m",
                "do it",
                "--session",
                "s",
                "--channel",
                "c",
                "--label",
                "l",
            ]
        )
        == 0
    )
    out = capsys.readouterr().out
    assert "scheduled j1 (every 30m) next at T" in out
    assert (
        cli.main(["cron", "add", "bad", "x"]) == 1
        and "error: bad schedule" in capsys.readouterr().out
    )
    assert cli.main(["cron", "list"]) == 0 and "JOB j1 every 30m" in capsys.readouterr().out
    assert cli.main(["cron", "rm", "j1"]) == 0 and "removed" in capsys.readouterr().out
    assert cli.main(["cron", "rm", "nope"]) == 1 and "no such task: nope" in capsys.readouterr().out


def test_cli_a2a_standalone_wiring(monkeypatch, tmp_path: Path) -> None:
    from agent3 import cli
    from agent3.channels import a2a
    from agent3.channels import gateway as gw

    seen: dict = {}

    def fake_serve(processor, **kw):  # noqa: ANN001, ANN003
        seen.update(processor=processor, serve=kw)

    monkeypatch.setattr(a2a, "serve", fake_serve)
    rc = cli.main(
        [
            "a2a",
            "--host",
            "0.0.0.0",
            "--port",
            "9911",
            "--public-url",
            "http://pub",
            "--token",
            "tok",
            "--token-file",
            "/tmp/tf",
            "--output",
            str(tmp_path),
            "--model",
            "m",
            "--memory-bank",
            "bank",
            "--save-memory",
            "--security",
            "system",
            "--yes",
            "--allow-path",
            str(tmp_path),
        ]
    )
    assert rc == 0
    sv = seen["serve"]
    assert sv == {
        "host": "0.0.0.0",
        "port": 9911,
        "public_url": "http://pub",
        "token": "tok",
        "token_file": "/tmp/tf",
    }
    proc = seen["processor"]
    assert isinstance(proc, gw.Agent3Processor)
    assert (
        proc.auto_approve is True
        and proc.memory_bank == "bank"
        and proc.engine.memory_autosave is True
    )
    assert proc.security == "system"
