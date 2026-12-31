"""Chat control commands — the kill switch from inside the conversation.

``/pause [分钟] [原因]``, ``/stop`` (pause *and* abort the running turn), ``/pause off`` /
``/unpause``, ``/status``, ``/restart`` (deferred restart after the reply is delivered).  Pure parsing +
a small dispatcher so the gateway hook stays thin and the behaviour is unit-testable
without octop-gateway.

The commands are answered *before* the session lock (like ``/approve``), so they work
while a turn is running — that is the whole point of ``/stop``.  Anything that does not
start with one of the words below is not a control command and falls through to the
approval / steering / turn path.
"""

from __future__ import annotations

from dataclasses import dataclass

from ..core import switch

PAUSE_WORDS = ("/pause", "/暂停")
STOP_WORDS = ("/stop", "/停止")
RESUME_WORDS = ("/unpause", "/恢复")
STATUS_WORDS = ("/status", "/状态")
RESTART_WORDS = ("/restart", "/重启")

ALL_WORDS = PAUSE_WORDS + STOP_WORDS + RESUME_WORDS + STATUS_WORDS + RESTART_WORDS


@dataclass
class ControlCommand:
    """A parsed control command: ``name`` is ``pause`` / ``stop`` / ``resume`` / ``status``."""

    name: str
    minutes: float | None = None
    reason: str = ""


def _first_token(text: str) -> tuple[str, str]:
    cleaned = str(text or "").strip()
    if not cleaned:
        return "", ""
    head, _, rest = cleaned.partition(" ")
    return head.strip().lower(), rest.strip()


def parse_command(text: str) -> ControlCommand | None:
    """Parse a control command; ``None`` when the text is an ordinary message."""
    head, rest = _first_token(text)
    if head in STATUS_WORDS:
        return ControlCommand("status")
    if head in RESTART_WORDS:
        return ControlCommand("restart", reason=rest or "用户请求重启（/restart）")
    if head in RESUME_WORDS:
        return ControlCommand("resume")
    if head in STOP_WORDS:
        return ControlCommand("stop", reason=rest or "紧急停止（/stop）")
    if head in PAUSE_WORDS:
        if rest.strip().lower() in ("off", "0", "resume", "关", "解除", "恢复"):
            return ControlCommand("resume")
        minutes: float | None = None
        reason = rest
        if rest:
            maybe, _, tail = rest.partition(" ")
            unit = maybe
            for suffix in ("分钟", "min", "m"):
                if unit.endswith(suffix):
                    unit = unit[: -len(suffix)]
                    break
            try:
                value = float(unit.strip())
            except ValueError:
                value = None
            if value is not None and value >= 0:
                minutes = value or None
                reason = tail.strip()
        return ControlCommand("pause", minutes=minutes, reason=reason or "手动暂停（/pause）")
    return None


def is_control_command(text: str) -> bool:
    return parse_command(text) is not None


def run_command(cmd: ControlCommand, engine: object | None = None) -> str:
    """Execute a parsed command and return the reply text for the chat."""
    if cmd.name == "status":
        return switch.status_text()

    if cmd.name == "restart":
        if engine is not None and hasattr(engine, "any_active"):
            try:
                busy = bool(engine.any_active())  # type: ignore[attr-defined]
            except Exception:  # noqa: BLE001
                busy = False
            if busy:
                return "⏳ 还有回合在运行，先等它结束或发 /stop 中止，再发 /restart。"
        from ..infra import restart

        return restart.request_restart(cmd.reason)

    if cmd.name == "resume":
        was_paused = switch.resume(by="chat")
        return "▶ 已恢复，可以继续发消息了。" if was_paused else "本来就没有暂停，无需恢复。"

    if cmd.name == "pause":
        st = switch.pause(reason=cmd.reason, minutes=cmd.minutes, by="chat")
        tail = "暂停期间：聊天消息不执行、定时任务跳过、A2A 任务拒绝。发送 /pause off 或 /unpause 恢复。"
        if not st.until:
            tail += "（正在跑的回合会继续跑完；要立刻中止用 /stop）"
        return f"{switch.describe(st)}\n{tail}"

    if cmd.name == "stop":
        st = switch.pause(reason=cmd.reason, minutes=None, by="chat")
        aborted = 0
        if engine is not None and hasattr(engine, "abort"):
            try:
                aborted = int(engine.abort(None, cmd.reason) or 0)  # type: ignore[attr-defined]
            except Exception:  # noqa: BLE001  (pausing already succeeded; abort is best effort)
                aborted = 0
        lines = [f"⏹ 已紧急停止：{switch.describe(st)}"]
        if aborted:
            lines.append(
                f"已要求 {aborted} 个正在运行的回合在下一个模型/工具调用边界停下（当前工具若很长，会等它返回）。"
            )
        else:
            lines.append("当前没有正在运行的回合。")
        lines.append("暂停期间不会执行任何消息、定时任务或 A2A 任务；发送 /pause off 或 /unpause 恢复。")
        return "\n".join(lines)

    return "（未知的控制命令）"


__all__ = [
    "ControlCommand",
    "parse_command",
    "is_control_command",
    "run_command",
    "PAUSE_WORDS",
    "STOP_WORDS",
    "RESUME_WORDS",
    "STATUS_WORDS",
    "RESTART_WORDS",
]
