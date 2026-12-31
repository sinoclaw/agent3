"""Prompt regression gate: harness sections/clauses, skills table hygiene, CLI exit codes."""

from __future__ import annotations

from pathlib import Path

import pytest

from agent3.cli.promptcheck import cmd_prompt_check
from agent3.core import prompt_check as pc
from agent3.core.substrate import build_system_prompt
from agent3.infra.config import REPO_ROOT

GOOD_PROMPT = """\
You are agent³.

## Your harness (this is editable by you)
Edit with write_file.

## Your own source code
The repo is at /data/agent3.

## Restarting the gateway (never from the shell)
Never run `systemctl restart agent3-gateway` — call the request_restart tool.
"""


def _skill(name: str, description: str = "A short lesson", body: str = "# Body\n" * 20) -> str:
    return f"---\nname: {name}\ndescription: {description}\n---\n{body}"


def _tree(root: Path, prompt: str = GOOD_PROMPT) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    (root / "systemprompt.md").write_text(prompt, encoding="utf-8")
    (root / "skills" / "demo" / "").mkdir(parents=True, exist_ok=True)
    (root / "skills" / "demo" / "SKILL.md").write_text(_skill("demo"), encoding="utf-8")
    return root


def test_shipped_self_harness_passes() -> None:
    report = pc.check_paths([REPO_ROOT / "self"])
    assert report.errors == []
    assert report.ok
    prompt = build_system_prompt(REPO_ROOT / "self")
    for section in pc.REQUIRED_SECTIONS:
        assert section in prompt
    for clause in pc.REQUIRED_CLAUSES:
        assert clause in prompt


def test_missing_section_and_clause_are_reported(tmp_path: Path) -> None:
    tree = _tree(
        tmp_path / "t", prompt="You are agent³.\n## Your harness (this is editable by you)\n"
    )
    report = pc.check_paths([tree])
    assert not report.ok
    assert any("missing section" in e for e in report.errors)
    assert any("missing clause" in e for e in report.errors)


def test_skill_table_rules(tmp_path: Path) -> None:
    tree = _tree(tmp_path / "t")
    skills = tree / "skills"
    (skills / "demo" / "SKILL.md").write_text(_skill("other"), encoding="utf-8")
    (skills / "long-desc").mkdir()
    (skills / "long-desc" / "SKILL.md").write_text(_skill("long-desc", "x" * 61), encoding="utf-8")
    (skills / "empty-body").mkdir()
    (skills / "empty-body" / "SKILL.md").write_text(_skill("empty-body", body=""), encoding="utf-8")
    report = pc.check_paths([tree])
    assert any("!= directory name" in e for e in report.errors)
    assert any("max 60" in e for e in report.errors)
    assert any("empty-body" in w for w in report.warnings)


def test_nested_shadow_library_is_an_error(tmp_path: Path) -> None:
    lib = tmp_path / "lib"
    (lib / "skills" / "demo").mkdir(parents=True)
    (lib / "skills" / "demo" / "SKILL.md").write_text(_skill("demo"), encoding="utf-8")
    (lib / "real").mkdir()
    (lib / "real" / "SKILL.md").write_text(_skill("real"), encoding="utf-8")
    report = pc.check_paths([lib])
    assert any("nested skills directory" in e for e in report.errors)
    assert any("misplaced skill file" in e for e in report.errors)


def test_duplicate_skill_names_are_an_error(tmp_path: Path) -> None:
    lib = tmp_path / "lib"
    for parent in ("a", "b"):
        (lib / parent).mkdir(parents=True)
        (lib / parent / "SKILL.md").write_text(_skill("same"), encoding="utf-8")
    report = pc.check_paths([lib])
    assert any("duplicate skill name" in e for e in report.errors)


def test_cli_exit_codes(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    good = _tree(tmp_path / "good")
    bad = _tree(tmp_path / "bad", prompt="nothing useful here\n")
    assert cmd_prompt_check([str(good)]) == 0
    assert "prompt 回归检查通过" in capsys.readouterr().out
    assert cmd_prompt_check([str(bad)]) == 1
    assert "✗" in capsys.readouterr().out
    assert cmd_prompt_check([str(bad), "--json"]) == 1
    assert '"ok": false' in capsys.readouterr().out
