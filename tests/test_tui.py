"""Textual TUI tests via App.run_test (no real model)."""

from __future__ import annotations

import asyncio
import threading
from pathlib import Path

from textual.widgets import Input

from agent3.channels.tui import Agent3TUI, TuiApprover, make_tui_processor


class FakeProc:
    model = "deepseek-flash"

    def __init__(self, out: Path, answer: str = "你好 ★") -> None:
        self.output_dir = out
        self.answer = answer
        self.calls: list[tuple[str, str]] = []

    def _run_turn(self, key: str, text: str) -> str:
        self.calls.append((key, text))
        return self.answer


def _app(tmp_path: Path, answer: str = "你好 ★"):
    proc = FakeProc(tmp_path, answer)
    approver = TuiApprover(timeout=3.0)
    app = Agent3TUI(
        proc, session_key="tui:test", model="deepseek-flash", security="standard", approver=approver
    )
    return app, proc, approver


async def _wait(pilot, cond, tries: int = 150) -> None:  # noqa: ANN001
    for _ in range(tries):
        if cond():
            return
        await pilot.pause()
        await asyncio.sleep(0.02)


def test_tui_turn_flow_and_commands(tmp_path: Path) -> None:
    app, proc, _ = _app(tmp_path)

    async def go() -> None:
        async with app.run_test() as pilot:
            await pilot.pause()
            app.query_one("#input", Input).value = "hello"
            await pilot.press("enter")
            await _wait(pilot, lambda: not app.busy)
            assert proc.calls == [("tui:test", "hello")]
            assert any(line == "assistant: 你好 ★" for line in app.log_lines)
            assert (
                any("完成" in line or "就绪" in line for line in app.log_lines) or app.busy is False
            )

            app.submit("/help")
            app.submit("/security")
            app.submit("/cost")
            await pilot.pause()
            joined = "\n".join(app.log_lines)
            assert (
                "/approve" in joined and "security mode = standard" in joined and "cost=¥" in joined
            )

            app.submit("/new")
            await pilot.pause()
            assert app.log_lines and app.log_lines[0].startswith("system: （屏幕已清空")

    asyncio.run(go())


def test_tui_approval_approve_and_deny(tmp_path: Path) -> None:
    app, _, approver = _app(tmp_path)

    async def go() -> None:
        async with app.run_test() as pilot:
            await pilot.pause()
            out: dict[str, bool] = {}

            def ask_worker() -> None:
                out["ok"] = approver.ask("execute", {"command": "curl http://x"}, "network egress")

            t = threading.Thread(target=ask_worker)
            t.start()
            await _wait(pilot, lambda: approver.pending is not None)
            await _wait(pilot, lambda: any("需要确认一个操作" in line for line in app.log_lines))
            assert any("需要确认一个操作" in line for line in app.log_lines)
            # an unrelated message is intercepted while an approval is pending
            app.submit("在吗")
            app.submit("/approve")
            t.join(timeout=3)
            assert out.get("ok") is True
            await _wait(pilot, lambda: approver.pending is None)

            def ask_worker2() -> None:
                try:
                    out["no"] = approver.ask("execute", {"command": "wget x"}, "egress")
                except Exception as exc:  # noqa: BLE001
                    out["err"] = repr(exc)

            t2 = threading.Thread(target=ask_worker2)
            t2.start()
            await _wait(pilot, lambda: approver.pending is not None)
            await _wait(pilot, lambda: any("需要确认一个操作" in line for line in app.log_lines))
            app.submit("/deny")
            await _wait(pilot, lambda: "no" in out)
            assert out.get("no") is False

    asyncio.run(go())


def test_make_tui_processor_uses_approver(tmp_path: Path) -> None:
    from agent3.channels import tui as tui_mod

    approver = TuiApprover(timeout=1.0)
    proc = make_tui_processor(approver=approver, output_dir=tmp_path)
    fn = proc._make_approver("k")  # type: ignore[attr-defined]
    assert fn == approver.ask

    auto = make_tui_processor(approver=approver, output_dir=tmp_path, auto_approve=True)
    assert auto._make_approver("k")("execute", {}, "x") is True  # type: ignore[attr-defined]
    assert tui_mod.TuiApprover is TuiApprover


def test_cmd_tui_wires_arguments(monkeypatch, tmp_path: Path, capsys) -> None:
    from agent3 import cli
    from agent3.channels import tui as tui_mod

    seen: dict = {}
    monkeypatch.setattr(tui_mod, "run_tui", lambda **kw: seen.update(kw))
    assert (
        cli.main(
            [
                "tui",
                "--session",
                "tui:x",
                "--output",
                str(tmp_path),
                "--yes",
                "--security",
                "strict",
                "--model",
                "m",
            ]
        )
        == 0
    )
    assert (
        seen["session_key"] == "tui:x"
        and seen["auto_approve"] is True
        and seen["security"] == "strict"
    )
    assert str(seen["output_dir"]).endswith(str(tmp_path)) and seen["model"] == "m"
    capsys.readouterr()


def test_tui_shows_engine_exception(tmp_path: Path) -> None:
    class Boom(FakeProc):
        def _run_turn(self, key: str, text: str) -> str:
            raise RuntimeError("boom")

    import agent3.channels.tui as tui_mod

    approver = TuiApprover(timeout=1.0)
    app = tui_mod.Agent3TUI(
        Boom(tmp_path), session_key="tui:test", model="m", security="standard", approver=approver
    )

    async def go() -> None:
        async with app.run_test() as pilot:
            await pilot.pause()
            app.submit("hi")
            await _wait(pilot, lambda: not app.busy)
            assert any("✗ RuntimeError: boom" in line for line in app.log_lines)

    asyncio.run(go())
