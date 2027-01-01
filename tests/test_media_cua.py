"""STT, video generation and computer_use adapters (fake HTTP servers + fake driver)."""

from __future__ import annotations

import base64
import json
import stat
import sys
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from types import SimpleNamespace

import pytest

from agent3.core import security as sec
from agent3.core import substrate as SUB
from agent3.tools import stt as STT
from agent3.tools import video as VIDEO


def _load_computer_use_plugin():
    import importlib

    return importlib.import_module("agent3.builtin_plugins.computer_use")


_CUA = _load_computer_use_plugin()
call_cua = _CUA.call_cua
computer_use_enabled = _CUA.computer_use_enabled
driver_path = _CUA.driver_path
make_computer_use_tools = _CUA.make_computer_use_tools

# -- STT -----------------------------------------------------------------------


class _SttServer:
    def __init__(self) -> None:
        self.calls: list[dict] = []
        self.status = 200
        outer = self

        class H(BaseHTTPRequestHandler):
            def do_POST(self):
                n = int(self.headers.get("Content-Length") or 0)
                body = self.rfile.read(n)
                outer.calls.append(
                    {
                        "path": self.path,
                        "auth": self.headers.get("Authorization"),
                        "ctype": self.headers.get("Content-Type", ""),
                        "body": body,
                    }
                )
                payload = (
                    json.dumps({"text": "你好世界"}).encode()
                    if outer.status == 200
                    else json.dumps({"error": "bad"}).encode()
                )
                self.send_response(outer.status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)

            def log_message(self, *a):
                pass

        self.httpd = HTTPServer(("127.0.0.1", 0), H)
        self.port = self.httpd.server_address[1]
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def close(self) -> None:
        self.httpd.shutdown()
        self.httpd.server_close()


def test_stt_transcribe_and_errors(monkeypatch, tmp_path: Path) -> None:
    srv = _SttServer()
    try:
        wav = tmp_path / "voice.wav"
        wav.write_bytes(b"RIFF-fake-audio-bytes")
        monkeypatch.setenv("AGENT3_STT_API_KEY", "stt-secret")
        monkeypatch.setenv("AGENT3_STT_BASE_URL", f"http://127.0.0.1:{srv.port}/v1")
        monkeypatch.setenv("AGENT3_STT_MODEL", "whisper-test")
        out = STT.transcribe_audio(wav, language="zh")
        assert out == "你好世界"
        call = srv.calls[0]
        assert call["path"] == "/v1/audio/transcriptions"
        assert call["auth"] == "Bearer stt-secret"
        assert b'name="file"' in call["body"] and b"RIFF-fake-audio-bytes" in call["body"]
        assert b'name="model"' in call["body"] and b"whisper-test" in call["body"]
        assert b"zh" in call["body"]
        # missing / empty / oversized files
        with pytest.raises(FileNotFoundError):
            STT.transcribe_audio(tmp_path / "nope.wav")
        empty = tmp_path / "empty.wav"
        empty.write_bytes(b"")
        with pytest.raises(ValueError, match="empty"):
            STT.transcribe_audio(empty)
        big = tmp_path / "big.wav"
        big.write_bytes(b"x" * 100)
        monkeypatch.setattr(STT, "MAX_AUDIO_BYTES", 10)
        with pytest.raises(ValueError, match="too large"):
            STT.transcribe_audio(big)
        monkeypatch.setattr(STT, "MAX_AUDIO_BYTES", 25 * 1024 * 1024)
        # API error
        srv.status = 400
        with pytest.raises(RuntimeError, match="stt API error 400"):
            STT.transcribe_audio(wav)
        # tool returns string (success / error)
        srv.status = 200
        tool = STT.make_stt_tools()[0]
        assert tool.name == "transcribe_audio"
        assert tool.invoke({"path": str(wav)}) == "你好世界"
        assert tool.invoke({"path": str(tmp_path / "missing.wav")}).startswith("stt error:")
    finally:
        srv.close()


def test_stt_settings_provider_registry_and_missing(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.delenv("AGENT3_STT_API_KEY", raising=False)
    monkeypatch.delenv("AGENT3_STT_BASE_URL", raising=False)
    monkeypatch.delenv("AGENT3_STT_MODEL", raising=False)
    monkeypatch.delenv("AGENT3_STT_PROVIDER", raising=False)
    prov = tmp_path / "providers.yaml"
    prov.write_text(
        "providers:\n  openai:\n    base_url: http://127.0.0.1:9/v1\n    api_key: pf-key\n"
        "    models: [whisper-1]\n",
        encoding="utf-8",
    )
    monkeypatch.setenv("AGENT3_PROVIDERS_FILE", str(prov))
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.setenv("OPENAI_API_KEY", "")
    st = STT.stt_settings()
    assert st == {"api_key": "pf-key", "base_url": "http://127.0.0.1:9/v1", "model": "whisper-1"}
    # env overrides provider
    monkeypatch.setenv("AGENT3_STT_MODEL", "m2")
    assert STT.stt_settings()["model"] == "m2"
    # no key anywhere → actionable error
    monkeypatch.setenv("AGENT3_PROVIDERS_FILE", str(tmp_path / "empty-providers.yaml"))
    monkeypatch.setenv("AGENT3_STT_PROVIDER", "nonexistent")
    with pytest.raises(RuntimeError, match="speech-to-text not configured"):
        STT.stt_settings()


def test_stt_local_backend_and_fallback(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.delenv("AGENT3_STT_API_KEY", raising=False)
    monkeypatch.delenv("AGENT3_STT_BASE_URL", raising=False)
    monkeypatch.delenv("AGENT3_STT_MODEL", raising=False)
    monkeypatch.delenv("AGENT3_STT_PROVIDER", raising=False)
    monkeypatch.setenv("AGENT3_PROVIDERS_FILE", str(tmp_path / "missing.yaml"))
    monkeypatch.setenv("AGENT3_STT_LOCAL_MODEL_DIR", str(tmp_path / "models"))
    monkeypatch.delenv("AGENT3_STT_BACKEND", raising=False)
    assert STT.stt_backend() == "local"
    monkeypatch.setenv("AGENT3_STT_BACKEND", "bogus")
    with pytest.raises(ValueError, match="invalid AGENT3_STT_BACKEND"):
        STT.stt_backend()
    monkeypatch.setenv("AGENT3_STT_BACKEND", "local")
    settings = STT.local_stt_settings()
    assert settings["model"] == "small" and settings["prompt"]

    wav = tmp_path / "voice.mp3"
    wav.write_bytes(b"fake-mp3")
    calls: list[dict] = []

    class _FakeModel:
        def transcribe(self, audio, **kwargs):
            calls.append({"audio": audio, **kwargs})
            return [SimpleNamespace(text="你好"), SimpleNamespace(text="世界")], None

    monkeypatch.setattr(STT, "_get_local_model", lambda model, model_dir: _FakeModel())
    monkeypatch.setattr(STT, "_decode_audio_ffmpeg", lambda p: [0.0, 0.1])
    assert STT.transcribe_audio(wav, language="zh") == "你好世界"
    assert calls[0]["audio"] == [0.0, 0.1] and calls[0]["language"] == "zh"
    assert calls[0]["beam_size"] == 5 and calls[0]["initial_prompt"]
    # explicit "off" disables initial_prompt
    monkeypatch.setenv("AGENT3_STT_LOCAL_PROMPT", "off")
    calls.clear()
    assert STT.transcribe_audio(wav) == "你好世界"
    assert calls[0]["initial_prompt"] is None

    # model returning no segments is an actionable error
    class _EmptyModel:
        def transcribe(self, audio, **kwargs):
            return [], None

    monkeypatch.setattr(STT, "_get_local_model", lambda model, model_dir: _EmptyModel())
    with pytest.raises(RuntimeError, match="local STT returned no text"):
        STT.transcribe_audio(wav)


# -- video ---------------------------------------------------------------------


class _VideoServer:
    def __init__(self) -> None:
        self.posts: list[dict] = []
        self.poll_count = 0
        self.mode = "poll"
        outer = self

        class H(BaseHTTPRequestHandler):
            def do_POST(self):
                n = int(self.headers.get("Content-Length") or 0)
                body = json.loads(self.rfile.read(n) or b"{}")
                outer.posts.append(
                    {"path": self.path, "auth": self.headers.get("Authorization"), "body": body}
                )
                model = body.get("model")
                if model == "url-model":
                    payload = {
                        "id": "vid-url",
                        "status": "completed",
                        "data": [{"url": f"http://127.0.0.1:{outer.port}/files/v.mp4"}],
                    }
                else:
                    payload = {"id": "vid1", "status": "in_progress"}
                self._json(200, payload)

            def _json(self, status: int, obj: dict) -> None:
                data = json.dumps(obj).encode()
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def do_GET(self):
                if self.path == "/files/v.mp4":
                    data = b"VIDEO-FROM-URL" * 10
                    self.send_response(200)
                    self.send_header("Content-Length", str(len(data)))
                    self.end_headers()
                    self.wfile.write(data)
                    return
                if self.path.startswith("/v1/videos/") and self.path.endswith("/content"):
                    data = b"VIDEO-CONTENT" * 20
                    self.send_response(200)
                    self.send_header("Content-Length", str(len(data)))
                    self.end_headers()
                    self.wfile.write(data)
                    return
                if self.path.startswith("/v1/videos/"):
                    outer.poll_count += 1
                    model = outer.posts[-1]["body"].get("model")
                    if model == "fail-model":
                        self._json(200, {"id": "vid1", "status": "failed", "error": "boom"})
                    elif model == "slow-model" or outer.poll_count < 2:
                        self._json(200, {"id": "vid1", "status": "in_progress"})
                    else:
                        self._json(200, {"id": "vid1", "status": "completed"})
                    return
                self._json(404, {"error": "not found"})

            def log_message(self, *a):
                pass

        self.httpd = HTTPServer(("127.0.0.1", 0), H)
        self.port = self.httpd.server_address[1]
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def close(self) -> None:
        self.httpd.shutdown()
        self.httpd.server_close()


def test_video_generate_poll_download_and_payload(monkeypatch, tmp_path: Path) -> None:
    srv = _VideoServer()
    try:
        monkeypatch.setenv("AGENT3_VIDEO_API_KEY", "vid-secret")
        monkeypatch.setenv("AGENT3_VIDEO_BASE_URL", f"http://127.0.0.1:{srv.port}/v1")
        monkeypatch.setenv("AGENT3_VIDEO_MODEL", "vm")
        monkeypatch.delenv("AGENT3_VIDEO_POLL_INTERVAL", raising=False)
        monkeypatch.delenv("AGENT3_VIDEO_TIMEOUT", raising=False)
        out = VIDEO.generate_video(
            "a cat surfing",
            duration=7,
            resolution="1080p",
            aspect_ratio="9:16",
            image_url="http://example.invalid/a.png",
            out_dir=tmp_path / "vids",
            poll_interval=0.005,
            timeout=5,
        )
        assert out.is_file() and out.read_bytes() == b"VIDEO-CONTENT" * 20
        post = srv.posts[0]
        assert post["path"] == "/v1/videos"
        assert post["auth"] == "Bearer vid-secret"
        assert post["body"] == {
            "model": "vm",
            "prompt": "a cat surfing",
            "seconds": "7",
            "size": "1080p",
            "aspect_ratio": "9:16",
            "image_url": "http://example.invalid/a.png",
        }
        assert srv.poll_count >= 2
        # completed response with data.url downloads the URL
        out2 = VIDEO.generate_video("x", model="url-model", out_dir=tmp_path / "vids2", timeout=5)
        assert out2.read_bytes() == b"VIDEO-FROM-URL" * 10
        # failed status raises with error
        with pytest.raises(RuntimeError, match="status='failed'"):
            VIDEO.generate_video(
                "x", model="fail-model", out_dir=tmp_path, poll_interval=0.005, timeout=5
            )
        # timeout while still in_progress
        with pytest.raises(TimeoutError, match="did not finish"):
            VIDEO.generate_video(
                "x", model="slow-model", out_dir=tmp_path, poll_interval=0.005, timeout=0.05
            )
        # tool wrapper returns MEDIA path / error string
        monkeypatch.setenv("AGENT3_VIDEO_MODEL", "vm")
        monkeypatch.setenv("AGENT3_VIDEO_POLL_INTERVAL", "0.005")
        tool = VIDEO.make_video_tools()[0]
        assert tool.name == "generate_video"
        monkeypatch.chdir(tmp_path)
        txt = tool.invoke(
            {
                "prompt": "hi",
                "duration": 5,
                "aspect_ratio": "16:9",
                "resolution": "720p",
                "model": "",
            }
        )
        # poll_count is already >=2 → completed (server returns completed on second poll)
        assert txt.startswith("MEDIA:") and Path(txt[6:]).is_file()
        monkeypatch.setenv("AGENT3_VIDEO_API_KEY", "")
        monkeypatch.setenv("AGENT3_PROVIDER_OPENAI_API_KEY", "")
        monkeypatch.setenv("AGENT3_PROVIDERS_FILE", str(tmp_path / "empty.yaml"))
        monkeypatch.setenv("AGENT3_VIDEO_PROVIDER", "nonexistent")
        monkeypatch.delenv("AGENT3_VIDEO_BASE_URL", raising=False)
        monkeypatch.setenv("AGENT3_VIDEO_API_KEY", "")
        monkeypatch.setenv("OPENAI_API_KEY", "")
        err = tool.invoke(
            {
                "prompt": "hi",
                "duration": 5,
                "aspect_ratio": "16:9",
                "resolution": "720p",
                "model": "",
            }
        )
        assert err.startswith("video error:") and "not configured" in err
    finally:
        srv.close()


def test_video_settings_missing_model_and_provider(monkeypatch, tmp_path: Path) -> None:
    for k in (
        "AGENT3_VIDEO_API_KEY",
        "AGENT3_VIDEO_BASE_URL",
        "AGENT3_VIDEO_MODEL",
        "AGENT3_VIDEO_PROVIDER",
    ):
        monkeypatch.delenv(k, raising=False)
    prov = tmp_path / "providers.yaml"
    prov.write_text(
        "providers:\n  deepinfra:\n    base_url: http://127.0.0.1:9/v1\n    api_key: di-key\n"
        "    models: [wan-video]\n",
        encoding="utf-8",
    )
    monkeypatch.setenv("AGENT3_PROVIDERS_FILE", str(prov))
    monkeypatch.setenv("AGENT3_VIDEO_PROVIDER", "deepinfra")
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    st = VIDEO.video_settings()
    assert st == {"api_key": "di-key", "base_url": "http://127.0.0.1:9/v1", "model": "wan-video"}
    # model required when provider lists none
    monkeypatch.setenv("AGENT3_VIDEO_API_KEY", "k")
    monkeypatch.setenv("AGENT3_VIDEO_PROVIDER", "openai")
    monkeypatch.setenv("AGENT3_PROVIDERS_FILE", str(tmp_path / "none.yaml"))
    monkeypatch.delenv("AGENT3_VIDEO_MODEL", raising=False)
    with pytest.raises(RuntimeError, match="video model not configured"):
        VIDEO.video_settings()
    monkeypatch.setenv("AGENT3_VIDEO_API_KEY", "")
    monkeypatch.setenv("AGENT3_VIDEO_BASE_URL", "")
    with pytest.raises(RuntimeError, match="video generation not configured"):
        VIDEO.video_settings()
    with pytest.raises(ValueError, match="prompt is empty"):
        VIDEO.generate_video("   ")


# -- computer_use --------------------------------------------------------------


FAKE_DRIVER = r"""#!/usr/bin/env python3
import json, sys, time
args = sys.argv[1:]
action = args[1] if len(args) > 1 else ""
payload = json.loads(args[2]) if len(args) > 2 else {}
out = None
if "--screenshot-out-file" in args:
    out = args[args.index("--screenshot-out-file") + 1]
if action == "list_windows":
    print(json.dumps({"windows": ["w1", "w2"], "echo": payload}))
elif action == "shot":
    if out:
        open(out, "wb").write(b"PNGDATA")
    print("shot ok")
elif action == "fail":
    sys.stderr.write("driver exploded")
    sys.exit(2)
elif action == "daemon_missing":
    sys.stderr.write("Cua Driver daemon is not running on /tmp/x.sock\nStart it first")
    sys.exit(1)
elif action == "hang":
    time.sleep(5)
else:
    print("unknown action", action)
"""


def test_computer_use_adapter_contract(monkeypatch, tmp_path: Path) -> None:
    drv = tmp_path / "cua-driver"
    drv.write_text(FAKE_DRIVER, encoding="utf-8")
    drv.chmod(drv.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    monkeypatch.setenv("AGENT3_CUA_DRIVER", str(drv))
    monkeypatch.setenv("AGENT3_CUA_SDK", "0")
    assert driver_path() == drv
    assert not computer_use_enabled()
    monkeypatch.setenv("AGENT3_COMPUTER_USE", "1")
    assert computer_use_enabled()
    res = call_cua("list_windows", {"pid": 7})
    assert json.loads(res["output"]) == {"windows": ["w1", "w2"], "echo": {"pid": 7}}
    assert res["screenshot"] == ""
    with pytest.raises(ValueError, match="invalid computer_use action"):
        call_cua("Bad/Action")
    with pytest.raises(RuntimeError, match="cua-driver call failed \\(rc=2\\)"):
        call_cua("fail")
    with pytest.raises(RuntimeError, match="daemon is not running") as ei:
        call_cua("daemon_missing")
    assert "serve" in str(ei.value)
    with pytest.raises(TimeoutError, match="timed out"):
        call_cua("hang", timeout=0.2)

    ws = tmp_path / "ws"
    ws.mkdir()
    tool = make_computer_use_tools(ws)[0]
    assert tool.name == "computer_use"
    ok = tool.invoke({"action": "shot", "screenshot_path": "shots/s.png"})
    assert "shot ok" in ok and ok.rstrip().endswith(
        "MEDIA:" + str((ws / "shots" / "s.png").resolve())
    )
    assert (ws / "shots" / "s.png").read_bytes() == b"PNGDATA"
    outside = tool.invoke({"action": "shot", "screenshot_path": "../escape.png"})
    assert "must be inside the workspace" in outside
    err = tool.invoke({"action": "fail"})
    assert err.startswith("computer_use error:") and "rc=2" in err
    no_root = make_computer_use_tools(None)[0]
    assert "requires a workspace" in no_root.invoke(
        {"action": "shot", "screenshot_path": str(tmp_path / "x.png")}
    )
    # no driver anywhere
    monkeypatch.setenv("AGENT3_CUA_DRIVER", str(tmp_path / "missing-driver"))
    monkeypatch.setenv("HOME", str(tmp_path / "nohome"))
    monkeypatch.setenv("PATH", str(tmp_path / "nopath"))
    assert driver_path() is None
    with pytest.raises(RuntimeError, match="cua-driver not found"):
        call_cua("list_windows")


def test_computer_use_security_matrix_and_prompt_notes(tmp_path: Path) -> None:
    ws = tmp_path / "ws"
    ws.mkdir()
    (ws / "systemprompt.md").write_text("P", encoding="utf-8")
    std = sec.SecurityPolicy(mode="standard", workspace=ws)
    d, why = std.check("computer_use", {"action": "click"})
    assert d == sec.ASK and "computer_use" in why
    sysm = sec.SecurityPolicy(mode="system", workspace=ws)
    assert sysm.check("computer_use", {})[0] == sec.ASK
    strict = sec.SecurityPolicy(mode="strict", workspace=ws)
    assert strict.check("computer_use", {})[0] == sec.DENY
    off = sec.SecurityPolicy(mode="off", workspace=ws)
    assert off.check("computer_use", {})[0] == sec.ALLOW
    assert std.check("read_file", {"path": "a"})[0] == sec.ALLOW

    names = [
        SimpleNamespace(name="transcribe_audio"),
        SimpleNamespace(name="generate_video"),
        SimpleNamespace(name="computer_use"),
    ]
    prompt = SUB.build_system_prompt(ws, tools=names)
    assert "## Speech-to-text (STT)" in prompt
    assert "## Video generation" in prompt
    assert "## Desktop control (computer_use)" in prompt
    sub = SUB.DeepAgentsSubstrate()
    assert sub.stt is True and sub.video is True and sub.computer_use is False
    assert STT.make_stt_tools()[0].name == "transcribe_audio"
    assert VIDEO.make_video_tools()[0].name == "generate_video"


def test_computer_use_uses_sdk_when_available(monkeypatch, tmp_path: Path) -> None:
    class _FakeResult:
        text = "sdk-ok"
        images = [SimpleNamespace(data_base64=base64.b64encode(b"SDKPNG").decode())]
        is_error = False
        error_code = None

    class _FakeDriver:
        async def call_tool(self, name, arguments_json):
            assert name == "list_windows"
            return _FakeResult()

    class _FakeCuaDriver:
        @classmethod
        def create(cls, options=None):
            assert options is None  # the plugin passes None -> SDK defaults
            return _FakeDriver()

    monkeypatch.setitem(sys.modules, "cua_driver", SimpleNamespace(CuaDriver=_FakeCuaDriver))
    monkeypatch.delenv("AGENT3_CUA_SDK", raising=False)
    _CUA._SDK_DRIVER = None
    _CUA._SDK_LOOP = None
    shot = tmp_path / "s.png"
    try:
        res = call_cua("list_windows", {"x": 1}, screenshot_out=shot)
        assert res["output"] == "sdk-ok"
        assert res["screenshot"] == str(shot)
        assert shot.read_bytes() == b"SDKPNG"
    finally:
        _CUA._SDK_DRIVER = None
        _CUA._SDK_LOOP = None


def test_computer_use_plugin_registers_only_when_enabled(monkeypatch) -> None:
    from agent3.core.hooks import load_plugin_apis

    self_dir = Path(__file__).resolve().parents[1] / "self"
    monkeypatch.setenv("AGENT3_PLUGIN_TOOLS", "1")
    monkeypatch.delenv("AGENT3_COMPUTER_USE", raising=False)
    tools = [t for api in load_plugin_apis(self_dir, kinds=("builtin",)) for t in api.tools]
    assert "computer_use" not in {getattr(t, "name", "") for t in tools}
    monkeypatch.setenv("AGENT3_COMPUTER_USE", "1")
    tools2 = [
        t
        for api in load_plugin_apis(self_dir, kinds=("builtin",))
        for t in api.tools
        if getattr(t, "name", "") == "computer_use"
    ]
    assert len(tools2) == 1
    # screenshot path must stay inside the plugin api workspace
    assert "must be inside the workspace" in tools2[0].invoke(
        {"action": "shot", "screenshot_path": "/tmp/outside-computer-use.png"}
    )
