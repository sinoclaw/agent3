"""Tests for the browser tool layer (no real browser launch)."""

from __future__ import annotations

import time
from pathlib import Path

import pytest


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
BrowserSession = _BROWSER.BrowserSession
find_chromium = _BROWSER.find_chromium
make_browser_tools = _BROWSER.make_browser_tools


class FakeSession(BrowserSession):
    """A BrowserSession whose worker thread runs fake ops (never starts Playwright)."""

    def _ensure_started(self) -> None:
        return

    def _op_goto(
        self, url: str, wait_until: str = "domcontentloaded", max_chars: int = 4000
    ) -> str:
        return f"Title: fake\nURL: {url}"

    def _op_slow(self) -> str:
        time.sleep(0.5)
        return "done"


def test_browser_session_runs_ops_on_worker_thread() -> None:
    s = FakeSession()
    try:
        assert "URL: https://x" in s.call("goto", "https://x")
        with pytest.raises(TimeoutError):
            s.call("slow", timeout=0.05)
    finally:
        s.close()


def test_browser_tools_wrap_session_and_catch_errors() -> None:
    class BoomSession:
        def call(self, name, *args, **kwargs):
            if name == "goto":
                return "Title: ok\nURL: https://a\nText: hi"
            raise RuntimeError("boom")

    tools = {t.name: t for t in make_browser_tools(session=BoomSession())}
    assert "browser_navigate" in tools and "browser_screenshot" in tools
    assert "Title: ok" in tools["browser_navigate"].invoke({"url": "https://a"})
    out = tools["browser_snapshot"].invoke({})
    assert out.startswith("browser error (snapshot): RuntimeError: boom")


def test_persistent_profile_wiring(tmp_path: Path, monkeypatch) -> None:
    import json
    import sys
    import types

    calls: dict = {}

    class FakePage:
        def __init__(self) -> None:
            self.timeout = None

        def set_default_timeout(self, ms: int) -> None:
            self.timeout = ms

        def close(self) -> None:
            calls["page_closed"] = True

    class FakeContext:
        def __init__(self, kwargs: dict) -> None:
            self.kwargs = kwargs
            self._page = FakePage()

        def new_page(self) -> FakePage:
            return self._page

        def storage_state(self, path: str) -> None:
            calls["saved_to"] = path
            Path(path).write_text(json.dumps({"cookies": [], "origins": []}), encoding="utf-8")

        def close(self) -> None:
            calls["context_closed"] = True

    class FakeBrowser:
        def new_context(self, **kwargs):
            calls["context_kwargs"] = kwargs
            return FakeContext(kwargs)

        def close(self) -> None:
            calls["browser_closed"] = True

    class FakeChromium:
        def launch(self, **kwargs):
            calls["launch_kwargs"] = kwargs
            return FakeBrowser()

        def launch_persistent_context(self, **kwargs):
            raise AssertionError("should use storage_state rather than user-data-dir")

    class FakePW:
        chromium = FakeChromium()

        def stop(self) -> None:
            calls["stopped"] = True

    class Starter:
        def start(self):
            return FakePW()

    mod = types.ModuleType("playwright.sync_api")
    mod.sync_playwright = Starter
    parent = types.ModuleType("playwright")
    parent.sync_api = mod
    monkeypatch.setitem(sys.modules, "playwright", parent)
    monkeypatch.setitem(sys.modules, "playwright.sync_api", mod)

    prof = tmp_path / "prof"
    prof.mkdir()
    (prof / "storage_state.json").write_text(
        json.dumps({"cookies": [{"name": "a"}], "origins": []}), encoding="utf-8"
    )
    s = BrowserSession(profile_dir=prof, timeout_ms=5000)
    s._ensure_started()
    assert "launch_kwargs" in calls
    kw = calls["context_kwargs"]
    assert kw.get("storage_state") == str(prof / "storage_state.json")
    assert (prof.stat().st_mode & 0o777) == 0o700
    assert s._page.timeout == 5000
    s._close_quiet()
    assert calls.get("context_closed") and calls.get("browser_closed")
    assert calls.get("saved_to") == str(prof / "storage_state.json")
    assert ((prof / "storage_state.json").stat().st_mode & 0o777) == 0o600


def _playwright_available() -> bool:
    if find_chromium() is None:
        return False
    try:
        import playwright.sync_api  # noqa: F401
    except Exception:
        return False
    return True


@pytest.mark.skipif(not _playwright_available(), reason="Playwright/Chromium not installed")
def test_real_profile_persists_cookies(tmp_path: Path) -> None:
    import http.server
    import threading

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            body = b"<html><body><h1>persist-test</h1></body></html>"
            self.send_response(200)
            self.send_header("Content-Type", "text/html")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    port = srv.server_address[1]
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    prof = tmp_path / "real-prof"
    url = f"http://127.0.0.1:{port}/"
    try:
        s1 = BrowserSession(profile_dir=prof, timeout_ms=15000)
        try:
            out = s1.call("goto", url)
            assert "persist-test" in out
            s1.call("eval", "document.cookie = 'sid=abc123; path=/'")
            assert "sid=abc123" in s1.call("eval", "document.cookie")
        finally:
            s1.close()
        s2 = BrowserSession(profile_dir=prof, timeout_ms=15000)
        try:
            s2.call("goto", url)
            assert "sid=abc123" in s2.call("eval", "document.cookie")
        finally:
            s2.close()
    finally:
        srv.shutdown()
        srv.server_close()
