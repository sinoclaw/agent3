"""Textual TUI for agent³ — interactive chat over the same TurnEngine as gateway/A2A.

Runs the agent in a worker thread (``asyncio.to_thread``) so the UI stays
responsive.  Security ``ask`` decisions are surfaced in the transcript and
resolved with ``/approve`` / ``/deny`` (same protocol as the IM gateway); without
a reply within the approval timeout the request is denied (fail-closed).
"""

from __future__ import annotations

import asyncio
import time
from typing import Any

from ..infra import ledger

try:  # textual is an optional extra ("tui")
    from rich.text import Text
    from textual.app import App
    from textual.containers import Vertical
    from textual.widgets import Footer, Header, Input, RichLog, Static
except Exception:  # pragma: no cover - exercised only when the extra is missing

    class _TuiStub:  # minimal stand-in so the names stay bound and type-checkable
        def __init__(self, *args: Any, **kwargs: Any) -> None: ...

        def __call__(self, *args: Any, **kwargs: Any) -> Any: ...

        def __enter__(self) -> _TuiStub: ...

        def __exit__(self, *exc: Any) -> bool: ...

        def __getattr__(self, name: str) -> Any: ...

    App = object  # type: ignore[assignment,misc]
    Text = _TuiStub  # type: ignore[assignment]
    # the class below is only defined when textual is present (`if App is not object`)
    Vertical = Footer = Header = Input = RichLog = Static = _TuiStub  # type: ignore[assignment,misc]


class TuiApprover:
    """Approver callback for the security layer; waits for /approve or /deny in the TUI."""

    def __init__(self, timeout: float = 300.0) -> None:
        self.timeout = timeout
        self.pending: Any | None = None  # PendingApproval
        self._app: Any | None = None

    def bind(self, app: Any) -> None:
        self._app = app

    def ask(self, tool: str, args: dict[str, Any], reason: str) -> bool:
        from .approval import PendingApproval

        req = PendingApproval(tool, args or {}, reason)
        self.pending = req
        if self._app is not None:
            try:
                self._app.call_from_thread(self._app.show_approval, req)
            except Exception:
                pass
        answered = req.event.wait(self.timeout)
        self.pending = None
        if not answered:
            return False
        return bool(req.approved)


def _processor_cls():
    from .gateway import Agent3Processor

    class TuiProcessor(Agent3Processor):
        """Agent3Processor whose security approvals are answered in the TUI."""

        def _make_approver(self, key: str):
            if self.auto_approve:
                return lambda tool, args, reason: True
            approver = self.tui_approver  # type: ignore[attr-defined]
            assert isinstance(approver, TuiApprover)
            return approver.ask

    return TuiProcessor


def make_tui_processor(
    *,
    approver: TuiApprover,
    model: str | None = None,
    memory_bank: str | None = None,
    memory_autosave: bool = False,
    security: str = "standard",
    output_dir: Any = "runs/tui",
    workspace: Any = None,
    harness: Any = None,
    self_dir: Any = None,
    auto_approve: bool = False,
    allow_paths: Any = None,
) -> Any:
    """Build an :class:`Agent3Processor` wired to ``approver`` (used by ``agent3 tui``)."""
    cls = _processor_cls()
    proc = cls(
        model=model,
        memory_bank=memory_bank,
        memory_autosave=memory_autosave,
        security=security,
        output_dir=output_dir,
        workspace=workspace,
        harness=harness,
        self_dir=self_dir,
        auto_approve=auto_approve,
        allow_paths=allow_paths,
    )
    proc.tui_approver = approver  # type: ignore[attr-defined]
    return proc


if App is not object:

    class Agent3TUI(App):  # type: ignore[misc,valid-type]
        """agent³ terminal UI."""

        TITLE = "agent³"
        CSS = """
        Screen { layout: vertical; }
        #log { height: 1fr; border: round $primary; padding: 0 1; }
        #status { height: 1; color: $text-muted; padding: 0 1; }
        #input { dock: bottom; }
        """

        BINDINGS = [
            ("ctrl+c", "quit", "退出"),
            ("ctrl+l", "clear_log", "清屏"),
            ("f1", "show_help", "帮助"),
        ]

        def __init__(
            self,
            processor: Any,
            *,
            session_key: str = "tui:local",
            model: str = "",
            security: str = "standard",
            approver: TuiApprover | None = None,
        ) -> None:
            super().__init__()
            self.processor = processor
            self.session_key = session_key
            self.model = model or getattr(processor, "model", "")
            self.security = security
            self.approver = approver
            if approver is not None:
                approver.bind(self)
            self.busy = False
            self.log_lines: list[str] = []

        # -- composition -----------------------------------------------------------
        def compose(self) -> Any:  # textual ComposeResult = Iterable[Widget]
            yield Header(show_clock=False)
            with Vertical():
                yield RichLog(id="log", wrap=True, markup=False, highlight=False)
                yield Static("", id="status")
            yield Input(placeholder="输入消息后回车；/help 查看命令", id="input")
            yield Footer()

        def on_mount(self) -> None:
            self.title = "agent³"
            self.sub_title = (
                f"model={self.model} security={self.security} session={self.session_key}"
            )
            self._write(
                "system",
                f"agent³ TUI — model={self.model} security={self.security} session={self.session_key}",
            )
            self._write(
                "system", "输入消息回车发送；/help /cost /security /new /approve /deny /exit"
            )
            self._update_status()
            self.query_one("#input", Input).focus()

        # -- rendering helpers -------------------------------------------------------
        def _write(self, role: str, text: str) -> None:
            self.log_lines.append(f"{role}: {text}")
            styles = {
                "user": ("你> ", "bold cyan"),
                "assistant": ("", ""),
                "system": ("", "dim"),
                "approval": ("⚠ ", "bold yellow"),
            }
            prefix, style = styles.get(role, ("", ""))
            try:
                widget = self.query_one("#log", RichLog)
                t = Text()
                if prefix:
                    t.append(prefix, style=style)
                t.append(text, style=style)
                widget.write(t)
                widget.scroll_end(animate=False)
            except Exception:
                pass

        def _update_status(self, note: str = "") -> None:
            rows = [
                r
                for r in ledger.read_ledger(getattr(self.processor, "output_dir", "."))
                if r.get("session") == self.session_key
            ]
            s = ledger.summarize(rows)["total"]
            state = note or ("⏳ 思考中…" if self.busy else "就绪")
            text = (
                f"{state} · turns={s['turns']} tokens={s['prompt_tokens']}+{s['completion_tokens']}"
                f" ¥{s['cost_cny']:.4f} tools={s['tool_calls']} · {self.model}/{self.security}"
            )
            try:
                self.query_one("#status", Static).update(text)
            except Exception:
                pass

        # -- approval ----------------------------------------------------------------
        def show_approval(self, req: Any) -> None:
            self._write(
                "approval",
                "需要确认一个操作：\n" + req.summary() + "\n回复 /approve 或 /deny（超时视为拒绝）",
            )
            self._update_status("等待审批：/approve 或 /deny")

        def _answer_approval(self, text: str) -> bool:
            """Handle an approval reply; returns True when the message was consumed."""
            from .approval import is_approval_command, parse_approval

            pending = self.approver.pending if self.approver is not None else None
            if pending is None or pending.event.is_set():
                if is_approval_command(text):
                    self._write("system", "当前没有待确认的操作。")
                    return True
                return False
            verdict = parse_approval(text)
            if verdict is None:
                if is_approval_command(text):
                    self._write("system", "当前没有待确认的操作。")
                    return True
                self._write("system", "⏳ 还有一条待确认的操作，请回复 /approve 或 /deny。")
                return True
            pending.approved = verdict
            pending.event.set()
            self._write("system", "✅ 已同意，继续执行…" if verdict else "❌ 已拒绝。")
            return True

        # -- commands & turns ---------------------------------------------------------
        def submit(self, text: str) -> None:
            text = str(text or "").strip()
            if not text:
                return
            if self._answer_approval(text):
                return
            if text in ("/exit", "/quit", "exit", "quit"):
                self.exit()
                return
            if text == "/help":
                self._write(
                    "system",
                    "/cost 累计 token/费用 · /security 安全策略 · /new 清空屏幕 · /approve /deny 审批 · /exit 退出",
                )
                return
            if text == "/cost":
                self._write("system", self._cost_line())
                return
            if text == "/security":
                events = getattr(getattr(self.processor, "engine", None), "last_policy", None)
                self._write(
                    "system",
                    f"security mode = {self.security}" + (f" · {events}" if events else ""),
                )
                return
            if text == "/new":
                try:
                    self.query_one("#log", RichLog).clear()
                except Exception:
                    pass
                self.log_lines.clear()
                self._write("system", "（屏幕已清空；会话历史保留）")
                return
            if self.busy:
                self._write("system", "⏳ 上一轮还在运行，请稍候…")
                return
            self._write("user", text)
            self.busy = True
            self._update_status()
            self.run_worker(self._turn_worker(text), exclusive=False)

        def _cost_line(self) -> str:
            rows = [
                r
                for r in ledger.read_ledger(getattr(self.processor, "output_dir", "."))
                if r.get("session") == self.session_key
            ]
            s = ledger.summarize(rows)["total"]
            return (
                f"turns={s['turns']} tokens={s['prompt_tokens']}+{s['completion_tokens']}"
                f" cost=¥{s['cost_cny']:.4f} tool_calls={s['tool_calls']}"
            )

        async def _turn_worker(self, text: str) -> None:
            started = time.time()
            try:
                answer = await asyncio.to_thread(self.processor._run_turn, self.session_key, text)
            except Exception as exc:
                answer = f"✗ {type(exc).__name__}: {exc}"
            self._write("assistant", answer)
            self.busy = False
            self._update_status(f"完成 {time.time() - started:.1f}s")

        def on_input_submitted(self, event: Any) -> None:
            inp = event.input
            value = inp.value
            inp.value = ""
            self.submit(value)

        def action_clear_log(self) -> None:
            self.submit("/new")

        def action_show_help(self) -> None:
            self.submit("/help")


def run_tui(
    *,
    session_key: str = "tui:local",
    model: str | None = None,
    memory_bank: str | None = None,
    memory_autosave: bool = False,
    security: str = "standard",
    output_dir: Any = "runs/tui",
    workspace: Any = None,
    harness: Any = None,
    self_dir: Any = None,
    auto_approve: bool = False,
    allow_paths: Any = None,
) -> None:
    """Create the processor + approver and run the Textual app (blocking)."""
    if App is object:
        raise RuntimeError(
            "textual is not installed — run: pip install 'agent3[tui]' (or pip install textual)"
        )
    from ..infra.config import approval_timeout

    approver = TuiApprover(timeout=approval_timeout())
    proc = make_tui_processor(
        approver=approver,
        model=model,
        memory_bank=memory_bank,
        memory_autosave=memory_autosave,
        security=security,
        output_dir=output_dir,
        workspace=workspace,
        harness=harness,
        self_dir=self_dir,
        auto_approve=auto_approve,
        allow_paths=allow_paths,
    )
    app = Agent3TUI(
        proc,
        session_key=session_key,
        model=model or proc.model,
        security=security,
        approver=approver,
    )
    app.run()


__all__ = ["Agent3TUI", "TuiApprover", "make_tui_processor", "run_tui"]
