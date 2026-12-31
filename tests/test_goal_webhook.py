"""/goal persistent goals, /loop cron reuse, and the HTTP webhook trigger."""

from __future__ import annotations

import asyncio
import stat
import time
from pathlib import Path

import httpx
import pytest
from langchain_core.messages import AIMessage, HumanMessage

from agent3.channels import chatops
from agent3.channels.webhook import (
    MAX_BODY_BYTES,
    WebhookServer,
    ensure_token,
    is_loopback,
)
from agent3.core import switch
from agent3.core.turn_engine import TurnEngine


def test_goal_store_persist_and_injection(tmp_path: Path) -> None:
    eng = TurnEngine(model="m", output_dir=tmp_path / "runs")
    key = "s:goal"
    assert eng.goal_for(key) is None and eng.goal_context(key) is None
    goal = eng.set_goal(key, "  ship the P2 release  ")
    assert goal["text"] == "ship the P2 release" and goal["turns"] == 0
    path = eng._goal_path(key)  # noqa: SLF001
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    with pytest.raises(ValueError, match="empty"):
        eng.set_goal(key, "   ")
    with pytest.raises(ValueError, match="too long"):
        eng.set_goal(key, "x" * 2001)

    # persisted across a fresh engine instance (restart)
    eng2 = TurnEngine(model="m", output_dir=tmp_path / "runs")
    assert eng2.goal_for(key)["text"] == "ship the P2 release"
    ctx1 = eng2.goal_context(key)
    assert "[当前目标] ship the P2 release" in ctx1 and "已持续 1 轮" in ctx1
    ctx2 = eng2.goal_context(key)
    assert "已持续 2 轮" in ctx2
    # replacing keeps created_at, resets turns
    replaced = eng2.set_goal(key, "new goal")
    assert replaced["text"] == "new goal" and replaced["turns"] == 0
    assert replaced["created_at"] == goal["created_at"]
    cleared = eng2.clear_goal(key)
    assert cleared and cleared["text"] == "new goal" and eng2.goal_for(key) is None
    assert eng2.clear_goal(key) is None


def test_goal_injected_into_turn_prompt(tmp_path: Path) -> None:
    captured: list[list] = []

    class FakeAgent:
        def invoke(self, payload, config=None):  # noqa: ANN001, ARG002
            captured.append(list(payload["messages"]))
            return {
                "messages": [
                    *payload["messages"],
                    AIMessage(
                        content="ANSWER",
                        usage_metadata={"input_tokens": 3, "output_tokens": 2, "total_tokens": 5},
                    ),
                ]
            }

    class FakeSub:
        last_budget = None
        last_guard = None

        def build(self, ws, memory_context=None, extra_tools=None):  # noqa: ANN001, ARG002
            return FakeAgent()

    eng = TurnEngine(
        model="m",
        output_dir=tmp_path / "runs",
        self_dir=tmp_path / "self",
        security="off",
        substrate_factory=lambda key: FakeSub(),
    )
    (tmp_path / "self").mkdir()
    (tmp_path / "self" / "systemprompt.md").write_text("P", encoding="utf-8")
    eng.set_goal("s:1", "finish the report")
    assert eng.run_turn("s:1", "status?") == "ANSWER"
    last = captured[0][-1]
    assert isinstance(last, dict) or isinstance(last, HumanMessage)
    content = last["content"] if isinstance(last, dict) else last.content
    assert "[当前目标] finish the report" in content
    assert "已持续 1 轮" in content
    assert content.endswith("status?")
    assert eng.run_turn("s:1", "again") == "ANSWER"
    last2 = captured[1][-1]
    content2 = last2["content"] if isinstance(last2, dict) else last2.content
    assert "已持续 2 轮" in content2
    # without a goal the prompt is unchanged
    eng.clear_goal("s:1")
    eng.run_turn("s:1", "plain")
    last3 = captured[2][-1]
    content3 = last3["content"] if isinstance(last3, dict) else last3.content
    assert "[当前目标]" not in content3 and content3 == "plain"


def test_chatops_goal_parse_and_replies(tmp_path: Path) -> None:
    assert chatops.parse_chat_op("/goal") == chatops.ChatOp("goal", "")
    assert chatops.parse_chat_op("/goal finish it") == chatops.ChatOp("goal", "finish it")
    assert chatops.parse_chat_op("/目标 完成任务") == chatops.ChatOp("goal", "完成任务")
    eng = TurnEngine(model="m", output_dir=tmp_path / "runs")
    key = "s:g"
    reply = chatops.run_chat_op(chatops.ChatOp("goal", ""), eng, key)
    assert "当前没有目标" in reply and "/goal <目标描述>" in reply
    reply = chatops.run_chat_op(chatops.ChatOp("goal", "写测试"), eng, key)
    assert "已记录持久目标" in reply and "写测试" in reply
    shown = chatops.run_chat_op(chatops.ChatOp("goal"), eng, key)
    assert "当前目标" in shown and "写测试" in shown and "第 0 轮" in shown
    updated = chatops.run_chat_op(chatops.ChatOp("goal", "写更多测试"), eng, key)
    assert "已更新持久目标" in updated
    cleared = chatops.run_chat_op(chatops.ChatOp("goal", "clear"), eng, key)
    assert "已清除目标" in cleared and "写更多测试" in cleared
    assert "当前没有目标" in chatops.run_chat_op(chatops.ChatOp("goal", "done"), eng, key)
    too_long = chatops.run_chat_op(chatops.ChatOp("goal", "x" * 2001), eng, key)
    assert "目标未设置" in too_long


def test_parse_loop_arg_and_chatops(tmp_path: Path) -> None:
    assert chatops.parse_loop_arg("every 30m | 汇报进度") == ("every 30m", "汇报进度")
    assert chatops.parse_loop_arg("daily 09:00 每日总结") == ("daily 09:00", "每日总结")
    assert chatops.parse_loop_arg("0 9 * * 1-5 weekly") == ("0 9 * * 1-5", "weekly")
    assert chatops.parse_loop_arg("once 2026-12-31 09:00 year end") == (
        "once 2026-12-31 09:00", "year end"
    )
    with pytest.raises(ValueError):
        chatops.parse_loop_arg("every 2h |")
    with pytest.raises(ValueError):
        chatops.parse_loop_arg("nonsense")
    with pytest.raises(ValueError):
        chatops.parse_loop_arg("")

    key = "qq-main:u1"
    assert chatops.parse_chat_op("/loop every 30m | hi") == chatops.ChatOp(
        "loop", "every 30m | hi"
    )
    eng = TurnEngine(model="m", output_dir=tmp_path / "runs")
    # no context → clear error, no exception
    err = chatops.run_chat_op(chatops.ChatOp("loop", "every 30m | x"), eng, key)
    assert "需要在网关聊天中使用" in err
    usage = chatops.run_chat_op(chatops.ChatOp("loop", ""), eng, key)
    assert "用法" in usage
    from agent3.tools.cron import CronStore

    store = CronStore(tmp_path / "cron.json")
    ctx = {"cron_store": store, "channel_id": "qq-main", "subject": {"subject_id": "u1", "chat_type": "direct"}}
    ok = chatops.run_chat_op(chatops.ChatOp("loop", "every 30m | 汇报进度"), eng, key, ctx)
    assert "已创建循环任务" in ok and "every 30m" in ok
    jobs = store.list()
    assert len(jobs) == 1
    job = jobs[0]
    assert job.schedule == "every 30m" and job.prompt == "汇报进度"
    assert job.session_key == key and job.channel_id == "qq-main"
    assert job.subject == ctx["subject"]
    # gateway pre-lock path wires the cron store + message subject
    from octop_gateway.models import ChannelSubject, InboundMessage, TextContent

    from agent3.channels.gateway import Agent3Processor

    p = Agent3Processor(model="m", output_dir=tmp_path / "gw", cron_store=CronStore(tmp_path / "cron2.json"), security="off")
    msg = InboundMessage(
        channel_id="qq-main",
        channel_type="fake",
        channel_subject=ChannelSubject(subject_id="u1", chat_type="direct"),
        content=[TextContent(text="/loop every 2h | 检查进度")],
    )

    class Ch:
        def __init__(self):
            self.sent = []

        async def push_text(self, subject, text):  # noqa: ANN001
            self.sent.append(text)

    ch = Ch()
    assert asyncio.run(p.handle_pre_lock_inbound(ch, msg)) is True
    assert "已创建循环任务" in ch.sent[-1]
    assert len(p.cron_store.list()) == 1
    assert p.cron_store.list()[0].channel_id == "qq-main"


def test_webhook_server_auth_validation_and_run(tmp_path: Path, monkeypatch) -> None:
    calls: list[tuple[str, str]] = []

    class FakeProcessor:
        def _run_turn(self, key: str, text: str) -> str:
            calls.append((key, text))
            if text == "boom":
                raise RuntimeError("turn exploded")
            return f"reply:{text}"

    server = WebhookServer(
        FakeProcessor(),
        host="127.0.0.1",
        port=0,
        token_file=tmp_path / "webhook_token",
        default_session="webhook:default",
    ).start()
    try:
        token_file = tmp_path / "webhook_token"
        assert token_file.is_file() and stat.S_IMODE(token_file.stat().st_mode) == 0o600
        token = token_file.read_text(encoding="utf-8").strip()
        assert token and token == server.token
        base = f"http://127.0.0.1:{server.port}"
        with httpx.Client(timeout=10) as c:
            r = c.get(f"{base}/webhook")
            assert r.status_code == 404
            r = c.post(f"{base}/webhook", json={"prompt": "hi", "session": "s:1"})
            assert r.status_code == 401 and calls == []
            r = c.post(
                f"{base}/webhook",
                json={"prompt": "hi", "session": "s:1"},
                headers={"Authorization": "Bearer wrong"},
            )
            assert r.status_code == 401 and calls == []
            r = c.post(
                f"{base}/webhook",
                json={"session": "s:1"},
                headers={"Authorization": f"Bearer {token}"},
            )
            assert r.status_code == 400 and "missing prompt" in r.json()["error"]
            r = c.post(
                f"{base}/webhook",
                content=b"{bad json",
                headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
            )
            assert r.status_code == 400
            r = c.post(
                f"{base}/webhook",
                json={"prompt": "x" * 20001},
                headers={"Authorization": f"Bearer {token}"},
            )
            assert r.status_code == 400 and "too long" in r.json()["error"]
            r = c.post(
                f"{base}/webhook",
                json={"prompt": "hello"},
                headers={"X-Webhook-Token": token},
            )
            assert r.status_code == 200 and r.json() == {
                "ok": True,
                "session": "webhook:default",
                "answer": "reply:hello",
                "elapsed_s": r.json()["elapsed_s"],
            }
            assert calls[-1] == ("webhook:default", "hello")
            r = c.post(
                f"{base}/webhook",
                json={"prompt": "hello", "session": "s:2"},
                headers={"Authorization": f"Bearer {token}"},
            )
            assert r.status_code == 200 and calls[-1] == ("s:2", "hello")
            # turn failure → 500 without leaking internals
            r = c.post(
                f"{base}/webhook",
                json={"prompt": "boom", "session": "s:2"},
                headers={"Authorization": f"Bearer {token}"},
            )
            assert r.status_code == 500 and r.json()["error"] == "turn failed (RuntimeError)"
            # oversized body → 413
            r = c.post(
                f"{base}/webhook",
                content=b"x" * (MAX_BODY_BYTES + 1),
                headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
            )
            assert r.status_code == 413
            # missing session (no default configured) → 400
            server.default_session = ""
            r = c.post(
                f"{base}/webhook",
                json={"prompt": "hi"},
                headers={"Authorization": f"Bearer {token}"},
            )
            assert r.status_code == 400 and "missing session" in r.json()["error"]
            server.default_session = "webhook:default"
            # wait=false → 202 and background run
            n = len(calls)
            r = c.post(
                f"{base}/webhook",
                json={"prompt": "later", "session": "s:bg", "wait": False},
                headers={"Authorization": f"Bearer {token}"},
            )
            assert r.status_code == 202 and r.json()["accepted"] is True
            deadline = time.time() + 5
            while len(calls) <= n and time.time() < deadline:
                time.sleep(0.02)
            assert calls[-1] == ("s:bg", "later")
            # paused switch blocks with 503 and does not run
            switch.pause(reason="test pause", by="test")
            n2 = len(calls)
            r = c.post(
                f"{base}/webhook",
                json={"prompt": "hi", "session": "s:1"},
                headers={"Authorization": f"Bearer {token}"},
            )
            assert r.status_code == 503 and r.json()["error"] == "paused"
            assert len(calls) == n2
            switch.resume(by="test")
    finally:
        server.stop()


def test_webhook_token_resolution(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.delenv("AGENT3_WEBHOOK_TOKEN", raising=False)
    monkeypatch.delenv("AGENT3_WEBHOOK_TOKEN_FILE", raising=False)
    assert is_loopback("127.0.0.1") and is_loopback("localhost") and not is_loopback("0.0.0.0")
    t1, p1 = ensure_token("", tmp_path / "tok1")
    assert p1.is_file() and stat.S_IMODE(p1.stat().st_mode) == 0o600
    t2, _ = ensure_token("", tmp_path / "tok1")
    assert t1 == t2  # stable across restarts
    t3, _ = ensure_token("explicit-secret", tmp_path / "tok2")
    assert t3 == "explicit-secret" and not (tmp_path / "tok2").exists()
    monkeypatch.setenv("AGENT3_WEBHOOK_TOKEN", "env-secret")
    t4, _ = ensure_token("", tmp_path / "tok3")
    assert t4 == "env-secret"
    monkeypatch.setenv("AGENT3_WEBHOOK_TOKEN_FILE", str(tmp_path / "envtok"))
    t5, p5 = ensure_token("")
    assert p5 == tmp_path / "envtok" and t5


def test_gateway_cli_webhook_flags(tmp_path: Path, monkeypatch) -> None:
    from agent3 import cli
    from agent3.channels import gateway as gw

    seen: dict = {}

    async def fake_run_gateway(cfg, processor, *, a2a=None, webhook=None):  # noqa: ANN001, ANN202
        seen.update(cfg=cfg, a2a=a2a, webhook=webhook)

    monkeypatch.setattr(gw, "run_gateway", fake_run_gateway)
    cfg_file = tmp_path / "gw.yaml"
    cfg_file.write_text("channels:\n  - type: qq\n    id: qq-main\n", encoding="utf-8")
    argv = [
        "gateway",
        "--config",
        str(cfg_file),
        "--output",
        str(tmp_path / "out"),
        "--webhook-port",
        "9920",
        "--webhook-host",
        "127.0.0.1",
        "--webhook-token-file",
        str(tmp_path / "tok"),
        "--webhook-session",
        "webhook:default",
        "--model",
        "m",
        "--security",
        "system",
    ]
    assert cli.main(argv) == 0
    assert seen["webhook"] == {
        "host": "127.0.0.1",
        "port": 9920,
        "token_file": tmp_path / "tok",
        "default_session": "webhook:default",
    }
    assert seen["a2a"] is None
