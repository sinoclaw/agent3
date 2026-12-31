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
    assert "60" in self_review.validate_skill_content(
        "demo-skill", _skill("demo-skill", "x" * 61)
    )
    secret = _skill("leaky", body="key sk-" + "a" * 30 + "\n")
    assert "credential" in self_review.validate_skill_content("leaky", secret)


def test_apply_actions_creates_patches_and_rejects_unsafe(tmp_path: Path) -> None:
    ws = tmp_path / "ws"
    home = tmp_path / "home_skills"
    (ws / "skills" / "existing").mkdir(parents=True)
    (ws / "skills" / "existing" / "SKILL.md").write_text(
        _skill("existing", body="# Old\nStep 1: old step.\n"), encoding="utf-8"
    )
    (home / "skills" / "existing").mkdir(parents=True)
    (home / "skills" / "existing" / "SKILL.md").write_text(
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
    assert "Step 1: new step." in (home / "skills" / "existing" / "SKILL.md").read_text()
    assert (ws / "skills" / "new-skill" / "SKILL.md").is_file()
    assert (home / "skills" / "new-skill" / "SKILL.md").is_file()
    assert not (tmp_path / "escape").exists()
    assert "patched" in self_review.notice_for(changes)
    assert self_review.notice_for([]) == ""


def test_run_review_with_fake_model(tmp_path: Path) -> None:
    class FakeModel:
        def invoke(self, messages):  # noqa: ANN001, ARG002
            payload = {"actions": [{"op": "create", "name": "learned", "content": _skill("learned")}]}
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
        def invoke(self, messages):  # noqa: ANN001, ARG002
            return SimpleNamespace(content='```json\n{"actions": []}\n```', usage_metadata={})

    outcome = self_review.run_review(
        model=FenceModel(), workspace=tmp_path / "ws", messages=[]
    )
    assert outcome.notice == "" and outcome.error == ""

    class BadModel:
        def invoke(self, messages):  # noqa: ANN001, ARG002
            raise RuntimeError("boom")

    bad = self_review.run_review(model=BadModel(), workspace=tmp_path / "ws", messages=[])
    assert bad.error.startswith("RuntimeError")
    assert bad.notice == ""


def test_turn_engine_appends_review_notice_and_counts_tokens(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    class FakeAgent:
        def invoke(self, payload, config=None):  # noqa: ANN001, ARG002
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

    class FakeReviewModel:
        calls = 0

        def invoke(self, messages):  # noqa: ANN001, ARG002
            FakeReviewModel.calls += 1
            payload = {"actions": [{"op": "create", "name": "turn-lesson", "content": _skill("turn-lesson")}]}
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
    eng._bare_models["m"] = FakeReviewModel()  # noqa: SLF001
    out = eng.run_turn("s:1", "hello")
    assert out.startswith("ANSWER")
    assert out.endswith("💾 Self-improvement review: Skill 'turn-lesson' created")
    ws = eng.workspace_for("s:1")
    assert (ws / "skills" / "turn-lesson" / "SKILL.md").is_file()
    assert (home_skills / "skills" / "turn-lesson" / "SKILL.md").is_file()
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
    eng_off._bare_models["m"] = FakeReviewModel()  # noqa: SLF001
    assert eng_off.run_turn("s:2", "hi") == "ANSWER"
    assert FakeReviewModel.calls == 0
