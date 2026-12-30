"""BrowserSession edge paths with fakes: _ensure_started, _close_quiet, snapshot, tools wrappers."""

from __future__ import annotations

import sys
import types
from types import SimpleNamespace

from agent3.tools import browser


class _FakePw:
    def __init__(self, stop_raises: bool = False) -> None:
        self.stop_raises = stop_raises
        self.stopped = False
        self.launch_kwargs: dict = {}
        self.ctx_kwargs: dict = {}

    def start(self):  # noqa: ANN201
        return self

    def stop(self) -> None:
        self.stopped = True
        if self.stop_raises:
            raise RuntimeError("stop failed")

    def __getattr__(self, name: str):  # noqa: ANN204
        if name == "chromium":
            return SimpleNamespace(launch=self._launch)
        raise AttributeError(name)

    def _launch(self, **kw):  # noqa: ANN003, ANN201
        self.launch_kwargs = kw

        class Page:
            timeout = None

            def set_default_timeout(self, ms):  # noqa: ANN001
                Page.timeout = ms

        class Ctx:
            def new_page(self):  # noqa: ANN201
                return Page()

        def _new_context(**c):  # noqa: ANN003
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
    s._exe = None  # noqa: SLF001
    s._ensure_started()  # noqa: SLF001
    assert "executable_path" not in pw.launch_kwargs
    assert pw.launch_kwargs["headless"] is True and s._page is not None  # noqa: SLF001
    s._page.set_default_timeout(1234)

    # second call returns early when a page exists
    s._ensure_started()  # noqa: SLF001
    assert (
        pw.ctx_kwargs["viewport"] == {"width": 1280, "height": 900}
        and pw.ctx_kwargs["locale"] == "zh-CN"
    )

    pw2 = _FakePw()
    _install_fake_playwright(monkeypatch, pw2)
    s2 = browser.BrowserSession(headless=False)
    s2._exe = "/usr/bin/chromium"  # noqa: SLF001
    s2._ensure_started()  # noqa: SLF001
    assert (
        pw2.launch_kwargs["executable_path"] == "/usr/bin/chromium"
        and pw2.launch_kwargs["headless"] is False
    )


def test_close_quiet_and_snapshot_without_page(monkeypatch) -> None:
    pw = _FakePw(stop_raises=True)
    s = browser.BrowserSession()
    s._pw = pw  # noqa: SLF001
    s._page = SimpleNamespace(close=lambda: None)  # noqa: SLF001
    s._context = SimpleNamespace(close=lambda: (_ for _ in ()).throw(RuntimeError("ctx close")))  # noqa: SLF001
    s._browser = SimpleNamespace(close=lambda: None)  # noqa: SLF001
    s._close_quiet()  # noqa: SLF001  (context close + pw.stop failures swallowed)
    assert s._page is None and s._context is None and s._browser is None and s._pw is None  # noqa: SLF001
    assert pw.stopped is True

    # snapshot with no page → fixed text
    assert s._op_snapshot() == "(browser not started)"  # noqa: SLF001

    # close(): call() raising is swallowed and thread join skipped cleanly
    monkeypatch.setattr(s, "call", lambda *a, **k: (_ for _ in ()).throw(TimeoutError("x")))
    s.close()

    # worker loop handles success / exception / shutdown sentinel
    s2 = browser.BrowserSession()
    monkeypatch.setattr(s2, "_ensure_started", lambda: None)  # noqa: SLF001
    seen = []
    s2._op_ping = lambda value: seen.append(value) or "pong"  # noqa: SLF001
    assert s2.call("ping", "v") == "pong" and seen == ["v"]
    s2._op_boom = lambda: (_ for _ in ()).throw(ValueError("inner"))  # noqa: SLF001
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
    monkeypatch.setattr(s3, "_ensure_started", lambda: None)  # noqa: SLF001
    s3._op_slow = lambda: __import__("time").sleep(2)  # noqa: SLF001
    try:
        s3.call("slow", timeout=0.05)
    except TimeoutError as exc:
        assert "timed out" in str(exc)
    else:
        raise AssertionError("expected TimeoutError")
    s3._q.put(None)  # noqa: SLF001
    s3._thread.join(timeout=3)  # noqa: SLF001


def test_tool_wrappers_delegate_and_errors() -> None:
    calls: list = []

    class FakeSession:
        def call(self, name, *args, **kwargs):  # noqa: ANN001, ANN003, ANN002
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
