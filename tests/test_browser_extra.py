"""BrowserSession edge paths with fakes: _ensure_started, _close_quiet, snapshot, tools wrappers."""

from __future__ import annotations

import sys
import types
from types import SimpleNamespace


def _load_plugin(name: str):
    import importlib.util
    from pathlib import Path

    path = Path(__file__).resolve().parents[1] / "src" / "agent3" / "builtin_plugins" / f"{name}.py"
    spec = importlib.util.spec_from_file_location(f"agent3_plugin_{name}_test", path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


_BROWSER = _load_plugin("browser")
browser = _BROWSER


class _FakePw:
    def __init__(self, stop_raises: bool = False) -> None:
        self.stop_raises = stop_raises
        self.stopped = False
        self.launch_kwargs: dict = {}
        self.ctx_kwargs: dict = {}

    def start(self):
        return self

    def stop(self) -> None:
        self.stopped = True
        if self.stop_raises:
            raise RuntimeError("stop failed")

    def __getattr__(self, name: str):
        if name == "chromium":
            return SimpleNamespace(launch=self._launch)
        raise AttributeError(name)

    def _launch(self, **kw):
        self.launch_kwargs = kw

        class Page:
            timeout = None

            def set_default_timeout(self, ms):
                Page.timeout = ms

        class Ctx:
            def new_page(self):
                return Page()

        def _new_context(**c):
            self.ctx_kwargs = c
            return Ctx()

        return SimpleNamespace(new_context=_new_context, close=lambda: None)


def _install_fake_playwright(monkeypatch, pw: _FakePw) -> None:
    mod = types.ModuleType("playwright")
    sync_mod = types.ModuleType("playwright.sync_api")
    sync_mod.sync_playwright = lambda: pw  # type: ignore[attr-defined]
    mod.sync_api = sync_mod  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "playwright", mod)
    monkeypatch.setitem(sys.modules, "playwright.sync_api", sync_mod)


def test_ensure_started_with_and_without_executable(monkeypatch) -> None:
    pw = _FakePw()
    _install_fake_playwright(monkeypatch, pw)
    s = browser.BrowserSession(timeout_ms=1234)
    s._exe = None
    s._ensure_started()
    assert "executable_path" not in pw.launch_kwargs
    assert pw.launch_kwargs["headless"] is True and s._page is not None
    s._page.set_default_timeout(1234)

    # second call returns early when a page exists
    s._ensure_started()
    assert (
        pw.ctx_kwargs["viewport"] == {"width": 1280, "height": 900}
        and pw.ctx_kwargs["locale"] == "zh-CN"
    )

    pw2 = _FakePw()
    _install_fake_playwright(monkeypatch, pw2)
    s2 = browser.BrowserSession(headless=False)
    s2._exe = "/usr/bin/chromium"
    s2._ensure_started()
    assert (
        pw2.launch_kwargs["executable_path"] == "/usr/bin/chromium"
        and pw2.launch_kwargs["headless"] is False
    )


def test_close_quiet_and_snapshot_without_page(monkeypatch) -> None:
    pw = _FakePw(stop_raises=True)
    s = browser.BrowserSession()
    s._pw = pw
    s._page = SimpleNamespace(close=lambda: None)
    s._context = SimpleNamespace(close=lambda: (_ for _ in ()).throw(RuntimeError("ctx close")))
    s._browser = SimpleNamespace(close=lambda: None)
    s._close_quiet()
    assert s._page is None and s._context is None and s._browser is None and s._pw is None
    assert pw.stopped is True

    # snapshot with no page → fixed text
    assert s._op_snapshot() == "(browser not started)"

    # close(): call() raising is swallowed and thread join skipped cleanly
    monkeypatch.setattr(s, "call", lambda *a, **k: (_ for _ in ()).throw(TimeoutError("x")))
    s.close()

    # worker loop handles success / exception / shutdown sentinel
    s2 = browser.BrowserSession()
    monkeypatch.setattr(s2, "_ensure_started", lambda: None)
    seen = []
    s2._op_ping = lambda value: seen.append(value) or "pong"
    assert s2.call("ping", "v") == "pong" and seen == ["v"]
    s2._op_boom = lambda: (_ for _ in ()).throw(ValueError("inner"))
    try:
        s2.call("boom")
    except RuntimeError as exc:
        assert "ValueError: inner" in str(exc)
    else:
        raise AssertionError("expected RuntimeError")
    try:
        s2.call("does_not_exist")
    except AttributeError:
        pass
    else:
        raise AssertionError("expected AttributeError for unknown op")
    s2.close()

    # call timeout
    s3 = browser.BrowserSession()
    monkeypatch.setattr(s3, "_ensure_started", lambda: None)
    s3._op_slow = lambda: __import__("time").sleep(2)
    try:
        s3.call("slow", timeout=0.05)
    except TimeoutError as exc:
        assert "timed out" in str(exc)
    else:
        raise AssertionError("expected TimeoutError")
    s3._q.put(None)
    s3._thread.join(timeout=3)


def test_tool_wrappers_delegate_and_errors() -> None:
    calls: list = []

    class FakeSession:
        def call(self, name, *args, **kwargs):
            calls.append((name, args, kwargs))
            if name == "eval":
                raise RuntimeError("boom")
            return f"{name}-ok"

    tools = {t.name: t for t in browser.make_browser_tools(session=FakeSession())}
    assert tools["browser_press"].invoke({"key": "Enter"}).startswith("press-ok")
    assert "boom" in tools["browser_eval"].invoke({"script": "1+1"})
    assert tools["browser_screenshot"].invoke({"path": "/tmp/x.png"}).startswith("screenshot-ok")
    assert tools["browser_back"].invoke({}).startswith("back-ok")
    assert tools["browser_close"].invoke({}).startswith("close-ok")
    names = [c[0] for c in calls]
    assert names[:2] == ["press", "eval"] and names[-1] == "close"
