"""Tests for the browser tool layer (no real browser launch)."""

from __future__ import annotations

import time

import pytest

from agent3.tools.browser import BrowserSession, make_browser_tools


class FakeSession(BrowserSession):
    """A BrowserSession whose worker thread runs fake ops (never starts Playwright)."""

    def _ensure_started(self) -> None:  # noqa: D401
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
