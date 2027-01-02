"""Post-turn self-improvement review: validation, application, notice and engine hook."""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import pytest
from langchain_core.messages import AIMessage, HumanMessage

from agent3.core import self_review
from agent3.core.turn_engine import TurnEngine


def _skill(name: str, description: str = "A useful lesson", body: str = "# Body\n") -> str:
    return f"---\nname: {name}\ndescription: {description}\n---\n{body}"


def test_enabled_and_validation(tmp_path: Path) -> None:
    assert self_review.enabled({}) is False
    assert self_review.enabled({"AGENT3_SELF_REVIEW": "1"}) is True
    assert self_review.enabled({"AGENT3_SELF_REVIEW": "off"}) is False
    assert self_review.max_transcript_chars({"AGENT3_SELF_REVIEW_MAX_CHARS": "1"}) == 2_000
    assert self_review.max_transcript_chars({"AGENT3_SELF_REVIEW_MAX_CHARS": "abc"}) == 12_000

    good = _skill("demo-skill")
    assert self_review.validate_skill_content("demo-skill", good) is None
    assert "invalid skill name" in self_review.validate_skill_content("../evil", good)
    assert "frontmatter" in self_review.validate_skill_content("other", good)
    assert "60" in self_review.validate_skill_content("demo-skill", _skill("demo-skill", "x" * 61))
    secret = _skill("leaky", body="key sk-" + "a" * 30 + "\n")
    assert "credential" in self_review.validate_skill_content("leaky", secret)


def test_apply_actions_creates_patches_and_rejects_unsafe(tmp_path: Path) -> None:
    ws = tmp_path / "ws"
    home = tmp_path / "home_skills"  # the user skill library itself: ~/.agent3/skills
    ws.mkdir(parents=True)
    (ws / "systemprompt.md").write_text("prompt\n", encoding="utf-8")
    (ws / "skills" / "existing").mkdir(parents=True)
    (ws / "skills" / "existing" / "SKILL.md").write_text(
        _skill("existing", body="# Old\nStep 1: old step.\n"), encoding="utf-8"
    )
    (home / "existing").mkdir(parents=True)
    (home / "existing" / "SKILL.md").write_text(
        _skill("existing", body="# Old\nStep 1: old step.\n"), encoding="utf-8"
    )
    actions = [
        {"op": "create", "name": "new-skill", "content": _skill("new-skill"), "reason": "demo"},
        {
            "op": "patch",
            "name": "existing",
            "old_string": "Step 1: old step.",
            "new_string": "Step 1: new step.",
            "reason": "fix step",
        },
        {"op": "patch", "name": "existing", "old_string": "NOT THERE", "new_string": "x"},
        {"op": "create", "name": "../escape", "content": _skill("escape")},
        {"op": "create", "name": "leaky", "content": _skill("leaky", body="sk-" + "b" * 30)},
        {"op": "patch", "name": "existing", "old_string": "Step 1: new step.", "new_string": "ok"},
    ]
    changes = self_review.apply_actions(actions, ws, [home])
    assert [(c.op, c.name) for c in changes] == [("created", "new-skill"), ("patched", "existing")]
    assert "Step 1: new step." in (ws / "skills" / "existing" / "SKILL.md").read_text()
    assert "Step 1: new step." in (home / "existing" / "SKILL.md").read_text()
    assert (ws / "skills" / "new-skill" / "SKILL.md").is_file()
    assert (home / "new-skill" / "SKILL.md").is_file()
    # the library root is the skills container — never a shadow skills/skills/<name> copy
    assert not (home / "skills").exists()
    assert not (tmp_path / "escape").exists()
    assert "patched" in self_review.notice_for(changes)
    assert self_review.notice_for([]) == ""


def test_apply_actions_guardrails_dedupe_and_quota(tmp_path: Path, monkeypatch) -> None:
    ws = tmp_path / "ws"
    home = tmp_path / "home"
    ws.mkdir()
    (ws / "systemprompt.md").write_text("prompt\n", encoding="utf-8")
    for base in (ws / "skills", home):
        d = base / "release-verify-green"
        d.mkdir(parents=True)
        (d / "SKILL.md").write_text(
            _skill("release-verify-green", "Verify release green gates", "# Old body\n"),
            encoding="utf-8",
        )
    actions = [
        {
            "op": "create",
            "name": "release-verify-green",
            "content": _skill("release-verify-green", "Verify release green gates", "# Replaced\n"),
            "reason": "same name",
        },
        {
            "op": "create",
            "name": "release-verify-blue",
            "content": _skill("release-verify-blue", "Verify release blue gates", "# New\n"),
            "reason": "near duplicate",
        },
        {
            "op": "create",
            "name": "pdf-table-extract",
            "content": _skill("pdf-table-extract", "Extract tables from PDF files", "# PDF\n"),
            "reason": "distinct",
        },
    ]
    changes = self_review.apply_actions(actions, ws, [home])
    assert [(c.op, c.name) for c in changes] == [("created", "pdf-table-extract")]
    assert "# Old body" in (ws / "skills" / "release-verify-green" / "SKILL.md").read_text()
    assert not (home / "release-verify-blue").exists()

    # quota: only one new skill per day
    monkeypatch.setenv("AGENT3_SKILL_DAILY_CREATES", "1")
    ws2 = tmp_path / "ws2"
    home2 = tmp_path / "home2"
    ws2.mkdir()
    (ws2 / "systemprompt.md").write_text("prompt\n", encoding="utf-8")
    actions2 = [
        {"op": "create", "name": "alpha-one", "content": _skill("alpha-one", "Alpha task one")},
        {"op": "create", "name": "beta-two", "content": _skill("beta-two", "Beta task two")},
    ]
    changes2 = self_review.apply_actions(actions2, ws2, [home2])
    assert [(c.op, c.name) for c in changes2] == [("created", "alpha-one")]
    assert self_review.creates_today(home2) == 1
    ledger = (home2 / self_review.SKILL_LEDGER_FILE).read_text(encoding="utf-8")
    assert '"name": "alpha-one"' in ledger


def test_apply_actions_skips_revoked_create(tmp_path: Path) -> None:
    from agent3.core import skills as SK

    ws = tmp_path / "ws"
    home = tmp_path / "home"
    ws.mkdir()
    (ws / "systemprompt.md").write_text("prompt\n", encoding="utf-8")
    SK.revoke_skill(home, "revoked-skill", reason="blocked")
    changes = self_review.apply_actions(
        [
            {
                "op": "create",
                "name": "revoked-skill",
                "content": _skill("revoked-skill", "Should not be created"),
            }
        ],
        ws,
        [home],
    )
    assert changes == []
    assert not (home / "revoked-skill").exists()


def test_review_prompt_catalog_includes_all_skills(tmp_path: Path) -> None:
    home = tmp_path / "home"
    for i in range(25):
        d = home / f"skill-{i:02d}"
        d.mkdir(parents=True)
        (d / "SKILL.md").write_text(_skill(f"skill-{i:02d}", f"Description {i}"), encoding="utf-8")
    ws = tmp_path / "ws"
    ws.mkdir()
    _system, user = self_review.build_review_prompt(ws, [], extra_roots=[home])
    assert "## Existing skill catalog" in user
    assert "skill-00" in user and "skill-24" in user
    assert "Do NOT create skills for behavioral/style rules" in _system


def test_run_review_with_fake_model(tmp_path: Path) -> None:
    class FakeModel:
        def invoke(self, messages):
            payload = {
                "actions": [{"op": "create", "name": "learned", "content": _skill("learned")}]
            }
            return SimpleNamespace(
                content=json.dumps(payload),
                usage_metadata={"input_tokens": 21, "output_tokens": 13},
            )

    ws = tmp_path / "ws"
    outcome = self_review.run_review(
        model=FakeModel(),
        workspace=ws,
        messages=[HumanMessage(content="do it"), AIMessage(content="done")],
    )
    assert outcome.notice == "💾 Self-improvement review: Skill 'learned' created"
    assert (ws / "skills" / "learned" / "SKILL.md").is_file()
    assert (outcome.prompt_tokens, outcome.completion_tokens) == (21, 13)


def test_run_review_handles_fenced_json_and_errors(tmp_path: Path) -> None:
    class FenceModel:
        def invoke(self, messages):
            return SimpleNamespace(content='```json\n{"actions": []}\n```', usage_metadata={})

    outcome = self_review.run_review(model=FenceModel(), workspace=tmp_path / "ws", messages=[])
    assert outcome.notice == "" and outcome.error == ""

    class BadModel:
        def invoke(self, messages):
            raise RuntimeError("boom")

    bad = self_review.run_review(model=BadModel(), workspace=tmp_path / "ws", messages=[])
    assert bad.error.startswith("RuntimeError")
    assert bad.notice == ""


def test_turn_engine_appends_review_notice_and_counts_tokens(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    class FakeAgent:
        def invoke(self, payload, config=None):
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

        def build(self, ws, memory_context=None, extra_tools=None):
            return FakeAgent()

    class FakeReviewModel:
        calls = 0

        def invoke(self, messages):
            FakeReviewModel.calls += 1
            payload = {
                "actions": [
                    {"op": "create", "name": "turn-lesson", "content": _skill("turn-lesson")}
                ]
            }
            return SimpleNamespace(
                content=json.dumps(payload),
                usage_metadata={"input_tokens": 11, "output_tokens": 7},
            )

    import agent3.core.turn_engine as te

    home_skills = tmp_path / "home_skills"
    monkeypatch.setattr(te, "user_skills_dir", lambda: home_skills)
    monkeypatch.delenv("AGENT3_SELF_REVIEW", raising=False)
    (tmp_path / "self").mkdir()
    (tmp_path / "self" / "systemprompt.md").write_text("P", encoding="utf-8")
    eng = TurnEngine(
        model="m",
        output_dir=tmp_path / "runs",
        self_dir=tmp_path / "self",
        security="off",
        substrate_factory=lambda key: FakeSub(),
        self_review=True,
    )
    eng._bare_models["m"] = FakeReviewModel()
    out = eng.run_turn("s:1", "hello")
    assert out.startswith("ANSWER")
    assert out.endswith("💾 Self-improvement review: Skill 'turn-lesson' created")
    ws = eng.workspace_for("s:1")
    assert (ws / "skills" / "turn-lesson" / "SKILL.md").is_file()
    assert (
        home_skills / "turn-lesson" / "SKILL.md"
    ).is_file()  # library container, not skills/skills
    usage = eng.session_usage("s:1")
    assert usage["prompt_tokens"] == 3 + 11 and usage["completion_tokens"] == 2 + 7
    log = (eng.session_dir("s:1") / "self_review.jsonl").read_text(encoding="utf-8")
    assert "turn-lesson" in log

    # disabled: no model call, no notice, no skill written
    FakeReviewModel.calls = 0
    eng_off = TurnEngine(
        model="m",
        output_dir=tmp_path / "runs2",
        self_dir=tmp_path / "self",
        security="off",
        substrate_factory=lambda key: FakeSub(),
        self_review=False,
    )
    eng_off._bare_models["m"] = FakeReviewModel()
    assert eng_off.run_turn("s:2", "hi") == "ANSWER"
    assert FakeReviewModel.calls == 0


def _bg_engine(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, review_model) -> TurnEngine:
    class FakeAgent:
        def invoke(self, payload, config=None):
            return {"messages": [*payload["messages"], AIMessage(content="ANSWER")]}

    class FakeSub:
        last_budget = None
        last_guard = None

        def build(self, ws, memory_context=None, extra_tools=None):
            return FakeAgent()

    monkeypatch.setattr("agent3.core.turn_engine.user_skills_dir", lambda: tmp_path / "home_skills")
    (tmp_path / "self").mkdir(exist_ok=True)
    (tmp_path / "self" / "systemprompt.md").write_text("P", encoding="utf-8")
    eng = TurnEngine(
        model="m",
        output_dir=tmp_path / "runs",
        self_dir=tmp_path / "self",
        security="off",
        substrate_factory=lambda key: FakeSub(),
        self_review=True,
    )
    eng._bare_models["m"] = review_model
    return eng


class _ReviewModel:
    """Review model that creates one skill; records calls."""

    def __init__(self, name: str = "bg-lesson") -> None:
        self.name = name
        self.calls = 0

    def invoke(self, messages):
        self.calls += 1
        payload = {"actions": [{"op": "create", "name": self.name, "content": _skill(self.name)}]}
        return SimpleNamespace(
            content=json.dumps(payload),
            usage_metadata={"input_tokens": 11, "output_tokens": 7},
        )


def test_background_review_pushes_notice_out_of_band(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A registered sink makes the review run in the background: the reply is clean and
    the notice arrives separately through the sink (never glued to the answer text)."""
    model = _ReviewModel()
    eng = _bg_engine(tmp_path, monkeypatch, model)
    seen: list[tuple[str, str]] = []
    eng.add_notice_sink(lambda key, text: seen.append((key, text)))

    out = eng.run_turn("s:1", "hello")
    assert out == "ANSWER"  # no notice in the reply text
    eng.wait_for_reviews(10)
    assert model.calls == 1
    assert seen == [("s:1", "💾 Self-improvement review: Skill 'bg-lesson' created")]
    assert eng.take_notices("s:1") == []  # delivered through the sink, not queued
    assert (eng.workspace_for("s:1") / "skills" / "bg-lesson" / "SKILL.md").is_file()
    # review tokens are still accounted, just after the turn
    usage = eng.session_usage("s:1")
    assert usage["prompt_tokens"] == 11 and usage["completion_tokens"] == 7
    log = (eng.session_dir("s:1") / "self_review.jsonl").read_text(encoding="utf-8")
    assert "bg-lesson" in log


def test_background_review_queues_notice_when_no_sink(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    model = _ReviewModel("queued-lesson")
    eng = _bg_engine(tmp_path, monkeypatch, model)

    assert eng.run_turn("s:2", "hi", inline_notices=False) == "ANSWER"
    eng.wait_for_reviews(10)
    assert eng.take_notices("s:2") == ["💾 Self-improvement review: Skill 'queued-lesson' created"]
    assert eng.take_notices("s:2") == []


def test_background_review_failure_never_breaks_the_turn(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    class Boom:
        def invoke(self, messages):
            raise RuntimeError("review boom")

    eng = _bg_engine(tmp_path, monkeypatch, Boom())
    seen: list[tuple[str, str]] = []
    eng.add_notice_sink(lambda key, text: seen.append((key, text)))
    assert eng.run_turn("s:3", "hello") == "ANSWER"
    eng.wait_for_reviews(10)
    assert seen == []  # failed review: no notice, no crash


def test_gateway_pushes_review_notice_as_its_own_message(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The IM gateway holds the notice until the reply is delivered, then pushes it as a
    separate chat message (not part of the reply text)."""
    import asyncio

    from octop_gateway.models import ChannelSubject, InboundMessage, TextContent

    from agent3.channels import gateway as gw

    notice = "💾 Self-improvement review: Skill 'gw-lesson' created"
    proc = gw.Agent3Processor(model="m", output_dir=tmp_path)
    subj = ChannelSubject(subject_id="u1", chat_type="direct")
    order: list[tuple[str, str]] = []

    class Chan:
        async def push_text(self, target, text):
            order.append(("push", text))

    class Mgr:
        def get_channel(self, cid):
            return Chan()

    def fake_turn(key, text):
        # what the background review thread does once it finishes: dispatch the notice
        proc.engine._dispatch_notice(key, notice)
        return "ANSWER"

    monkeypatch.setattr(proc, "_run_turn", fake_turn)

    def msg():
        return InboundMessage(
            channel_id="qq-main",
            channel_type="qq",
            channel_subject=subj,
            content=[TextContent(text="hi")],
        )

    async def go() -> None:
        proc.manager = Mgr()
        proc._loop = asyncio.get_running_loop()
        async for ev in proc(msg()):
            for part in getattr(ev, "content", []) or []:
                text = str(getattr(part, "text", "") or "")
                if text:
                    order.append(("event", text))
        for _ in range(20):
            await asyncio.sleep(0.01)

    asyncio.run(go())
    events = [t for kind, t in order if kind == "event"]
    pushes = [t for kind, t in order if kind == "push"]
    assert events[0] == "ANSWER" and notice not in events[0]  # reply carries no notice
    assert pushes == [notice]  # …it arrives as its own message
    assert order.index(("event", "ANSWER")) < order.index(("push", notice))


def test_background_review_thread_inherits_profile_secret_scope(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import threading

    from agent3.core import profile_scope, secret_scope
    from agent3.core.self_review import ReviewOutcome

    eng = TurnEngine(model="m", output_dir=tmp_path / "runs", security="off", self_review=True)
    done = threading.Event()
    seen: list[str] = []

    def _fake_review(key, ws, messages):
        seen.append(secret_scope.get_secret("PROFILE_ONLY_KEY"))
        return ReviewOutcome()

    monkeypatch.setattr(eng, "_run_review", _fake_review)
    monkeypatch.setattr(eng, "_finish_review", lambda *a, **k: done.set())
    with profile_scope.profile_scope(
        "work", tmp_path / "work", {"PROFILE_ONLY_KEY": "from-profile"}
    ):
        eng._maybe_self_review("s:bg", tmp_path / "ws", 1, [], inline=False)
    assert done.wait(2.0)
    assert seen == ["from-profile"]
