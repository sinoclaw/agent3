"""Extra P0 chat commands: help/version/context/title/save/memory/approvals/undo/queue/steer/retry/btw."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from types import SimpleNamespace

import pytest
from langchain_core.messages import AIMessage, HumanMessage

from agent3.channels import chatops
from agent3.channels.gateway import Agent3Processor
from agent3.core import switch
from agent3.core.turn_engine import TurnEngine


def _eng(tmp_path: Path) -> TurnEngine:
    return TurnEngine(model="m", output_dir=tmp_path / "runs")


def test_parse_extra_commands() -> None:
    assert chatops.parse_chat_op("/help") == chatops.ChatOp("help", "")
    assert chatops.parse_chat_op("/帮助") == chatops.ChatOp("help", "")
    assert chatops.parse_chat_op("/version") == chatops.ChatOp("version")
    assert chatops.parse_chat_op("/v") == chatops.ChatOp("version")
    assert chatops.parse_chat_op("/context") == chatops.ChatOp("context")
    assert chatops.parse_chat_op("/ctx") == chatops.ChatOp("context")
    assert chatops.parse_chat_op("/title release") == chatops.ChatOp("title", "release")
    assert chatops.parse_chat_op("/save json out") == chatops.ChatOp("save", "json out")
    assert chatops.parse_chat_op("/memory 上次") == chatops.ChatOp("memory", "上次")
    assert chatops.parse_chat_op("/approvals") == chatops.ChatOp("approvals", "")
    assert chatops.parse_chat_op("/undo 2") == chatops.ChatOp("undo", "2")
    assert chatops.parse_chat_op("/retry") == chatops.ChatOp("retry")
    assert chatops.parse_chat_op("/queue do it") == chatops.ChatOp("queue", "do it")
    assert chatops.parse_chat_op("/steer fix it") == chatops.ChatOp("steer", "fix it")
    assert chatops.parse_chat_op("/btw why?") == chatops.ChatOp("btw", "why?")
    assert chatops.parse_chat_op("/compress") == chatops.ChatOp("compact")
    assert chatops.parse_chat_op("/retry now") is None


def test_help_version_context_title_save_approvals(tmp_path: Path) -> None:
    eng = _eng(tmp_path)
    key = "s:1"
    eng.histories[key] = [HumanMessage(content="hello"), AIMessage(content="world")]
    help_text = chatops.run_chat_op(chatops.ChatOp("help", ""), eng, key)
    assert "/context" in help_text and "/undo" in help_text and "/restart" in help_text
    assert "没有匹配" in chatops.run_chat_op(chatops.ChatOp("help", "zzz"), eng, key)
    ver = chatops.run_chat_op(chatops.ChatOp("version"), eng, key)
    assert "agent³ v" in ver

    ctx = chatops.run_chat_op(chatops.ChatOp("context"), eng, key)
    assert "上下文占用" in ctx and "消息 2 条" in ctx and "阈值" in ctx

    assert "没有标题" in chatops.run_chat_op(chatops.ChatOp("title", ""), eng, key)
    assert "release" in chatops.run_chat_op(chatops.ChatOp("title", "release"), eng, key)
    assert eng.get_title(key) == "release"
    assert "release" in chatops.run_chat_op(chatops.ChatOp("title", ""), eng, key)
    assert "过长" in chatops.run_chat_op(chatops.ChatOp("title", "x" * 81), eng, key)
    assert "已清除" in chatops.run_chat_op(chatops.ChatOp("title", "clear"), eng, key)
    assert eng.get_title(key) == ""

    out = chatops.run_chat_op(chatops.ChatOp("save", ""), eng, key)
    assert "已导出" in out and ".md" in out
    out2 = chatops.run_chat_op(chatops.ChatOp("save", "json dump1"), eng, key)
    assert "dump1.json" in out2
    p = eng.session_dir(key) / "exports" / "dump1.json"
    data = json.loads(p.read_text(encoding="utf-8"))
    assert data["session"] == key and len(data["messages"]) == 2
    bad = chatops.run_chat_op(chatops.ChatOp("save", "json ../evil"), eng, key)
    assert "失败" in bad

    ap = chatops.run_chat_op(
        chatops.ChatOp("approvals"),
        eng,
        key,
        {"security": "system", "auto_approve_tools": ["execute", "write_file"]},
    )
    assert "system" in ap and "`execute`" in ap and "/approve" in ap


def test_memory_command(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    eng = _eng(tmp_path)
    key = "s:mem"
    assert "未启用" in chatops.run_chat_op(chatops.ChatOp("memory", ""), eng, key)
    assert "未启用" in chatops.run_chat_op(chatops.ChatOp("memory", "q"), eng, key)
    eng.memory_bank = "bank1"
    assert "bank1" in chatops.run_chat_op(chatops.ChatOp("memory", ""), eng, key)
    monkeypatch.setattr(
        "agent3.tools.memory.recall_text", lambda q, bank_id=None: f"recalled:{q}:{bank_id}"
    )
    assert chatops.run_chat_op(chatops.ChatOp("memory", "你好"), eng, key) == "recalled:你好:bank1"


def test_undo_retry_draft_and_export_roundtrip(tmp_path: Path) -> None:
    eng = _eng(tmp_path)
    key = "s:undo"
    eng.histories[key] = [
        HumanMessage(content="q1"),
        AIMessage(content="a1"),
        HumanMessage(content="q2"),
        AIMessage(content="a2"),
    ]
    eng._turns[key] = 2
    res = eng.undo_last(key, 1)
    assert res["undone"] == 1 and res["removed"] == 2 and res["last_user"] == "q2"
    assert len(eng.histories[key]) == 2
    assert eng.consume_retry_text(key) == "q2"
    assert eng.consume_retry_text(key) == "q1"
    reply = chatops.run_chat_op(chatops.ChatOp("undo", ""), eng, key)
    assert "已撤销最近 1 轮" in reply and "q1" in reply
    assert "没有可撤销" in chatops.run_chat_op(chatops.ChatOp("undo", ""), eng, key)
    assert "范围" in chatops.run_chat_op(chatops.ChatOp("undo", "99"), eng, key)
    assert "用法" in chatops.run_chat_op(chatops.ChatOp("undo", "abc"), eng, key)


def test_queue_and_steer_replies(tmp_path: Path) -> None:
    eng = _eng(tmp_path)
    key = "s:q"
    assert "直接发送" in chatops.run_chat_op(chatops.ChatOp("queue", "later"), eng, key)
    eng._active_turns.add(key)
    out = chatops.run_chat_op(chatops.ChatOp("queue", "follow up"), eng, key)
    assert "已排队（第 1 位）" in out and eng.queue_list(key) == ["follow up"]
    assert "follow up" in chatops.run_chat_op(chatops.ChatOp("queue", ""), eng, key)
    out_steer = chatops.run_chat_op(chatops.ChatOp("steer", "use b"), eng, key)
    assert "中途修正" in out_steer
    assert eng.steering_for(key).pending_count() == 1
    assert "已清空排队" in chatops.run_chat_op(chatops.ChatOp("queue", "clear"), eng, key)
    eng._active_turns.discard(key)
    assert "直接发送" in chatops.run_chat_op(chatops.ChatOp("steer", "x"), eng, key)


def test_side_question_does_not_touch_history(tmp_path: Path) -> None:
    class FakeModel:
        def invoke(self, messages):
            return SimpleNamespace(
                content="SIDE ANSWER",
                usage_metadata={"input_tokens": 9, "output_tokens": 4},
            )

    eng = _eng(tmp_path)
    key = "s:btw"
    eng.histories[key] = [HumanMessage(content="chat"), AIMessage(content="reply")]
    eng._bare_models["m"] = FakeModel()
    assert eng.side_question(key, "what?") == "SIDE ANSWER"
    assert len(eng.histories[key]) == 2
    assert eng.session_usage(key)["total_tokens"] == 13


def _msg(text: str):
    from octop_gateway.models import ChannelSubject, InboundMessage, TextContent

    return InboundMessage(
        channel_id="qq-main",
        channel_type="qq",
        channel_subject=ChannelSubject(subject_id="u1", chat_type="direct"),
        content=[TextContent(text=text)],
    )


class _Chan:
    def __init__(self) -> None:
        self.sent: list[str] = []

    async def push_text(self, target, text):
        self.sent.append(text)


def test_gateway_prelock_queue_btw_and_retry(tmp_path: Path, monkeypatch) -> None:
    switch.resume(by="test")
    proc = Agent3Processor(model="m", output_dir=tmp_path, security="off")
    key = proc.session_key(_msg("x"))
    ch = _Chan()

    # /queue while busy is claimed pre-lock and queued
    proc.engine._active_turns.add(key)
    handled = asyncio.run(proc.handle_pre_lock_inbound(ch, _msg("/queue next step")))
    assert handled and proc.engine.queue_list(key) == ["next step"]
    assert "已排队" in ch.sent[-1]
    # /retry while busy is refused pre-lock (never becomes steering text)
    ch2 = _Chan()
    handled = asyncio.run(proc.handle_pre_lock_inbound(ch2, _msg("/retry")))
    assert handled and "等它结束" in ch2.sent[-1]
    assert proc.engine.steering_for(key).pending_count() == 0
    proc.engine._active_turns.discard(key)

    # /btw calls side_question asynchronously and does not run a turn
    monkeypatch.setattr(proc.engine, "side_question", lambda k, q: f"side:{q}")
    ch3 = _Chan()
    handled = asyncio.run(proc.handle_pre_lock_inbound(ch3, _msg("/btw quick q")))
    assert handled and ch3.sent[-1] == "side:quick q"


def test_gateway_retry_rewrites_text_and_queue_drains(tmp_path: Path, monkeypatch) -> None:
    switch.resume(by="test")
    proc = Agent3Processor(model="m", output_dir=tmp_path, security="off")
    key = proc.session_key(_msg("x"))
    proc.engine.histories[key] = [
        HumanMessage(content="original ask"),
        AIMessage(content="old reply"),
    ]
    prompts: list[str] = []

    async def fake_turn(message, k, text):
        prompts.append(text)
        return f"ans:{text}"

    monkeypatch.setattr(proc, "_run_turn_with_heartbeat", fake_turn)
    proc.engine.queue_add(key, "queued ask")

    async def collect(text: str) -> list[str]:
        out: list[str] = []
        async for ev in proc(_msg(text)):
            for part in getattr(ev, "content", []) or []:
                txt = str(getattr(part, "text", "") or "")
                if txt:
                    out.append(txt)
        return out

    got = asyncio.run(collect("/retry"))
    assert prompts == ["original ask", "queued ask"]
    assert any("ans:original ask" in t for t in got) and any("ans:queued ask" in t for t in got)


def test_refine_agents_and_pause_off(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from agent3.channels import control as ctl

    assert chatops.parse_chat_op("/refine") == chatops.ChatOp("refine")
    assert chatops.parse_chat_op("/提炼") == chatops.ChatOp("refine")
    assert chatops.parse_chat_op("/agents") == chatops.ChatOp("agents")
    assert chatops.parse_chat_op("/tasks") == chatops.ChatOp("agents")
    assert ctl.parse_command("/pause off").name == "resume"
    assert ctl.parse_command("/暂停 关").name == "resume"
    assert ctl.parse_command("/pause 10 维护").name == "pause"

    eng = _eng(tmp_path)
    key = "s:agents"
    fake_job = SimpleNamespace(id="loop-1", schedule="every 1h", prompt="check status")
    ctx = {
        "cron_store": SimpleNamespace(list=lambda: [fake_job]),
        "pending_approvals": ["s:other"],
        "pending_clarifies": [],
    }
    eng._active_turns.add("s:running")
    reply = chatops.run_chat_op(chatops.ChatOp("agents"), eng, key, ctx)
    assert "s:running" in reply and "loop-1" in reply and "every 1h" in reply and "s:other" in reply
    eng._active_turns.discard("s:running")

    # /refine runs the review module; fake model creates a skill
    eng.histories[key] = [HumanMessage(content="do x"), AIMessage(content="did x")]
    eng._bare_models["m"] = type(
        "M",
        (),
        {
            "invoke": lambda self, msgs: SimpleNamespace(
                content=json.dumps(
                    {
                        "actions": [
                            {
                                "op": "create",
                                "name": "refined-skill",
                                "content": "---\nname: refined-skill\ndescription: Learned from refine\n---\n# R\n",
                            }
                        ]
                    }
                ),
                usage_metadata={"input_tokens": 15, "output_tokens": 8},
            )
        },
    )()
    monkeypatch.setattr("agent3.core.turn_engine.user_skills_dir", lambda: tmp_path / "home_skills")
    outcome = eng.refine_now(key)
    assert outcome.notice == "💾 Self-improvement review: Skill 'refined-skill' created"
    assert (eng.workspace_for(key) / "skills" / "refined-skill" / "SKILL.md").is_file()
    assert eng.session_usage(key)["total_tokens"] == 23
    assert "refined-skill" in (eng.session_dir(key) / "self_review.jsonl").read_text()

    empty = _eng(tmp_path / "empty")
    with pytest.raises(ValueError, match="没有对话"):
        empty.refine_now("s:none")


def test_gateway_refine_reply(tmp_path: Path, monkeypatch) -> None:
    switch.resume(by="test")
    proc = Agent3Processor(model="m", output_dir=tmp_path, security="off")
    monkeypatch.setattr(
        proc.engine,
        "refine_now",
        lambda key: SimpleNamespace(
            notice="💾 Self-improvement review: Skill 'x' patched",
            error="",
            prompt_tokens=10,
            completion_tokens=4,
        ),
    )
    ch = _Chan()
    handled = asyncio.run(proc.handle_pre_lock_inbound(ch, _msg("/refine")))
    assert handled and "Skill 'x' patched" in ch.sent[-1] and "入 10 / 出 4" in ch.sent[-1]


def test_learn_and_plan_commands(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    assert chatops.parse_chat_op("/learn 写周报") == chatops.ChatOp("learn", "写周报")
    assert chatops.parse_chat_op("/plan 重构缓存") == chatops.ChatOp("plan", "重构缓存")
    eng = _eng(tmp_path)
    key = "s:learn"
    assert "用法" in chatops.run_chat_op(chatops.ChatOp("learn", ""), eng, key)
    assert "用法" in chatops.run_chat_op(chatops.ChatOp("plan", "  "), eng, key)

    eng.histories[key] = [HumanMessage(content="ctx"), AIMessage(content="ok")]
    eng._bare_models["m"] = type(
        "LearnModel",
        (),
        {
            "invoke": lambda self, msgs: SimpleNamespace(
                content=json.dumps(
                    {
                        "actions": [
                            {
                                "op": "create",
                                "name": "weekly-report",
                                "content": "---\nname: weekly-report\ndescription: Write weekly reports\n---\n# Steps\n",
                            }
                        ]
                    }
                ),
                usage_metadata={"input_tokens": 12, "output_tokens": 6},
            )
        },
    )()
    monkeypatch.setattr("agent3.core.turn_engine.user_skills_dir", lambda: tmp_path / "home_skills")
    outcome = eng.learn_skill(key, "写周报的方法")
    assert outcome.notice == "💾 Self-improvement review: Skill 'weekly-report' created"
    assert (eng.workspace_for(key) / "skills" / "weekly-report" / "SKILL.md").is_file()
    assert eng.session_usage(key)["total_tokens"] == 18
    log_text = (eng.session_dir(key) / "self_review.jsonl").read_text(encoding="utf-8")
    assert '"trigger": "learn"' in log_text

    class PlanModel:
        def invoke(self, msgs):
            return SimpleNamespace(
                content="# Plan\n1. step one\n2. verify",
                usage_metadata={"input_tokens": 20, "output_tokens": 9},
            )

    eng._bare_models["m"] = PlanModel()
    res = eng.plan_task(key, "do the thing")
    assert Path(res["path"]).is_file() and ".agent3/plans" in res["path"]
    assert "1. step one" in Path(res["path"]).read_text(encoding="utf-8")
    assert res["prompt_tokens"] == 20 and res["completion_tokens"] == 9


def test_gateway_learn_and_plan_replies(tmp_path: Path, monkeypatch) -> None:
    switch.resume(by="test")
    proc = Agent3Processor(model="m", output_dir=tmp_path, security="off")
    monkeypatch.setattr(
        proc.engine,
        "learn_skill",
        lambda key, arg: SimpleNamespace(
            notice="💾 Self-improvement review: Skill 'got-it' created",
            error="",
            prompt_tokens=5,
            completion_tokens=2,
        ),
    )
    ch = _Chan()
    handled = asyncio.run(proc.handle_pre_lock_inbound(ch, _msg("/learn do this")))
    assert handled and "got-it" in ch.sent[-1] and "入 5 / 出 2" in ch.sent[-1]

    fake_path = tmp_path / "plan.md"
    monkeypatch.setattr(
        proc.engine,
        "plan_task",
        lambda key, arg: {
            "path": str(fake_path),
            "plan": "# Plan\nstep",
            "prompt_tokens": 7,
            "completion_tokens": 3,
        },
    )
    ch2 = _Chan()
    handled = asyncio.run(proc.handle_pre_lock_inbound(ch2, _msg("/plan build it")))
    assert handled and "计划已保存" in ch2.sent[-1] and "# Plan" in ch2.sent[-1]


def test_busy_mode_command_and_gateway_queue(tmp_path: Path) -> None:
    assert chatops.parse_chat_op("/busy") == chatops.ChatOp("busy", "")
    assert chatops.parse_chat_op("/busy queue") == chatops.ChatOp("busy", "queue")
    eng = _eng(tmp_path)
    key = "s:busy"
    assert eng.busy_mode(key) == "steer"
    shown = chatops.run_chat_op(chatops.ChatOp("busy", ""), eng, key)
    assert "steer" in shown and "/busy queue" in shown
    assert "已设为 `queue`" in chatops.run_chat_op(chatops.ChatOp("busy", "queue"), eng, key)
    assert eng.busy_mode(key) == "queue"
    busy_file = eng.session_dir(key) / "busy.txt"
    assert busy_file.is_file() and oct(busy_file.stat().st_mode)[-3:] == "600"
    # persisted across engine instances
    assert _eng(tmp_path).busy_mode(key) == "queue"
    assert "已设为 `steer`" in chatops.run_chat_op(chatops.ChatOp("busy", "steer"), eng, key)
    assert "失败" in chatops.run_chat_op(chatops.ChatOp("busy", "nonsense"), eng, key)

    switch.resume(by="test")
    proc = Agent3Processor(model="m", output_dir=tmp_path / "gw", security="off")
    msg = _msg("plain while busy")
    k2 = proc.session_key(msg)
    proc.engine._active_turns.add(k2)
    proc.engine.set_busy_mode(k2, "queue")
    ch = _Chan()
    handled = asyncio.run(proc.handle_steering_inbound(ch, msg))
    assert handled and proc.engine.queue_list(k2) == ["plain while busy"]
    assert proc.engine.steering_for(k2).pending_count() == 0
    assert "已排队" in ch.sent[-1]
    # switching back to steer restores implicit steering
    proc.engine.set_busy_mode(k2, "steer")
    ch2 = _Chan()
    handled = asyncio.run(proc.handle_steering_inbound(ch2, _msg("correct it")))
    assert handled and proc.engine.steering_for(k2).pending_count() == 1
    proc.engine._active_turns.discard(k2)


def test_kanban_chat_command(tmp_path: Path) -> None:
    assert chatops.parse_chat_op("/kanban") == chatops.ChatOp("kanban", "")
    assert chatops.parse_chat_op("/kanban add do x") == chatops.ChatOp("kanban", "add do x")
    assert chatops.parse_chat_op("/看板 list") == chatops.ChatOp("kanban", "list")
    eng = _eng(tmp_path)
    key = "s:kb"
    empty = chatops.run_chat_op(chatops.ChatOp("kanban", ""), eng, key)
    assert "共 2 张" not in empty
    created = chatops.run_chat_op(
        chatops.ChatOp("kanban", "add 写周报 --priority high --tags work,weekly"), eng, key
    )
    assert "已新建 `k1`" in created and "写周报" in created
    created2 = chatops.run_chat_op(chatops.ChatOp("kanban", "add 修 bug"), eng, key)
    assert "`k2`" in created2
    listed = chatops.run_chat_op(chatops.ChatOp("kanban", "list"), eng, key)
    assert "共 2 张" in listed and "k1" in listed and "k2" in listed
    todo = chatops.run_chat_op(chatops.ChatOp("kanban", "list todo"), eng, key)
    assert "todo:2" in todo
    moved = chatops.run_chat_op(chatops.ChatOp("kanban", "move k1 doing"), eng, key)
    assert "已移动到 `doing`" in moved
    done = chatops.run_chat_op(chatops.ChatOp("kanban", "done k1"), eng, key)
    assert "已完成" in done
    commented = chatops.run_chat_op(chatops.ChatOp("kanban", "comment k1 记得附数据"), eng, key)
    assert "添加评论" in commented
    shown = chatops.run_chat_op(chatops.ChatOp("kanban", "show k1"), eng, key)
    assert "记得附数据" in shown and "priority" not in shown
    assert "#work" in chatops.run_chat_op(chatops.ChatOp("kanban", "list done"), eng, key)
    assert "未知" in chatops.run_chat_op(chatops.ChatOp("kanban", "bogus"), eng, key)
    assert "用法" in chatops.run_chat_op(chatops.ChatOp("kanban", "add"), eng, key)
    board = eng.workspace_for(key) / ".agent3" / "kanban.json"
    assert board.is_file() and oct(board.stat().st_mode)[-3:] == "600"


def test_footer_toggle_and_turn_appends_metadata(tmp_path: Path) -> None:
    assert chatops.parse_chat_op("/footer") == chatops.ChatOp("footer", "")
    assert chatops.parse_chat_op("/footer on") == chatops.ChatOp("footer", "on")
    assert chatops.parse_chat_op("/页脚 状态") == chatops.ChatOp("footer", "状态")
    line = chatops.format_runtime_footer(
        model="vendor/deepseek-flash",
        elapsed_s=2.34,
        prompt_tokens=1234,
        completion_tokens=56,
        cost_cny=0.0021,
        turns=7,
        tool_calls=2,
    )
    assert line.startswith("🧭 deepseek-flash · 2.3s · 1,234 in / 56 out · ¥0.0021")
    assert "turn 7" in line and "tools 2" in line

    eng = _eng(tmp_path)
    key = "s:foot"
    assert "关闭" in chatops.run_chat_op(chatops.ChatOp("footer", "status"), eng, key)
    assert "已开启" in chatops.run_chat_op(chatops.ChatOp("footer", ""), eng, key)
    assert eng.footer_enabled(key) is True
    f = eng.session_dir(key) / "footer.txt"
    assert f.is_file() and oct(f.stat().st_mode)[-3:] == "600"
    assert "开启" in chatops.run_chat_op(chatops.ChatOp("footer", "status"), eng, key)
    assert "已关闭" in chatops.run_chat_op(chatops.ChatOp("footer", "off"), eng, key)
    assert eng.footer_enabled(key) is False
    assert "用法" in chatops.run_chat_op(chatops.ChatOp("footer", "bogus"), eng, key)

    class FakeAgent:
        def invoke(self, payload, config=None):
            return {
                "messages": [
                    *payload["messages"],
                    AIMessage(
                        content="ANSWER",
                        usage_metadata={"input_tokens": 10, "output_tokens": 5, "total_tokens": 15},
                    ),
                ]
            }

    class FakeSub:
        last_budget = None
        last_guard = None

        def build(self, ws, memory_context=None, extra_tools=None):
            return FakeAgent()

    (tmp_path / "self").mkdir()
    (tmp_path / "self" / "systemprompt.md").write_text("P", encoding="utf-8")
    eng2 = TurnEngine(
        model="m",
        output_dir=tmp_path / "runs2",
        self_dir=tmp_path / "self",
        security="off",
        substrate_factory=lambda key: FakeSub(),
    )
    eng2._bare_models["m"] = object()
    eng2.set_footer(key, False)
    assert eng2.run_turn(key, "hi") == "ANSWER"
    eng2.set_footer(key, True)
    out = eng2.run_turn(key, "hi again")
    assert out.startswith("ANSWER\n\n🧭 m · ")
    assert "10 in / 5 out" in out and "¥" in out


def test_reload_skills_rebuilds_agent(tmp_path: Path) -> None:
    assert chatops.parse_chat_op("/reload skills") == chatops.ChatOp("reload", "skills")
    assert chatops.parse_chat_op("/重载 技能") == chatops.ChatOp("reload", "技能")
    eng = _eng(tmp_path)
    key = "s:reload"
    assert "用法" in chatops.run_chat_op(chatops.ChatOp("reload", ""), eng, key)
    assert "仅支持" in chatops.run_chat_op(chatops.ChatOp("reload", "mcp"), eng, key)

    class FakeAgent:
        def invoke(self, payload, config=None):
            return {
                "messages": [
                    *payload["messages"],
                    AIMessage(
                        content="OK",
                        usage_metadata={"input_tokens": 1, "output_tokens": 1, "total_tokens": 2},
                    ),
                ]
            }

    builds = []

    class FakeSub:
        last_budget = None
        last_guard = None

        def build(self, ws, memory_context=None, extra_tools=None):
            builds.append(ws)
            return FakeAgent()

    (tmp_path / "self").mkdir()
    (tmp_path / "self" / "systemprompt.md").write_text("P", encoding="utf-8")
    eng2 = TurnEngine(
        model="m",
        output_dir=tmp_path / "runs2",
        self_dir=tmp_path / "self",
        security="off",
        substrate_factory=lambda key: FakeSub(),
    )
    eng2._bare_models["m"] = object()
    assert eng2.run_turn(key, "one") == "OK"
    assert len(builds) == 1
    ws = eng2.workspace_for(key)
    skill_dir = ws / "skills" / "reload-demo"
    skill_dir.mkdir(parents=True)
    (skill_dir / "SKILL.md").write_text(
        "---\nname: reload-demo\ndescription: demo skill for reload\n---\n\n# Demo\n",
        encoding="utf-8",
    )
    out = chatops.run_chat_op(chatops.ChatOp("reload", "skills"), eng2, key)
    assert "技能已重载" in out and "reload-demo" in out and "已重建" in out
    assert eng2.run_turn(key, "two") == "OK"
    assert len(builds) == 2
    # no skills dir / fresh session is handled cleanly
    fresh = chatops.run_chat_op(chatops.ChatOp("reload", "skills"), eng2, "s:fresh")
    assert "技能已重载" in fresh


def test_bg_command_runs_separate_session_and_reports(tmp_path: Path, monkeypatch) -> None:
    assert chatops.parse_chat_op("/bg do something") == chatops.ChatOp("bg", "do something")
    assert chatops.parse_chat_op("/后台 做点事") == chatops.ChatOp("bg", "做点事")
    assert "用法" in chatops.run_chat_op(chatops.ChatOp("bg", ""), _eng(tmp_path), "s:x")

    switch.resume(by="test")
    proc = Agent3Processor(model="m", output_dir=tmp_path / "gw", security="off")
    ch = _Chan()
    calls = []

    def fake_run_turn(key: str, text: str) -> str:
        calls.append((key, text))
        return "BG ANSWER"

    monkeypatch.setattr(proc.engine, "run_turn", fake_run_turn)
    msg = _msg("/bg analyze the logs")

    async def run_bg():
        handled = await proc.handle_chatop_inbound(ch, msg)
        tasks = list(proc._bg_tasks.values())
        if tasks:
            await asyncio.gather(*tasks)
        return handled

    assert asyncio.run(run_bg()) is True
    origin = proc.session_key(msg)
    assert len(calls) == 1 and calls[0][0] == f"{origin}:bg-1"
    assert calls[0][1] == "analyze the logs"
    assert "已启动后台会话 `bg-1`" in ch.sent[0]
    assert "后台会话 `bg-1` 完成" in ch.sent[1] and "BG ANSWER" in ch.sent[1]
    assert origin not in proc.engine.histories  # current conversation untouched

    # concurrency cap: a running bg task blocks a new one
    ch2 = _Chan()

    async def run_capped():
        proc.max_bg_sessions = 1
        proc._bg_tasks["bg-busy"] = asyncio.ensure_future(asyncio.sleep(60))
        try:
            await proc.handle_chatop_inbound(ch2, _msg("/bg another"))
        finally:
            proc._bg_tasks.pop("bg-busy", None)

    asyncio.run(run_capped())
    assert "已达上限" in ch2.sent[0]

    # failure in bg turn is reported back as a notice, not swallowed
    ch3 = _Chan()
    proc.max_bg_sessions = 3

    def boom(key: str, text: str) -> str:
        raise RuntimeError("bg exploded")

    monkeypatch.setattr(proc.engine, "run_turn", boom)

    async def run_fail():
        await proc.handle_chatop_inbound(ch3, _msg("/bg fail please"))
        tasks = list(proc._bg_tasks.values())
        if tasks:
            await asyncio.gather(*tasks)

    asyncio.run(run_fail())
    assert "失败" in ch3.sent[1] and "RuntimeError" in ch3.sent[1]


def test_branch_save_list_use_delete(tmp_path: Path) -> None:
    assert chatops.parse_chat_op("/branch") == chatops.ChatOp("branch", "")
    assert chatops.parse_chat_op("/branch --here feat") == chatops.ChatOp("branch", "--here feat")
    assert chatops.parse_chat_op("/分支 list") == chatops.ChatOp("branch", "list")
    eng = _eng(tmp_path)
    key = "s:br"
    assert "为空" in chatops.run_chat_op(chatops.ChatOp("branch", ""), eng, key)

    eng.histories[key] = [HumanMessage(content="q1"), AIMessage(content="a1")]
    out = chatops.run_chat_op(chatops.ChatOp("branch", ""), eng, key)
    assert "已保存分支 `branch-1`" in out
    out2 = chatops.run_chat_op(chatops.ChatOp("branch", "feat-x"), eng, key)
    assert "`feat-x`" in out2
    assert "`feat-x`" in chatops.run_chat_op(chatops.ChatOp("branch", "list"), eng, key)
    assert "已保存分支 `here-1`" in chatops.run_chat_op(
        chatops.ChatOp("branch", "--here here-1"), eng, key
    )
    snap = eng.session_dir(key) / "branches" / "branch-1.json"
    assert snap.is_file() and oct(snap.stat().st_mode)[-3:] == "600"
    # invalid names / missing branches
    assert "失败" in chatops.run_chat_op(chatops.ChatOp("branch", "save ../x"), eng, key)
    assert "失败" in chatops.run_chat_op(chatops.ChatOp("branch", "use nope"), eng, key)
    assert "用法" in chatops.run_chat_op(chatops.ChatOp("branch", "use"), eng, key)

    # continue conversation then switch back to snapshot
    eng.histories[key] = [
        HumanMessage(content="q1"),
        AIMessage(content="a1"),
        HumanMessage(content="q2"),
        AIMessage(content="a2"),
    ]
    eng._turns[key] = 2
    switched = chatops.run_chat_op(chatops.ChatOp("branch", "use branch-1"), eng, key)
    assert "已切换到分支 `branch-1`" in switched
    assert [m.content for m in eng.histories[key]] == ["q1", "a1"]
    assert eng._turns[key] == 1
    persisted = eng.load_history(key)
    assert [str(getattr(m, "content", "")) for m in persisted] == ["q1", "a1"]
    assert (eng.session_dir(key) / "messages.archive.jsonl").is_file()

    # busy refuses switching but allows snapshotting
    eng._active_turns.add(key)
    assert "等" in chatops.run_chat_op(chatops.ChatOp("branch", "use feat-x"), eng, key)
    assert "已保存分支" in chatops.run_chat_op(chatops.ChatOp("branch", "busy-snap"), eng, key)
    eng._active_turns.discard(key)
    assert "已删除" in chatops.run_chat_op(chatops.ChatOp("branch", "delete feat-x"), eng, key)
    assert "feat-x" not in chatops.run_chat_op(chatops.ChatOp("branch", "list"), eng, key)


def test_review_command_independent_model_pass(tmp_path: Path, monkeypatch) -> None:
    from types import SimpleNamespace

    assert chatops.parse_chat_op("/review") == chatops.ChatOp("review", "")
    assert chatops.parse_chat_op("/review focus on tests") == chatops.ChatOp(
        "review", "focus on tests"
    )
    assert chatops.parse_chat_op("/审查 看边界") == chatops.ChatOp("review", "看边界")
    eng = _eng(tmp_path)
    key = "s:review"
    with pytest.raises(ValueError):
        eng.review_recent(key)

    seen = {}

    class FakeModel:
        def invoke(self, messages):
            seen["messages"] = messages
            return SimpleNamespace(
                content="FINDINGS: looks fine",
                usage_metadata={"input_tokens": 100, "output_tokens": 20},
            )

    eng._bare_models["m"] = FakeModel()
    eng.histories[key] = [
        HumanMessage(content="please fix the parser"),
        {"role": "tool", "content": "TOOL OUTPUT SHOULD BE SKIPPED"},
        AIMessage(content="fixed parser and ran tests"),
    ]
    res = eng.review_recent(key, "focus on regressions")
    assert res["text"] == "FINDINGS: looks fine"
    assert (res["prompt_tokens"], res["completion_tokens"]) == (100, 20)
    assert eng.session_usage(key)["total_tokens"] == 120
    prompt_text = "\n".join(str(getattr(m, "content", "")) for m in seen["messages"])
    assert "please fix the parser" in prompt_text and "fixed parser and ran tests" in prompt_text
    assert "focus on regressions" in prompt_text
    assert "TOOL OUTPUT SHOULD BE SKIPPED" not in prompt_text

    # gateway intercept: one model call, reply includes review + token line
    switch.resume(by="test")
    proc = Agent3Processor(model="m", output_dir=tmp_path / "gw2", security="off")
    ch = _Chan()
    monkeypatch.setattr(
        proc.engine,
        "review_recent",
        lambda k, arg: {
            "text": "REVIEW TEXT",
            "model": "m",
            "prompt_tokens": 11,
            "completion_tokens": 4,
            "cost_cny": 0.0,
        },
    )
    handled = asyncio.run(proc.handle_chatop_inbound(ch, _msg("/review check it")))
    assert handled is True
    assert "独立审查" in ch.sent[0] and "REVIEW TEXT" in ch.sent[0]
    assert "入 11 / 出 4" in ch.sent[0]


def test_voice_mode_and_synthesis(tmp_path: Path, monkeypatch) -> None:
    from agent3.tools import tts

    assert chatops.parse_chat_op("/voice on") == chatops.ChatOp("voice", "on")
    assert chatops.parse_chat_op("/voice tts") == chatops.ChatOp("voice", "tts")
    assert chatops.parse_chat_op("/语音 状态") == chatops.ChatOp("voice", "状态")
    eng = _eng(tmp_path)
    key = "s:voice"
    assert "关闭" in chatops.run_chat_op(chatops.ChatOp("voice", ""), eng, key)
    assert "已设为 `voice_only`" in chatops.run_chat_op(chatops.ChatOp("voice", "on"), eng, key)
    assert eng.voice_mode(key) == "voice_only"
    vf = eng.session_dir(key) / "voice.txt"
    assert vf.is_file() and oct(vf.stat().st_mode)[-3:] == "600"
    assert "仅语音" in chatops.run_chat_op(chatops.ChatOp("voice", "status"), eng, key)
    assert "已设为 `all`" in chatops.run_chat_op(chatops.ChatOp("voice", "tts"), eng, key)
    assert "已设为 `off`" in chatops.run_chat_op(chatops.ChatOp("voice", "off"), eng, key)
    assert "用法" in chatops.run_chat_op(chatops.ChatOp("voice", "nonsense"), eng, key)
    assert "已设为 `voice_only`" in chatops.run_chat_op(chatops.ChatOp("voice", "开启"), eng, key)

    switch.resume(by="test")
    proc = Agent3Processor(model="m", output_dir=tmp_path / "gw3", security="off")
    calls = {}

    def fake_synth(text, voice=None, rate="+0%", volume="+0%", out_dir=None):
        calls.update(text=text, voice=voice, rate=rate, volume=volume, out_dir=out_dir)
        out = Path(out_dir) / "tts-test.mp3"
        Path(out_dir).mkdir(parents=True, exist_ok=True)
        out.write_bytes(b"ID3" + b"0" * 200)
        return out

    monkeypatch.setattr(tts, "synthesize", fake_synth)
    path = asyncio.run(proc._synthesize_voice(key, "hello voice"))
    assert path is not None and path.name == "tts-test.mp3"
    assert calls["text"] == "hello voice" and calls["voice"] is None
    assert str(calls["out_dir"]).endswith("/tts")
    assert asyncio.run(proc._synthesize_voice(key, "  ")) is None

    def boom(*a, **k):
        raise RuntimeError("tts down")

    monkeypatch.setattr(tts, "synthesize", boom)
    assert asyncio.run(proc._synthesize_voice(key, "hello")) is None


def test_resume_lists_searches_and_restores_conversations(tmp_path: Path) -> None:
    from agent3.infra import store

    assert chatops.parse_chat_op("/resume") == chatops.ChatOp("resume", "")
    assert chatops.parse_chat_op("/resume #1") == chatops.ChatOp("resume", "#1")
    assert chatops.parse_chat_op("/召回 search hello") == chatops.ChatOp("resume", "search hello")
    eng = _eng(tmp_path)
    key = "s:res"
    assert "还没有可召回" in chatops.run_chat_op(chatops.ChatOp("resume", ""), eng, key)

    eng.histories[key] = [HumanMessage(content="old question"), AIMessage(content="old answer")]
    store.archive_messages(eng.session_dir(key), eng.histories[key])
    eng.histories[key] = [HumanMessage(content="new question"), AIMessage(content="new answer")]
    saved = chatops.run_chat_op(chatops.ChatOp("branch", "feat"), eng, key)
    assert "已保存分支 `feat`" in saved

    listed = chatops.run_chat_op(chatops.ChatOp("resume", ""), eng, key)
    assert "分支快照" in listed and "`feat`" in listed
    assert "归档对话" in listed and "`#1`" in listed and "old question" in listed

    hit_old = chatops.run_chat_op(chatops.ChatOp("resume", "search old"), eng, key)
    assert "`#1`" in hit_old and "找到了" not in hit_old  # no branch match, one archive hit
    hit_new = chatops.run_chat_op(chatops.ChatOp("resume", "search new"), eng, key)
    assert "`feat`" in hit_new
    assert "没有找到" in chatops.run_chat_op(chatops.ChatOp("resume", "search zzzz"), eng, key)

    resumed = chatops.run_chat_op(chatops.ChatOp("resume", "#1"), eng, key)
    assert "已召回归档 `#1`" in resumed
    assert [m.content for m in eng.histories[key]] == ["old question", "old answer"]
    assert eng._turns[key] == 1

    # the conversation we just left is archived too (#2)
    listed2 = chatops.run_chat_op(chatops.ChatOp("resume", "list"), eng, key)
    assert "`#2`" in listed2 and "new question" in listed2
    resumed_branch = chatops.run_chat_op(chatops.ChatOp("resume", "feat"), eng, key)
    assert "已召回分支 `feat`" in resumed_branch
    assert [m.content for m in eng.histories[key]] == ["new question", "new answer"]

    assert "失败" in chatops.run_chat_op(chatops.ChatOp("resume", "nope"), eng, key)
    assert "失败" in chatops.run_chat_op(chatops.ChatOp("resume", "#99"), eng, key)
    eng._active_turns.add(key)
    assert "等" in chatops.run_chat_op(chatops.ChatOp("resume", "#1"), eng, key)
    eng._active_turns.discard(key)


def test_personality_overlay_and_clear(tmp_path: Path) -> None:
    assert chatops.parse_chat_op("/personality") == chatops.ChatOp("personality", "")
    assert chatops.parse_chat_op("/personality 简洁") == chatops.ChatOp("personality", "简洁")
    eng = _eng(tmp_path)
    key = "s:pers"
    status = chatops.run_chat_op(chatops.ChatOp("personality", ""), eng, key)
    assert "未设置" in status and "用法" in status
    res = chatops.run_chat_op(chatops.ChatOp("personality", "回答保持简洁直接"), eng, key)
    assert "已设置人格覆盖" in res and "简洁" in res
    path = eng.workspace_for(key) / "PERSONALITY.md"
    assert path.is_file() and oct(path.stat().st_mode)[-3:] == "600"
    assert "回答保持简洁直接" in path.read_text(encoding="utf-8")
    from agent3.core.identity import identity_block

    assert "回答保持简洁直接" in identity_block(eng.workspace_for(key))
    # preset file wins by name
    preset_dir = eng.workspace_for(key) / "personalities"
    preset_dir.mkdir(exist_ok=True)
    (preset_dir / "teacher.md").write_text("像老师一样循序渐进。", encoding="utf-8")
    assert "`teacher`" in chatops.run_chat_op(chatops.ChatOp("personality", ""), eng, key)
    res2 = chatops.run_chat_op(chatops.ChatOp("personality", "teacher"), eng, key)
    assert "teacher" in res2 and "循序渐进" in path.read_text(encoding="utf-8")
    assert "已清除" in chatops.run_chat_op(chatops.ChatOp("personality", "none"), eng, key)
    assert not path.exists()
    assert "失败" in chatops.run_chat_op(chatops.ChatOp("personality", "x" * 3001), eng, key)
    eng._active_turns.add(key)
    assert "等" in chatops.run_chat_op(chatops.ChatOp("personality", "x"), eng, key)
    eng._active_turns.discard(key)


def test_init_agents_md_writes_file_and_counts_tokens(tmp_path: Path) -> None:
    from types import SimpleNamespace

    assert chatops.parse_chat_op("/init") == chatops.ChatOp("init", "")
    assert chatops.parse_chat_op("/初始化 notes") == chatops.ChatOp("init", "notes")
    assert "网关执行" in chatops.run_chat_op(chatops.ChatOp("init", ""), _eng(tmp_path), "s:x")
    (tmp_path / "self").mkdir()
    (tmp_path / "self" / "systemprompt.md").write_text("P", encoding="utf-8")
    eng = TurnEngine(
        model="m", output_dir=tmp_path / "runs", self_dir=tmp_path / "self", security="off"
    )
    seen = {}

    class FakeModel:
        def invoke(self, messages):
            seen["text"] = "\n".join(str(m.content) for m in messages)
            return SimpleNamespace(
                content="```markdown\n# AGENTS.md\n\n- run pytest -q\n```",
                usage_metadata={"input_tokens": 50, "output_tokens": 10},
            )

    eng._bare_models["m"] = FakeModel()
    key = "s:init"
    res = eng.init_agents_md(key, "remember gates")
    out = eng.workspace_for(key) / "AGENTS.md"
    assert res["path"] == str(out) and out.is_file()
    assert out.read_text(encoding="utf-8").startswith("# AGENTS.md")
    assert "run pytest -q" in out.read_text(encoding="utf-8")
    assert "remember gates" in seen["text"] and "systemprompt.md" in seen["text"]
    assert oct(out.stat().st_mode)[-3:] == "600"
    assert (res["prompt_tokens"], res["completion_tokens"]) == (50, 10)
    assert eng.session_usage(key)["total_tokens"] == 60


def test_discard_last_interrupted_transcript_row(tmp_path: Path) -> None:
    from agent3.core.turn_engine import INTERRUPTED_TURN_NOTICE
    from agent3.infra import store

    assert chatops.parse_chat_op("/discard") == chatops.ChatOp("discard", "")
    eng = _eng(tmp_path)
    key = "s:disc"
    assert "没有需要丢弃" in chatops.run_chat_op(chatops.ChatOp("discard", ""), eng, key)
    sd = eng.session_dir(key)
    sd.mkdir(parents=True, exist_ok=True)
    store.append_transcript(sd, 1, "hello", "normal answer")
    store.append_transcript(sd, 2, "lost prompt", INTERRUPTED_TURN_NOTICE)
    out = chatops.run_chat_op(chatops.ChatOp("discard", ""), eng, key)
    assert "已丢弃中断回合 #2" in out
    rows = store.read_jsonl(sd / store.TRANSCRIPT_FILE)
    assert len(rows) == 1 and rows[0]["assistant"] == "normal answer"
    assert "没有需要丢弃" in chatops.run_chat_op(chatops.ChatOp("discard", ""), eng, key)


def test_autoprune_toggle_persists_and_reloads(tmp_path: Path) -> None:
    assert chatops.parse_chat_op("/autoprune on 7") == chatops.ChatOp("autoprune", "on 7")
    assert chatops.parse_chat_op("/自动清理 status") == chatops.ChatOp("autoprune", "status")
    assert "网关执行" in chatops.run_chat_op(chatops.ChatOp("autoprune", ""), _eng(tmp_path), "s:x")
    proc = Agent3Processor(model="m", output_dir=tmp_path / "out", security="off")
    assert proc.retention_days == 0.0
    assert "关闭" in proc._autoprune_reply("status")
    assert "已开启" in proc._autoprune_reply("on 14")
    assert proc.retention_days == 14.0
    cfg = tmp_path / "out" / "autoprune.json"
    assert cfg.is_file() and oct(cfg.stat().st_mode)[-3:] == "600"
    assert "14 天" in proc._autoprune_reply("")
    assert "1-3650" in proc._autoprune_reply("on 0")
    proc2 = Agent3Processor(model="m", output_dir=tmp_path / "out", security="off")
    assert proc2.retention_days == 14.0
    assert "已关闭" in proc2._autoprune_reply("off")
    assert proc2.retention_days == 0.0
    proc3 = Agent3Processor(model="m", output_dir=tmp_path / "out", security="off")
    assert proc3.retention_days == 0.0


def test_blueprint_generation_saves_markdown(tmp_path: Path) -> None:
    from types import SimpleNamespace

    assert chatops.parse_chat_op("/blueprint do X") == chatops.ChatOp("blueprint", "do X")
    assert chatops.parse_chat_op("/蓝图 自动日报") == chatops.ChatOp("blueprint", "自动日报")
    assert "用法" in chatops.run_chat_op(chatops.ChatOp("blueprint", ""), _eng(tmp_path), "s:x")
    (tmp_path / "self").mkdir()
    (tmp_path / "self" / "systemprompt.md").write_text("P", encoding="utf-8")
    eng = TurnEngine(
        model="m", output_dir=tmp_path / "runs", self_dir=tmp_path / "self", security="off"
    )

    class FakeModel:
        def invoke(self, messages):
            return SimpleNamespace(
                content="# Goal\n1. step one\n",
                usage_metadata={"input_tokens": 30, "output_tokens": 8},
            )

    eng._bare_models["m"] = FakeModel()
    key = "s:bp"
    res = eng.generate_blueprint(key, "每天汇总日志")
    path = Path(res["path"])
    assert path.is_file() and path.parent.name == "blueprints"
    assert "step one" in path.read_text(encoding="utf-8")
    assert oct(path.stat().st_mode)[-3:] == "600"
    assert (res["prompt_tokens"], res["completion_tokens"]) == (30, 8)
    assert eng.session_usage(key)["total_tokens"] == 38


def test_curator_status_list_and_run(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr("agent3.core.turn_engine.user_skills_dir", lambda: tmp_path / "home_skills")
    assert chatops.parse_chat_op("/curator") == chatops.ChatOp("curator", "")
    assert chatops.parse_chat_op("/curator list") == chatops.ChatOp("curator", "list")
    eng = _eng(tmp_path)
    key = "s:cur"
    sd = eng.workspace_for(key) / "skills" / "demo-cur"
    sd.mkdir(parents=True, exist_ok=True)
    (sd / "SKILL.md").write_text(
        "---\nname: demo-cur\ndescription: demo skill\n---\n\n# Demo\n", encoding="utf-8"
    )
    user = tmp_path / "home_skills" / "demo-user"
    user.mkdir(parents=True)
    (user / "SKILL.md").write_text(
        "---\nname: demo-user\ndescription: demo user skill\n---\n\n# Demo\n", encoding="utf-8"
    )
    st = chatops.run_chat_op(chatops.ChatOp("curator", "status"), eng, key)
    assert "共 " in st and "工作区" in st and "生命周期" in st and "最近复盘" not in st
    assert "自动策展 off" in st
    assert "写入审批 off" in st and "创建守卫 off" in st
    assert "安全审计 0（拦截 0；损坏 0）" in st
    assert "待审批 0 / 备份 0" in st
    assert "暂无技能安全审计记录" in chatops.run_chat_op(
        chatops.ChatOp("curator", "audit-log"), eng, key
    )
    from agent3.core import skills as SK

    SK.append_skill_audit(
        tmp_path,
        "BLOCKED",
        "demo-x",
        source="https://user@example.com/a?token=secret",
        trust_level="community",
        verdict="caution",
        detail="test row",
    )
    audit_reply = chatops.run_chat_op(chatops.ChatOp("curator", "audit-log 5 BLOCKED"), eng, key)
    assert "BLOCKED" in audit_reply and "demo-x" in audit_reply
    assert "source=https://example.com/a" in audit_reply
    assert "token=secret" not in audit_reply
    verdict_reply = chatops.run_chat_op(
        chatops.ChatOp("curator", "audit-log --verdict CAUTION"), eng, key
    )
    assert "demo-x" in verdict_reply
    assert "暂无技能安全审计记录" in chatops.run_chat_op(
        chatops.ChatOp("curator", "audit-log --verdict nope"), eng, key
    )
    assert (
        "demo-x"
        in chatops.run_chat_op(chatops.ChatOp("curator", "audit-log --until 2999-01-01"), eng, key)
        and "缺少参数值"
        in chatops.run_chat_op(chatops.ChatOp("curator", "audit-log --action"), eng, key)
        and "未知参数"
        in chatops.run_chat_op(chatops.ChatOp("curator", "audit-log --nope x"), eng, key)
    )
    assert (
        "暂无技能安全审计记录"
        in chatops.run_chat_op(chatops.ChatOp("curator", "audit-log --since 2999-01-01"), eng, key)
        and "invalid --since"
        in chatops.run_chat_op(chatops.ChatOp("curator", "audit-log --since nope"), eng, key)
        and "demo-x"
        in chatops.run_chat_op(chatops.ChatOp("curator", "audit-log --until 2999-01-01"), eng, key)
    )
    assert "暂无技能安全审计记录" in chatops.run_chat_op(
        chatops.ChatOp("curator", "audit-log --action INSTALL --skill demo-x"), eng, key
    )
    SK.append_skill_audit(tmp_path, "INSTALL", "demo-inst-1")
    SK.append_skill_audit(tmp_path, "INSTALL", "demo-inst-2")
    trunc = chatops.run_chat_op(chatops.ChatOp("curator", "audit-log 1 INSTALL"), eng, key)
    assert "共 2 条匹配" in trunc and "agent3 skills audit-log --limit 2" in trunc
    assert "共 2 条匹配" in chatops.run_chat_op(
        chatops.ChatOp("curator", "audit-log --limit 1 --action INSTALL"), eng, key
    )
    inspect_reply = chatops.run_chat_op(chatops.ChatOp("curator", "inspect demo-user"), eng, key)
    assert (
        "demo-user" in inspect_reply
        and "SKILL.md (前 8 行):" in inspect_reply
        and "标记:" in inspect_reply
        and "self-modify"
        in chatops.run_chat_op(chatops.ChatOp("curator", "inspect self-modify"), eng, key)
    )
    missing_reply = chatops.run_chat_op(
        chatops.ChatOp("curator", "inspect no-such-skill"), eng, key
    )
    assert "agent3 skills inspect no-such-skill" in missing_reply
    listed = chatops.run_chat_op(chatops.ChatOp("curator", "list"), eng, key)
    assert "`demo-cur` (workspace)" in listed
    usage_reply = chatops.run_chat_op(chatops.ChatOp("curator", "usage"), eng, key)
    assert "`demo-user`" in usage_reply and "state=untracked" in usage_reply
    unmanaged_reply = chatops.run_chat_op(chatops.ChatOp("curator", "unmanaged"), eng, key)
    assert "未纳管技能" in unmanaged_reply and "`demo-user`" in unmanaged_reply
    adopt_dry = chatops.run_chat_op(chatops.ChatOp("curator", "adopt demo-user"), eng, key)
    assert "dry-run" in adopt_dry and "`demo-user`" in adopt_dry
    adopt_apply = chatops.run_chat_op(chatops.ChatOp("curator", "adopt demo-user apply"), eng, key)
    assert "已纳管 1 个技能" in adopt_apply
    prune_reply = chatops.run_chat_op(chatops.ChatOp("curator", "prune 3650"), eng, key)
    assert "没有空闲" in prune_reply
    purge_reply = chatops.run_chat_op(chatops.ChatOp("curator", "purge 3650"), eng, key)
    assert "没有超过" in purge_reply
    assert "网关执行" in chatops.run_chat_op(chatops.ChatOp("curator", "run"), eng, key)
    pinned = chatops.run_chat_op(chatops.ChatOp("curator", "pin demo-user"), eng, key)
    assert "pinned" in pinned
    unpinned = chatops.run_chat_op(chatops.ChatOp("curator", "unpin demo-user"), eng, key)
    assert "unpinned" in unpinned
    locked_reply = chatops.run_chat_op(chatops.ChatOp("curator", "lock demo-user"), eng, key)
    assert "locked" in locked_reply
    assert "locked 1" in chatops.run_chat_op(
        chatops.ChatOp("curator", "status"), eng, key
    ) and "LLM 合并 off" in chatops.run_chat_op(chatops.ChatOp("curator", "status"), eng, key)
    unlocked_reply = chatops.run_chat_op(chatops.ChatOp("curator", "unlock demo-user"), eng, key)
    assert "unlocked" in unlocked_reply
    from agent3.core import self_review as SR

    root = tmp_path / "home_skills"
    staged = SR.stage_actions(
        [
            {
                "op": "create",
                "name": "chat-staged",
                "content": "---\nname: chat-staged\ndescription: Chat staged\n---\n# Body\n",
            }
        ],
        eng.workspace_for(key),
        [root],
        source="self-review",
    )
    assert "待审批" in chatops.run_chat_op(chatops.ChatOp("curator", "pending"), eng, key)
    approved_reply = chatops.run_chat_op(
        chatops.ChatOp("curator", f"approve {staged['id']}"), eng, key
    )
    assert "已批准" in approved_reply and "chat-staged" in approved_reply
    assert (root / "chat-staged" / "SKILL.md").is_file()
    staged2 = SR.stage_actions(
        [
            {
                "op": "create",
                "name": "chat-drop",
                "content": "---\nname: chat-drop\ndescription: Drop\n---\n# Body\n",
            }
        ],
        eng.workspace_for(key),
        [root],
    )
    assert "已拒绝" in chatops.run_chat_op(
        chatops.ChatOp("curator", f"reject {staged2['id']}"), eng, key
    )
    assert "暂无" in chatops.run_chat_op(chatops.ChatOp("curator", "ledger"), eng, key)
    assert "用法" in chatops.run_chat_op(chatops.ChatOp("curator", "pin"), eng, key)
    assert "用法" in chatops.run_chat_op(chatops.ChatOp("curator", "archive"), eng, key)
    assert "暂停" in chatops.run_chat_op(chatops.ChatOp("curator", "pause"), eng, key)
    assert "恢复" in chatops.run_chat_op(chatops.ChatOp("curator", "resume"), eng, key)
    assert "技能检查" in chatops.run_chat_op(chatops.ChatOp("curator", "check"), eng, key)
    assert "重复排查" in chatops.run_chat_op(chatops.ChatOp("curator", "duplicates"), eng, key)
    dried = chatops.run_chat_op(chatops.ChatOp("curator", "curate"), eng, key)
    assert "dry-run" in dried
    assert "没有归档技能" in chatops.run_chat_op(
        chatops.ChatOp("curator", "list-archived"), eng, key
    )
    archived_reply = chatops.run_chat_op(chatops.ChatOp("curator", "archive demo-user"), eng, key)
    assert "已归档" in archived_reply and "demo-user" in archived_reply
    ledger_reply = chatops.run_chat_op(chatops.ChatOp("curator", "ledger 5"), eng, key)
    assert "curator 台账" in ledger_reply and "archive_manual demo-user" in ledger_reply
    backup_reply = chatops.run_chat_op(chatops.ChatOp("curator", "backup"), eng, key)
    assert "技能库已备份" in backup_reply
    dry_reply = chatops.run_chat_op(chatops.ChatOp("curator", "rollback"), eng, key)
    assert "dry-run" in dry_reply
    applied_reply = chatops.run_chat_op(chatops.ChatOp("curator", "rollback apply"), eng, key)
    assert "rollback 完成" in applied_reply
    assert "用法" in chatops.run_chat_op(chatops.ChatOp("curator", "bogus"), eng, key)

    switch.resume(by="test")
    proc = Agent3Processor(model="m", output_dir=tmp_path / "gw4", security="off")
    ch = _Chan()
    from types import SimpleNamespace

    monkeypatch.setattr(
        proc.engine,
        "refine_now",
        lambda k: SimpleNamespace(
            notice="💾 复盘完成", error="", prompt_tokens=9, completion_tokens=3
        ),
    )
    asyncio.run(proc.handle_chatop_inbound(ch, _msg("/curator run")))
    assert "复盘完成" in ch.sent[0] and "入 9 / 出 3" in ch.sent[0]


def test_suggestions_catalog_accept_dismiss_clear(tmp_path: Path) -> None:
    from agent3.tools.cron import CronStore

    assert chatops.parse_chat_op("/suggestions") == chatops.ChatOp("suggestions", "")
    assert chatops.parse_chat_op("/建议 catalog") == chatops.ChatOp("suggestions", "catalog")
    eng = _eng(tmp_path)
    key = "s:sug"
    assert "没有待处理" in chatops.run_chat_op(chatops.ChatOp("suggestions", ""), eng, key)
    added = chatops.run_chat_op(chatops.ChatOp("suggestions", "catalog"), eng, key)
    assert "已加入 3 条建议" in added
    assert "已加入" not in chatops.run_chat_op(chatops.ChatOp("suggestions", "catalog"), eng, key)
    listed = chatops.run_chat_op(chatops.ChatOp("suggestions", ""), eng, key)
    assert "每日早报" in listed and "`s1`" in listed and "s3" in listed
    assert "需要在网关" in chatops.run_chat_op(chatops.ChatOp("suggestions", "accept 1"), eng, key)
    # accept with a cron context creates the job and marks accepted
    store = CronStore(tmp_path / "cron.json")
    ctx = {
        "cron_store": store,
        "channel_id": "qq-main",
        "subject": {"subject_id": "u1", "chat_type": "direct"},
    }
    acc = chatops.run_chat_op(chatops.ChatOp("suggestions", "accept 1"), eng, key, ctx)
    assert "已采纳" in acc and "定时任务" in acc
    jobs = store.list()
    assert len(jobs) == 1 and jobs[0].schedule == "daily 09:00" and jobs[0].label == "suggestion"
    pending = eng.suggestions_list(key)
    assert [x["title"] for x in pending] == ["每周复盘", "待办巡检"]
    dis = chatops.run_chat_op(chatops.ChatOp("suggestions", "dismiss 1"), eng, key, ctx)
    assert "已忽略" in dis and "每周复盘" in dis
    assert "没有匹配" in chatops.run_chat_op(
        chatops.ChatOp("suggestions", "dismiss 9"), eng, key, ctx
    )
    cleared = chatops.run_chat_op(chatops.ChatOp("suggestions", "clear"), eng, key, ctx)
    assert "已清理 2" in cleared
    assert len(eng.suggestions_list(key, include_resolved=True)) == 1
    assert "用法" in chatops.run_chat_op(chatops.ChatOp("suggestions", "bogus"), eng, key)


def test_reasoning_and_fast_provider_passthrough(tmp_path: Path) -> None:
    assert chatops.parse_chat_op("/reasoning high") == chatops.ChatOp("reasoning", "high")
    assert chatops.parse_chat_op("/fast on") == chatops.ChatOp("fast", "on")
    eng = _eng(tmp_path)
    key = "s:rf"
    assert "off" in chatops.run_chat_op(chatops.ChatOp("reasoning", "status"), eng, key)
    assert "推理强度已设为 `high`" in chatops.run_chat_op(
        chatops.ChatOp("reasoning", "high"), eng, key
    )
    rf = eng.session_dir(key) / "reasoning.txt"
    assert rf.is_file() and oct(rf.stat().st_mode)[-3:] == "600"
    assert eng._provider_extra_body(key) == {"reasoning_effort": "high"}
    assert "已开启" in chatops.run_chat_op(chatops.ChatOp("fast", "on"), eng, key)
    ff = eng.session_dir(key) / "fast.txt"
    assert ff.is_file() and oct(ff.stat().st_mode)[-3:] == "600"
    assert eng._provider_extra_body(key) == {
        "reasoning_effort": "high",
        "service_tier": "priority",
    }
    # changing settings invalidates cached agent/substrate
    eng._agents[key] = object()
    eng._subs[key] = object()
    assert "已关闭" in chatops.run_chat_op(chatops.ChatOp("fast", "off"), eng, key)
    assert key not in eng._agents and key not in eng._subs
    assert eng._provider_extra_body(key) == {"reasoning_effort": "high"}
    assert "off" in chatops.run_chat_op(chatops.ChatOp("reasoning", "off"), eng, key)
    assert eng._provider_extra_body(key) == {}
    assert "失败" in chatops.run_chat_op(chatops.ChatOp("reasoning", "bogus"), eng, key)
    assert "用法" in chatops.run_chat_op(chatops.ChatOp("fast", "bogus"), eng, key)
    eng._active_turns.add(key)
    assert "等" in chatops.run_chat_op(chatops.ChatOp("reasoning", "low"), eng, key)
    eng._active_turns.discard(key)


def test_moa_runs_proposers_and_synth(tmp_path: Path, monkeypatch) -> None:
    from types import SimpleNamespace

    assert chatops.parse_chat_op("/moa hi") == chatops.ChatOp("moa", "hi")
    assert "用法" in chatops.run_chat_op(chatops.ChatOp("moa", ""), _eng(tmp_path), "s:x")
    eng = _eng(tmp_path)
    key = "s:moa"

    class FakeModel:
        def __init__(self, label: str) -> None:
            self.label = label
            self.seen = ""

        def invoke(self, messages):
            self.seen = "\n".join(str(m.content) for m in messages)
            return SimpleNamespace(
                content=f"{self.label} ANSWER",
                usage_metadata={"input_tokens": 10, "output_tokens": 4},
            )

    models = {"m": FakeModel("SYNTH"), "m1": FakeModel("P1"), "m2": FakeModel("P2")}
    eng._bare_models.update(models)
    monkeypatch.setenv("AGENT3_MOA_MODELS", "m1,m2")
    res = eng.run_moa(key, "what is 2+2?")
    assert res["text"] == "SYNTH ANSWER"
    assert res["models"] == ["m1", "m2"]
    assert "P1 ANSWER" in models["m"].seen and "P2 ANSWER" in models["m"].seen
    assert "what is 2+2?" in models["m1"].seen
    # tokens: 2 proposers + 1 synth = (10+4)*3
    assert (res["prompt_tokens"], res["completion_tokens"]) == (30, 12)
    assert eng.session_usage(key)["total_tokens"] == 42
    # collapse duplicate models / require >= 2 distinct models
    monkeypatch.setenv("AGENT3_MOA_MODELS", "m1,m1")
    eng.fallback_model = ""
    with pytest.raises(ValueError):
        eng.run_moa(key, "hi")
    monkeypatch.delenv("AGENT3_MOA_MODELS", raising=False)
    with pytest.raises(ValueError):
        eng.run_moa(key, "hi")


def test_checkpoint_and_fingerprint_skip_ephemeral_dirs(tmp_path: Path) -> None:
    from agent3.core.substrate import fingerprint_tree

    eng = _eng(tmp_path)
    key = "s:ephemeral"
    ws = eng.workspace_for(key)
    (ws / "harness.txt").write_text("stable", encoding="utf-8")
    before = fingerprint_tree(ws)
    cache = ws / "pytest-of-root" / "run1"
    cache.mkdir(parents=True)
    (cache / "junk.bin").write_bytes(b"x" * 4096)
    (ws / ".pytest_cache").mkdir()
    (ws / ".pytest_cache" / "README.md").write_text("cache", encoding="utf-8")
    assert fingerprint_tree(ws) == before
    cp = eng.create_checkpoint(key)
    copied = eng.session_dir(key) / "checkpoints" / cp["id"] / "workspace"
    assert (copied / "harness.txt").is_file()
    assert not (copied / "pytest-of-root").exists()
    assert not (copied / ".pytest_cache").exists()


def test_checkpoint_prune_keeps_newest_after_turn_reset(tmp_path: Path, monkeypatch) -> None:
    from agent3.core import turn_engine as te_mod

    eng = _eng(tmp_path)
    key = "s:prune"
    eng.workspace_for(key)
    base = 1_800_000_000.0
    for i in range(10):
        eng._turns[key] = 150 + i
        monkeypatch.setattr(te_mod.time, "time", lambda t=base + i: t)
        eng.create_checkpoint(key)
    eng._turns[key] = 0  # restart / compaction reset: next id is 0001-<ts>
    monkeypatch.setattr(te_mod.time, "time", lambda: base + 20)
    latest = eng.create_checkpoint(key)
    assert latest["id"].startswith("0001-")
    assert (eng.session_dir(key) / "checkpoints" / latest["id"]).is_dir()


def test_checkpoint_handles_symlink_loop(tmp_path: Path) -> None:
    eng = _eng(tmp_path)
    key = "s:loop"
    ws = eng.workspace_for(key)
    loop = ws / "loop"
    try:
        loop.symlink_to(ws, target_is_directory=True)
    except OSError as exc:  # pragma: no cover - platform without symlinks
        pytest.skip(f"symlink unsupported: {exc}")
    cp = eng.create_checkpoint(key)
    assert cp["files"] >= 1
    assert (eng.session_dir(key) / "checkpoints" / cp["id"] / "workspace" / "loop").is_symlink()


def test_rollback_checkpoints_default_vs_all(tmp_path: Path) -> None:
    assert chatops.parse_chat_op("/rollback") == chatops.ChatOp("rollback", "")
    assert chatops.parse_chat_op("/rollback 0001 --all") == chatops.ChatOp("rollback", "0001 --all")
    eng = _eng(tmp_path)
    key = "s:rb"
    ws = eng.workspace_for(key)
    (ws / "a.txt").write_text("v1", encoding="utf-8")
    assert "还没有检查点" in chatops.run_chat_op(chatops.ChatOp("rollback", ""), eng, key)
    cp1 = eng.create_checkpoint(key)
    (ws / "a.txt").write_text("v2", encoding="utf-8")
    (ws / "b.txt").write_text("extra", encoding="utf-8")
    cp2 = eng.create_checkpoint(key)
    assert cp1["id"] != cp2["id"] and cp1["files"] >= 1
    # hand edit after latest checkpoint
    (ws / "a.txt").write_text("v3-hand", encoding="utf-8")
    listed = chatops.run_chat_op(chatops.ChatOp("rollback", ""), eng, key)
    assert cp1["id"] in listed and "用法" in listed
    # default: skips hand-edited a.txt, does not delete b.txt
    res = chatops.run_chat_op(chatops.ChatOp("rollback", cp1["id"]), eng, key)
    assert "跳过疑似手改 1" in res and "删除多余" not in res
    assert (ws / "a.txt").read_text(encoding="utf-8") == "v3-hand"
    assert (ws / "b.txt").exists()
    # --all: restores a.txt from cp1 and removes files not in cp1
    res2 = chatops.run_chat_op(chatops.ChatOp("rollback", f"{cp1['id']} --all"), eng, key)
    assert "重写 1 个文件" in res2 or "重写 2 个文件" in res2
    assert "删除多余文件" in res2
    assert (ws / "a.txt").read_text(encoding="utf-8") == "v1"
    assert not (ws / "b.txt").exists()
    assert "失败" in chatops.run_chat_op(chatops.ChatOp("rollback", "nope"), eng, key)
    eng._active_turns.add(key)
    assert "等" in chatops.run_chat_op(chatops.ChatOp("rollback", cp1["id"]), eng, key)
    eng._active_turns.discard(key)
