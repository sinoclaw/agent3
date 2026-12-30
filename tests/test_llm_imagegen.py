"""LLM credential resolution + image generation tool (fake HTTP, no network)."""

from __future__ import annotations

import base64
from pathlib import Path

import pytest

from agent3.core import llm
from agent3.infra import config
from agent3.tools import imagegen


def test_llm_credentials_env_first(monkeypatch) -> None:
    monkeypatch.setenv("AGENT3_LLM_BASE_URL", "https://env.example/v1 ")
    monkeypatch.setenv("AGENT3_LLM_API_KEY", " env-key ")
    creds = llm.resolve_credentials()
    assert creds.base_url == "https://env.example/v1" and creds.api_key == "env-key"


def test_llm_credentials_hermes_fallback(monkeypatch) -> None:
    monkeypatch.delenv("AGENT3_LLM_BASE_URL", raising=False)
    monkeypatch.delenv("AGENT3_LLM_API_KEY", raising=False)
    monkeypatch.setattr(
        config,
        "load_hermes_config",
        lambda: {"providers": {"deepseek": {"base_url": "https://hermes/v1", "api_key": "k2"}}},
    )
    creds = llm.resolve_credentials()
    assert creds.base_url == "https://hermes/v1" and creds.api_key == "k2"

    # only base_url in config → default base URL is used, key still required
    monkeypatch.setattr(
        config, "load_hermes_config", lambda: {"providers": {"deepseek": {"api_key": "k3"}}}
    )
    assert llm.resolve_credentials().base_url == "https://api.deepseek.com/v1"


def test_llm_credentials_missing_raises(monkeypatch) -> None:
    monkeypatch.delenv("AGENT3_LLM_BASE_URL", raising=False)
    monkeypatch.delenv("AGENT3_LLM_API_KEY", raising=False)
    monkeypatch.setattr(config, "load_hermes_config", lambda: {})
    with pytest.raises(RuntimeError, match="No LLM credentials"):
        llm.resolve_credentials()


def test_imagegen_settings_from_env_and_hermes(monkeypatch) -> None:
    monkeypatch.setenv("AGENT3_IMAGE_API_KEY", " ik ")
    monkeypatch.setenv("AGENT3_IMAGE_BASE_URL", "https://img.example/v1/")
    monkeypatch.setenv("AGENT3_IMAGE_MODEL", "my-model")
    st = imagegen.imagegen_settings()
    assert st == {"api_key": "ik", "base_url": "https://img.example/v1", "model": "my-model"}

    monkeypatch.delenv("AGENT3_IMAGE_API_KEY", raising=False)
    monkeypatch.delenv("AGENT3_IMAGE_BASE_URL", raising=False)
    monkeypatch.delenv("AGENT3_IMAGE_MODEL", raising=False)
    monkeypatch.setattr(
        config, "load_hermes_config", lambda: {"image_gen": {"sensenova": {"api_key": "ck"}}}
    )
    st2 = imagegen.imagegen_settings()
    assert st2 == {
        "api_key": "ck",
        "base_url": "https://token.sensenova.cn/v1",
        "model": "sensenova-u1.6-lite",
    }

    monkeypatch.setattr(config, "load_hermes_config", lambda: {"image_gen": {"api_key": "top"}})
    assert imagegen.imagegen_settings()["api_key"] == "top"

    monkeypatch.setattr(config, "load_hermes_config", lambda: {})
    with pytest.raises(RuntimeError, match="image generation not configured"):
        imagegen.imagegen_settings()


class _Resp:
    def __init__(self, payload: dict) -> None:
        self._payload = payload
        self.content = b""

    def json(self) -> dict:
        return self._payload


def test_generate_image_b64_and_url_and_errors(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("AGENT3_IMAGE_API_KEY", "ik")
    monkeypatch.delenv("AGENT3_IMAGE_BASE_URL", raising=False)
    monkeypatch.delenv("AGENT3_IMAGE_MODEL", raising=False)

    with pytest.raises(ValueError, match="prompt is empty"):
        imagegen.generate_image("   ")

    png = b"\x89PNG" + b"0" * 300
    seen: dict = {}

    def fake_post(url, headers=None, json=None, timeout=None):  # noqa: ANN001, A002
        seen.update(url=url, headers=headers, json=json, timeout=timeout)
        return _Resp({"data": [{"b64_json": base64.b64encode(png).decode()}]})

    monkeypatch.setattr(imagegen.http, "post", fake_post)
    out = imagegen.generate_image("a cat", size="512x512", out_dir=tmp_path / "imgs", timeout=9)
    assert out.is_file() and out.read_bytes() == png and out.parent == (tmp_path / "imgs").resolve()
    assert seen["url"] == "https://token.sensenova.cn/v1/images/generations"
    assert seen["headers"]["Authorization"] == "Bearer ik"
    assert seen["json"] == {
        "model": "sensenova-u1.6-lite",
        "prompt": "a cat",
        "size": "512x512",
        "n": 1,
    }
    assert seen["timeout"] == 9

    # url form
    monkeypatch.setattr(
        imagegen.http, "post", lambda *a, **k: _Resp({"data": [{"url": "https://cdn/x.png"}]})
    )
    got: dict = {}

    def fake_get(url, timeout=None):  # noqa: ANN001, A002
        got.update(url=url, timeout=timeout)
        r = _Resp({})
        r.content = png
        return r

    monkeypatch.setattr(imagegen.http, "get", fake_get)
    out2 = imagegen.generate_image("dog", out_dir=tmp_path / "imgs2")
    assert out2.read_bytes() == png and got == {"url": "https://cdn/x.png", "timeout": 180.0}

    # empty data
    monkeypatch.setattr(imagegen.http, "post", lambda *a, **k: _Resp({"data": []}))
    with pytest.raises(RuntimeError, match="no data"):
        imagegen.generate_image("x", out_dir=tmp_path / "i3")

    # neither b64_json nor url
    monkeypatch.setattr(imagegen.http, "post", lambda *a, **k: _Resp({"data": [{"foo": 1}]}))
    with pytest.raises(RuntimeError, match="neither b64_json nor url"):
        imagegen.generate_image("x", out_dir=tmp_path / "i4")

    # too small → looks empty
    tiny = base64.b64encode(b"x" * 10).decode()
    monkeypatch.setattr(
        imagegen.http, "post", lambda *a, **k: _Resp({"data": [{"b64_json": tiny}]})
    )
    with pytest.raises(RuntimeError, match="looks empty"):
        imagegen.generate_image("x", out_dir=tmp_path / "i5")


def test_make_image_tools_wraps_ok_and_errors(monkeypatch) -> None:
    tools = imagegen.make_image_tools()
    assert [t.name for t in tools] == ["generate_image"]
    tool = tools[0]

    monkeypatch.setattr(
        imagegen, "generate_image", lambda prompt, size="1024x1024": Path("/tmp/x.png")
    )
    assert tool.invoke({"prompt": "cat", "size": "512x512"}) == "MEDIA:/tmp/x.png"

    def boom(prompt, size="1024x1024"):  # noqa: ANN001, ARG001
        raise RuntimeError("nope")

    monkeypatch.setattr(imagegen, "generate_image", boom)
    assert tool.invoke({"prompt": "cat"}).startswith("image error: RuntimeError: nope")
