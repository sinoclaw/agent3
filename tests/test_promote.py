"""Harness promotion: three-way merge of a chosen harness back onto a live tree."""

from __future__ import annotations

import json
from pathlib import Path

from agent3.cli.harness import cmd_harness, resolve_source
from agent3.core import promote as pr
from agent3.core.surface import DEEPAGENTS_SURFACE as SURFACE

GOOD_PROMPT = """\
You are agent³.

## Your harness (this is editable by you)
Edit with write_file.

## Your own source code
The repo is at /data/agent3.

## Restarting the gateway (never from the shell)
Never run `systemctl restart agent3-gateway` — call the request_restart tool.
"""

SKILL = "---\nname: demo\ndescription: A short lesson\n---\n" + ("# Body\n" * 20)


def _tree(root: Path, prompt: str = GOOD_PROMPT, files: dict[str, str] | None = None) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    (root / "systemprompt.md").write_text(prompt, encoding="utf-8")
    (root / "skills" / "demo").mkdir(parents=True, exist_ok=True)
    (root / "skills" / "demo" / "SKILL.md").write_text(SKILL, encoding="utf-8")
    for rel, text in (files or {}).items():
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")
    return root


def test_apply_edit_lands_on_a_longer_target() -> None:
    base = "a\nb\nc\n"
    chosen = "a\nb2\nc\n"
    target = "preface\n" + base + "tail\n"
    assert pr.apply_edit(base, chosen, target) == "preface\na\nb2\nc\ntail\n"


def test_apply_edit_returns_none_when_the_context_is_gone() -> None:
    assert pr.apply_edit("a\nb\nc\n", "a\nb2\nc\n", "something else entirely\n") is None


def test_plan_actions_add_replace_merge_conflict(tmp_path: Path) -> None:
    steps = "one\ntwo\nthree\n"
    base = _tree(tmp_path / "base", files={"scripts/steps.py": steps})
    chosen = _tree(
        tmp_path / "chosen",
        prompt=GOOD_PROMPT + "\nExtra rule.\n",
        files={"scripts/steps.py": "one\nTWO\nthree\n", "scripts/helper.py": "print('hi')\n"},
    )
    # the target moved its copy of steps.py on: the edit still lands, the local line stays
    target = _tree(
        tmp_path / "target",
        prompt=GOOD_PROMPT,
        files={"scripts/steps.py": "one\ntwo\nthree\nlocal\n"},
    )
    plan = pr.build_plan(SURFACE, base, chosen, target)
    by_rel = {f.rel: f for f in plan.files}
    assert by_rel["scripts/helper.py"].action == "add"
    assert by_rel["systemprompt.md"].action == "replace"
    assert by_rel["scripts/steps.py"].action == "merge"
    assert by_rel["scripts/steps.py"].content == "one\nTWO\nthree\nlocal\n"
    assert plan.conflicts == []


def test_target_divergence_becomes_a_conflict_not_an_overwrite(tmp_path: Path) -> None:
    base = _tree(tmp_path / "base")
    chosen = _tree(tmp_path / "chosen", prompt=GOOD_PROMPT + "\nExtra rule.\n")
    target = _tree(tmp_path / "target", prompt="Something I wrote myself.\n")
    plan = pr.build_plan(SURFACE, base, chosen, target)
    conflict = next(f for f in plan.files if f.rel == "systemprompt.md")
    assert conflict.action == "conflict"
    assert plan.writes == []
    assert "Extra rule." in conflict.diff


def test_cli_is_a_dry_run_until_yes_and_writes_a_backup(
    tmp_path: Path, monkeypatch: object
) -> None:
    _tree(tmp_path / "base")
    chosen = _tree(
        tmp_path / "chosen",
        prompt=GOOD_PROMPT + "\nExtra rule.\n",
        files={"scripts/helper.py": "print('hi')\n"},
    )
    target = _tree(tmp_path / "target")
    home = tmp_path / "home"

    from agent3.infra import config

    monkeypatch.setattr(config, "agent3_home", lambda: home)  # type: ignore[attr-defined]
    before = (target / "systemprompt.md").read_text(encoding="utf-8")

    assert cmd_harness(["promote", str(chosen), "--to", str(target)]) == 0
    assert (target / "systemprompt.md").read_text(encoding="utf-8") == before
    assert not (target / "scripts" / "helper.py").exists()

    assert cmd_harness(["promote", str(chosen), "--to", str(target), "--yes"]) == 0
    assert "Extra rule." in (target / "systemprompt.md").read_text(encoding="utf-8")
    assert (target / "scripts" / "helper.py").is_file()
    backups = list((home / "harness_backups").glob("target-*"))
    assert len(backups) == 1
    assert (backups[0] / "systemprompt.md").read_text(encoding="utf-8") == before
    # a second promote is a no-op
    assert cmd_harness(["promote", str(chosen), "--to", str(target), "--yes"]) == 0
    assert len(list((home / "harness_backups").glob("target-*"))) == 1


def test_prompt_check_gate_blocks_a_broken_promotion(tmp_path: Path, monkeypatch: object) -> None:
    _tree(tmp_path / "base")
    chosen = _tree(tmp_path / "chosen", prompt="You are an agent. Write answer.txt.\n")
    target = _tree(tmp_path / "target")
    home = tmp_path / "home"

    from agent3.infra import config

    monkeypatch.setattr(config, "agent3_home", lambda: home)  # type: ignore[attr-defined]
    assert cmd_harness(["promote", str(chosen), "--to", str(target), "--yes"]) == 2
    assert (target / "systemprompt.md").read_text(encoding="utf-8").startswith("You are agent³.")
    assert not list(home.glob("harness_backups/*"))


def test_promote_preview_says_whether_an_optimized_tree_can_be_promoted(tmp_path: Path) -> None:
    """The optimize report previews the promote gate, not just the score."""
    from agent3.cli.bench import _promote_preview

    base = _tree(tmp_path / "base")
    chosen = _tree(tmp_path / "chosen", prompt=GOOD_PROMPT + "\nExtra rule.\n")
    target = _tree(tmp_path / "target")

    gate = _promote_preview(SURFACE, base, chosen, target)
    assert gate is not None and gate["ok"] is True
    assert gate["actions"] == {"systemprompt.md": "replace"}

    # a skill description longer than the skills table allows is refused by the same gate
    long_desc = "---\nname: demo\ndescription: " + "x" * 90 + "\n---\n" + ("# Body\n" * 20)
    bad = _tree(tmp_path / "bad", files={"skills/demo/SKILL.md": long_desc})
    gate = _promote_preview(SURFACE, base, bad, target)
    assert gate is not None and gate["ok"] is False
    assert any("description is" in e for e in gate["errors"])

    # target diverged from the base the optimization started from: conflict, not a quiet merge
    diverged = _tree(tmp_path / "diverged", prompt="totally different\n")
    gate = _promote_preview(SURFACE, base, chosen, diverged)
    assert gate is not None and gate["ok"] is False
    assert gate["conflicts"] == ["systemprompt.md"]


def test_resolve_source_from_an_optimize_root(tmp_path: Path) -> None:
    root = tmp_path / "opt"
    harness = root / "runs" / "agent3-eval-deepagents-agg1" / "t1" / "harnesses" / "agg1"
    base = harness.parent / "base"
    _tree(base)
    _tree(harness)
    (root / "optimize.json").write_text(
        json.dumps({"rows": [{"task": "t1", "chosen_label": "agg1"}]}), encoding="utf-8"
    )
    src, bas = resolve_source(root)
    assert src == harness
    assert bas == base
    src2, _ = resolve_source(harness)
    assert src2 == harness


def test_resolve_source_rejects_ambiguous_labels(tmp_path: Path) -> None:
    root = tmp_path / "opt"
    (root / "runs").mkdir(parents=True)
    (root / "optimize.json").write_text(
        json.dumps(
            {
                "rows": [
                    {"task": "t1", "chosen_label": "agg1"},
                    {"task": "t2", "chosen_label": "agg2"},
                ]
            }
        ),
        encoding="utf-8",
    )
    try:
        resolve_source(root)
    except ValueError as exc:
        assert "--task" in str(exc)
    else:  # pragma: no cover - the call must raise
        raise AssertionError("expected ValueError")


def test_only_filter_limits_the_promotion(tmp_path: Path, monkeypatch: object) -> None:
    _tree(tmp_path / "base")
    chosen = _tree(
        tmp_path / "chosen",
        prompt=GOOD_PROMPT + "\nExtra rule.\n",
        files={"scripts/helper.py": "print('hi')\n"},
    )
    target = _tree(tmp_path / "target")
    home = tmp_path / "home"

    from agent3.infra import config

    monkeypatch.setattr(config, "agent3_home", lambda: home)  # type: ignore[attr-defined]
    assert (
        cmd_harness(["promote", str(chosen), "--to", str(target), "--only", "scripts/*", "--yes"])
        == 0
    )
    assert (target / "scripts" / "helper.py").is_file()
    assert "Extra rule." not in (target / "systemprompt.md").read_text(encoding="utf-8")
