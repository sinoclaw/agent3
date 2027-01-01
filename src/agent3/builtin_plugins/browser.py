"""Browser tools for agent³ — Playwright (sync API) on a dedicated worker thread.

Playwright's sync API is bound to the thread that created it, while agent³ runs
each turn in a worker thread (asyncio.to_thread) and may serve concurrent
conversations — so one :class:`BrowserSession` owns a background thread and all
browser calls are submitted to it through a queue.

Chromium is the one already installed for Hermes (``~/.cache/ms-playwright``);
no extra download is needed.  If no browser binary is found we fall back to
Playwright's bundled browser.
"""

from __future__ import annotations

import glob
import os
import queue
import threading
import time
from pathlib import Path
from typing import Any

from agent3.infra import config

_DEFAULT_TIMEOUT_MS = 12_000


def find_chromium() -> str | None:
    """Locate an installed Chromium/Chrome binary."""
    patterns = [
        str(Path.home() / ".cache/ms-playwright/chromium-*/chrome-linux64/chrome"),
        str(Path.home() / ".cache/ms-playwright/chromium-*/chrome-linux/chrome"),
        "/usr/bin/chromium",
        "/usr/bin/chromium-browser",
        "/usr/bin/google-chrome",
    ]
    for pat in patterns:
        hits = sorted(glob.glob(pat), reverse=True)
        if hits:
            return hits[0]
    return None


class BrowserSession:
    """One headless Chromium + page, owned by a dedicated worker thread."""

    def __init__(
        self,
        headless: bool = True,
        timeout_ms: int = _DEFAULT_TIMEOUT_MS,
        profile_dir: str | Path | None = None,
    ) -> None:
        self.headless = headless
        self.timeout_ms = timeout_ms
        self.profile_dir = profile_dir
        self._q: queue.Queue = queue.Queue()
        self._thread: threading.Thread | None = None
        self._lock = threading.Lock()
        self._pw: Any = None
        self._browser: Any = None
        self._context: Any = None
        self._page: Any = None
        self._state_file: Path | None = None
        self._exe = find_chromium()

    # -- worker loop -----------------------------------------------------------
    def _ensure_thread(self) -> None:
        with self._lock:
            if self._thread is None or not self._thread.is_alive():
                self._thread = threading.Thread(
                    target=self._loop, name="agent3-browser", daemon=True
                )
                self._thread.start()

    def _loop(self) -> None:
        while True:
            item = self._q.get()
            if item is None:
                self._close_quiet()
                return
            fn, args, kwargs, box = item
            try:
                self._ensure_started()
                box["result"] = fn(*args, **kwargs)
            except Exception as exc:
                box["error"] = f"{type(exc).__name__}: {exc}"
            finally:
                box["event"].set()

    def _ensure_started(self) -> None:
        if self._page is not None:
            return
        from playwright.sync_api import sync_playwright

        self._pw = sync_playwright().start()
        launch_kwargs: dict[str, Any] = {
            "headless": self.headless,
            "args": ["--no-sandbox", "--disable-dev-shm-usage", "--disable-gpu"],
        }
        if self._exe:
            launch_kwargs["executable_path"] = self._exe
        context_kwargs: dict[str, Any] = {
            "viewport": {"width": 1280, "height": 900},
            "locale": "zh-CN",
            "user_agent": (
                "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
                "(KHTML, like Gecko) Chrome/124.0 Safari/537.36"
            ),
        }
        profile = self._profile_path()
        self._state_file = None
        if profile is not None:
            # Persistent login state: cookies/localStorage via Playwright storage_state
            # (more reliable than Chromium's user-data-dir flush on close).
            profile.mkdir(parents=True, exist_ok=True)
            try:
                os.chmod(profile, 0o700)
            except OSError:
                pass
            state_file = profile / "storage_state.json"
            self._state_file = state_file
            if state_file.is_file():
                try:
                    import json

                    doc = json.loads(state_file.read_text(encoding="utf-8"))
                    if isinstance(doc, dict):
                        context_kwargs["storage_state"] = str(state_file)
                except (OSError, ValueError):
                    pass
        self._browser = self._pw.chromium.launch(**launch_kwargs)
        self._context = self._browser.new_context(**context_kwargs)
        self._page = self._context.new_page()
        self._page.set_default_timeout(self.timeout_ms)

    def _profile_path(self) -> Path | None:
        """Persistent profile dir: explicit arg > AGENT3_BROWSER_PROFILE > ~/.agent3/browser_profile.

        ``AGENT3_BROWSER_EPHEMERAL=1`` forces the old throwaway context.
        """
        if self.profile_dir:
            return Path(str(self.profile_dir)).expanduser()
        raw = config.env("AGENT3_BROWSER_PROFILE")
        if raw:
            return Path(raw).expanduser()
        if config.env("AGENT3_BROWSER_EPHEMERAL").strip().lower() in ("1", "true", "yes", "on"):
            return None
        return config.agent3_home() / "browser_profile"

    def _save_state(self) -> None:
        if self._state_file is None or self._context is None:
            return
        try:
            self._state_file.parent.mkdir(parents=True, exist_ok=True)
            self._context.storage_state(path=str(self._state_file))
            try:
                os.chmod(self._state_file, 0o600)
            except OSError:
                pass
        except Exception:
            pass

    def _close_quiet(self) -> None:
        self._save_state()
        for obj in ("_page", "_context", "_browser"):
            try:
                if getattr(self, obj) is not None:
                    getattr(self, obj).close()
            except Exception:
                pass
        try:
            if self._pw is not None:
                self._pw.stop()
        except Exception:
            pass
        self._page = self._context = self._browser = self._pw = None

    # -- public API (thread-safe) ----------------------------------------------
    def call(self, name: str, *args: Any, timeout: float = 90.0, **kwargs: Any) -> Any:
        """Run ``self._op_<name>(*args, **kwargs)`` on the worker thread and return its result."""
        self._ensure_thread()
        box: dict[str, Any] = {"event": threading.Event()}
        self._q.put((getattr(self, f"_op_{name}"), args, kwargs, box))
        if not box["event"].wait(timeout):
            raise TimeoutError(f"browser {name} timed out after {timeout}s")
        if "error" in box:
            raise RuntimeError(box["error"])
        return box.get("result")

    def close(self) -> None:
        try:
            self.call("close", timeout=15)
        except Exception:
            pass
        with self._lock:
            if self._thread is not None and self._thread.is_alive():
                self._q.put(None)
                self._thread.join(timeout=5)

    # -- operations (run on the worker thread) ----------------------------------
    def _page_summary(self, max_chars: int = 4000) -> str:
        page = self._page
        title = ""
        try:
            title = page.title()
        except Exception:
            pass
        try:
            text = page.inner_text("body")
        except Exception:
            text = ""
        text = " ".join(text.split()) if text else ""
        if len(text) > max_chars:
            text = text[:max_chars] + f" …[truncated, {len(text)} chars total]"
        return f"Title: {title}\nURL: {page.url}\nText: {text or '(empty)'}"

    def _op_goto(
        self, url: str, wait_until: str = "domcontentloaded", max_chars: int = 4000
    ) -> str:
        if not url.startswith(("http://", "https://")):
            url = "https://" + url
        from agent3.core import egress

        egress.check(url)  # raises EgressBlocked -> caught by _safe and returned as text
        self._page.goto(url, wait_until=wait_until)
        try:
            self._page.wait_for_load_state("networkidle", timeout=5000)
        except Exception:
            pass
        return self._page_summary(max_chars)

    def _op_snapshot(self, max_chars: int = 4000) -> str:
        if self._page is None:
            return "(browser not started)"
        return self._page_summary(max_chars)

    def _op_click(self, target: str) -> str:
        page = self._page
        try:
            page.click(target, timeout=5000)
        except Exception:
            # treat as text/label
            locator = page.get_by_text(target, exact=False).first
            locator.click(timeout=5000)
        try:
            page.wait_for_load_state("domcontentloaded", timeout=5000)
        except Exception:
            pass
        return self._page_summary(2000)

    def _op_type(self, selector: str, text: str, submit: bool = False) -> str:
        page = self._page
        page.fill(selector, text, timeout=8000)
        if submit:
            page.press(selector, "Enter")
            try:
                page.wait_for_load_state("domcontentloaded", timeout=5000)
            except Exception:
                pass
            return self._page_summary(2000)
        return f"filled {selector}"

    def _op_press(self, key: str) -> str:
        self._page.keyboard.press(key)
        return self._page_summary(2000)

    def _op_links(self, limit: int = 30) -> str:
        page = self._page
        items = page.eval_on_selector_all(
            "a[href]",
            "els => els.slice(0, %d).map(e => ({text: (e.innerText||'').trim().slice(0,80), href: e.href}))"  # noqa: UP031  (%d keeps the JS braces literal)
            % int(limit),
        )
        lines = [
            f"- {it.get('text') or '(no text)'} → {it.get('href')}"
            for it in items
            if it.get("href")
        ]
        return "\n".join(lines) if lines else "(no links)"

    def _op_eval(self, script: str) -> str:
        res = self._page.evaluate(script)
        return str(res)[:4000]

    def _op_screenshot(self, path: str = "") -> str:
        page = self._page
        if not path:
            out_dir = Path("browser_screenshots")
            out_dir.mkdir(parents=True, exist_ok=True)
            path = str(out_dir / f"shot-{int(time.time())}.png")
        page.screenshot(path=path, full_page=False)
        return str(Path(path).resolve())

    def _op_back(self) -> str:
        self._page.go_back()
        return self._page_summary(2000)

    def _op_close(self) -> str:
        self._close_quiet()
        return "closed"


_default_session: BrowserSession | None = None
_default_lock = threading.Lock()


def default_session() -> BrowserSession:
    global _default_session  # noqa: PLW0603  (module-level browser singleton, guarded by _default_lock)
    with _default_lock:
        if _default_session is None:
            _default_session = BrowserSession()
        return _default_session


def make_browser_tools(session: BrowserSession | None = None) -> list[Any]:
    """LangChain tools wrapping a :class:`BrowserSession`."""
    from langchain_core.tools import tool

    s = session or default_session()

    def _safe(name: str, *args: Any, **kwargs: Any) -> str:
        try:
            return str(s.call(name, *args, **kwargs))
        except Exception as exc:
            return f"browser error ({name}): {type(exc).__name__}: {exc}"

    @tool
    def browser_navigate(url: str, max_chars: int = 4000) -> str:
        """Open a URL in a headless Chromium browser and return the page title + visible text."""
        return _safe("goto", url, max_chars=int(max_chars))

    @tool
    def browser_snapshot(max_chars: int = 4000) -> str:
        """Return the current browser page's title, URL and visible text."""
        return _safe("snapshot", max_chars=int(max_chars))

    @tool
    def browser_click(target: str) -> str:
        """Click an element on the current page: CSS selector or visible text."""
        return _safe("click", target)

    @tool
    def browser_type(selector: str, text: str, submit: bool = False) -> str:
        """Fill an input (CSS selector) with text; submit=True presses Enter."""
        return _safe("type", selector, text, submit=bool(submit))

    @tool
    def browser_press(key: str) -> str:
        """Press a keyboard key (e.g. 'Enter', 'Escape', 'PageDown')."""
        return _safe("press", key)

    @tool
    def browser_links(limit: int = 30) -> str:
        """List links on the current page (text → href)."""
        return _safe("links", limit=int(limit))

    @tool
    def browser_eval(script: str) -> str:
        """Evaluate a JavaScript expression on the page and return the result."""
        return _safe("eval", script)

    @tool
    def browser_screenshot(path: str = "") -> str:
        """Take a screenshot of the current page; returns the PNG path."""
        return _safe("screenshot", path)

    @tool
    def browser_back() -> str:
        """Go back to the previous page."""
        return _safe("back")

    @tool
    def browser_close() -> str:
        """Close the browser (frees memory). It restarts automatically on next use."""
        return _safe("close")

    return [
        browser_navigate,
        browser_snapshot,
        browser_click,
        browser_type,
        browser_press,
        browser_links,
        browser_eval,
        browser_screenshot,
        browser_back,
        browser_close,
    ]


def register(api):
    """Register the Playwright browser tools as the default-on ``browser`` feature."""
    for tool in make_browser_tools():
        api.register_tool(tool, default_on=True, feature="browser")
