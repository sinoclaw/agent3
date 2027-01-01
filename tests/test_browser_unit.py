"""Browser tools unit tests: ops against a fake page + tool wrappers (no Chromium)."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest

from agent3.core import egress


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
bmod = _BROWSER


class FakeKeyboard:
    def __init__(self) -> None:
        self.pressed: list[str] = []

    def press(self, key: str) -> None:
        self.pressed.append(key)


class FakePage:
    def __init__(self) -> None:
        self.url = "https://example.com/page"
        self.gotos: list[tuple] = []
        self.clicks: list[tuple] = []
        self.fills: list[tuple] = []
        self.presses: list[tuple] = []
        self.keyboard = FakeKeyboard()
        self.shots: list[dict] = []
        self.eval_result: object = 123
        self.links: list[dict] = [
            {"text": "Docs", "href": "https://example.com/docs"},
            {"text": "", "href": "https://example.com/no-text"},
            {"text": "Bad", "href": ""},
        ]
        self.fail_click_selector = False
        self.fail_wait = False
        self.fail_title = False
        self.fail_inner_text = False
        self.body_text = "  hello   world\n second line  "

    def title(self) -> str:
        if self.fail_title:
            raise RuntimeError("no title")
        return "Example"

    def inner_text(self, css: str) -> str:
        if self.fail_inner_text:
            raise RuntimeError("no body")
        return self.body_text

    def goto(self, url: str, wait_until: str = "load") -> None:
        self.gotos.append((url, wait_until))
        self.url = url

    def wait_for_load_state(self, state: str, timeout: int = 0) -> None:
        if self.fail_wait:
            raise TimeoutError("load state never reached")

    def click(self, target: str, timeout: int = 0) -> None:
        if self.fail_click_selector:
            raise RuntimeError("no selector")
        self.clicks.append(("css", target))

    def get_by_text(self, text: str, exact: bool = False):
        page = self
        return SimpleNamespace(
            first=SimpleNamespace(click=lambda timeout=0: page.clicks.append(("text", text)))
        )

    def fill(self, selector: str, text: str, timeout: int = 0) -> None:
        self.fills.append((selector, text))

    def press(self, selector: str, key: str) -> None:
        self.presses.append((selector, key))

    def eval_on_selector_all(self, css: str, script: str) -> list[dict]:
        return self.links

    def evaluate(self, script: str) -> object:
        return self.eval_result

    def screenshot(self, path: str, full_page: bool = False) -> None:
        self.shots.append({"path": path, "full_page": full_page})
        Path(path).write_bytes(b"\x89PNG" + b"0" * 50)

    def go_back(self) -> None:
        self.url = "https://example.com/prev"


def _session() -> bmod.BrowserSession:
    s = bmod.BrowserSession()
    s._page = FakePage()
    return s


def test_find_chromium(monkeypatch) -> None:
    monkeypatch.setattr(bmod.glob, "glob", lambda pat: [])
    assert bmod.find_chromium() is None
    monkeypatch.setattr(
        bmod.glob, "glob", lambda pat: ["/usr/bin/chromium"] if "chromium" in pat else []
    )
    assert bmod.find_chromium() == "/usr/bin/chromium"


def test_page_summary_and_truncation() -> None:
    s = _session()
    out = s._page_summary()
    assert "Title: Example" in out and "URL: https://example.com/page" in out
    assert "hello world second line" in out and "\n" not in out.split("Text: ")[1]
    s._page.body_text = "x" * 50
    out2 = s._page_summary(max_chars=10)
    assert out2.endswith("…[truncated, 50 chars total]")
    s._page.fail_title = True
    assert "Title: \n" in s._page_summary()
    s._page.fail_inner_text = True
    assert "Text: (empty)" in s._page_summary()


def test_goto_egress_and_scheme_handling() -> None:
    s = _session()
    with pytest.raises(egress.EgressBlocked):
        s._op_goto("http://169.254.169.254/latest/meta-data/")
    out = s._op_goto("example.com/x")
    assert s._page.gotos[-1] == ("https://example.com/x", "domcontentloaded")
    assert "URL: https://example.com/x" in out
    s._page.fail_wait = True  # networkidle timeout tolerated
    assert "Title: Example" in s._op_goto("https://example.com/y")


def test_snapshot_without_page() -> None:
    s = bmod.BrowserSession()
    assert s._op_snapshot() == "(browser not started)"


def test_click_type_press(monkeypatch) -> None:
    s = _session()
    s._op_click("#btn")
    assert s._page.clicks[-1] == ("css", "#btn")
    s._page.fail_click_selector = True
    s._op_click("Submit")
    assert s._page.clicks[-1] == ("text", "Submit")
    s._page.fail_wait = True
    out = s._op_click("x")
    assert "Title: Example" in out and len(out) < 4000

    assert s._op_type("#q", "hello") == "filled #q"
    assert s._page.fills[-1] == ("#q", "hello")
    out2 = s._op_type("#q", "world", submit=True)
    assert s._page.presses[-1] == ("#q", "Enter") and "Title: Example" in out2

    out3 = s._op_press("Escape")
    assert s._page.keyboard.pressed[-1] == "Escape" and "Title: Example" in out3


def test_links_eval_screenshot_back_close(tmp_path: Path, monkeypatch) -> None:
    s = _session()
    links = s._op_links(limit=2)
    assert (
        "Docs → https://example.com/docs" in links and "(no text)" in links and "Bad" not in links
    )

    s._page.links = []
    assert s._op_links() == "(no links)"

    s._page.eval_result = "y" * 5000
    assert len(s._op_eval("1+1")) == 4000

    shot = s._op_screenshot(str(tmp_path / "a.png"))
    assert Path(shot).is_file() and s._page.shots[-1]["full_page"] is False

    monkeypatch.chdir(tmp_path)
    default_shot = s._op_screenshot("")
    assert (
        Path(default_shot).is_file()
        and Path(default_shot).parent == (tmp_path / "browser_screenshots").resolve()
    )

    assert "URL: https://example.com/prev" in s._op_back()
    assert s._op_close() == "closed" and s._page is None


def test_session_call_runs_on_worker_thread() -> None:
    s = bmod.BrowserSession()
    s._ensure_started = lambda: None
    s._page = FakePage()
    s._op_ping = lambda x: f"pong:{x}"  # type: ignore[attr-defined]
    assert s.call("ping", "a") == "pong:a"
    s._op_boom = lambda: (_ for _ in ()).throw(ValueError("bad"))  # type: ignore[attr-defined]
    with pytest.raises(RuntimeError, match="ValueError: bad"):
        s.call("boom")
    with pytest.raises(AttributeError):
        s.call("nonexistent")
    s.close()


def test_make_browser_tools_wrappers(monkeypatch) -> None:
    calls: list[tuple] = []

    class FakeSession:
        def call(self, name, *args, **kwargs):
            calls.append((name, args, kwargs))
            if name == "goto":
                raise RuntimeError("boom")
            return "ok:" + name

    tools = bmod.make_browser_tools(FakeSession())
    names = [t.name for t in tools]
    assert names[0] == "browser_navigate" and "browser_close" in names and len(names) == 10
    by = {t.name: t for t in tools}
    assert (
        by["browser_navigate"]
        .invoke({"url": "https://x", "max_chars": 100})
        .startswith("browser error (goto): RuntimeError: boom")
    )
    assert by["browser_snapshot"].invoke({}) == "ok:snapshot"
    assert by["browser_click"].invoke({"target": "#a"}) == "ok:click"
    assert by["browser_type"].invoke({"selector": "#q", "text": "t", "submit": True}) == "ok:type"
    assert calls[-1] == ("type", ("#q", "t"), {"submit": True})
    assert by["browser_links"].invoke({"limit": 5}) == "ok:links"
    assert calls[-1] == ("links", (), {"limit": 5})

    monkeypatch.setattr(bmod, "_default_session", None)
    s1 = bmod.default_session()
    s2 = bmod.default_session()
    assert s1 is s2 and isinstance(s1, bmod.BrowserSession)
