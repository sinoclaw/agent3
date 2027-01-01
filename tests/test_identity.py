"""Identity files (SOUL/PERSONALITY/USER): prepended verbatim, outside the optimisable surface."""

from __future__ import annotations

from pathlib import Path

from agent3.core.identity import IDENTITY_FILES, MAX_IDENTITY_CHARS, identity_block
from agent3.core.substrate import build_system_prompt, compose_system_prompt


def test_no_identity_files_leaves_prompt_unchanged(tmp_path: Path) -> None:
    (tmp_path / "systemprompt.md").write_text("You are an agent.\n", encoding="utf-8")
    assert identity_block(tmp_path) == ""
    assert compose_system_prompt(tmp_path) == "You are an agent."
    assert build_system_prompt(tmp_path).strip() == "You are an agent."


def test_identity_files_prepend_in_order_and_labels(tmp_path: Path) -> None:
    (tmp_path / "systemprompt.md").write_text("HARNESS PROMPT", encoding="utf-8")
    (tmp_path / "SOUL.md").write_text("我是安安，爸爸是陈正一。", encoding="utf-8")
    (tmp_path / "PERSONALITY.md").write_text("回答保持简洁。", encoding="utf-8")
    (tmp_path / "USER.md").write_text("爸爸偏好：结果导向。", encoding="utf-8")
    (tmp_path / "MEMORY.md").write_text(
        "常驻约定：先看日志。", encoding="utf-8"
    )  # ignored: Hindsight owns memory
    block = identity_block(tmp_path)
    labels = [f"# {label} ({fn})" for fn, label in IDENTITY_FILES]
    assert all(lbl in block for lbl in labels)
    assert [block.index(lbl) for lbl in labels] == sorted(block.index(lbl) for lbl in labels)
    prompt = build_system_prompt(tmp_path)
    assert prompt.startswith("# Identity / soul (SOUL.md)")
    assert prompt.index("我是安安") < prompt.index("HARNESS PROMPT")
    assert "爸爸偏好：结果导向" in prompt
    assert "常驻约定：先看日志" not in prompt
    assert "回答保持简洁" in prompt


def test_identity_block_skips_empty_bad_and_truncates(tmp_path: Path) -> None:
    (tmp_path / "SOUL.md").write_text("   \n", encoding="utf-8")
    (tmp_path / "USER.md").mkdir()  # a directory, not a file
    assert identity_block(tmp_path) == ""
    (tmp_path / "SOUL.md").write_text("x" * (MAX_IDENTITY_CHARS + 200), encoding="utf-8")
    block = identity_block(tmp_path)
    assert len(block) <= MAX_IDENTITY_CHARS and block.endswith("…(identity truncated)")
    # custom cap
    (tmp_path / "SOUL.md").write_text("y" * 100, encoding="utf-8")
    small = identity_block(tmp_path, max_chars=60)
    assert len(small) <= 60 and small.endswith("…(identity truncated)")


def test_workspace_seed_adds_new_self_files_but_never_overwrites(tmp_path: Path) -> None:
    from agent3.core.turn_engine import TurnEngine

    self_dir = tmp_path / "self"
    self_dir.mkdir()
    (self_dir / "systemprompt.md").write_text("base", encoding="utf-8")
    eng = TurnEngine(model="m", output_dir=tmp_path / "runs", self_dir=self_dir)
    ws = eng.workspace_for("s:1")
    assert (ws / "SOUL.md").exists() is False  # genuinely absent before the self file existed
    (self_dir / "SOUL.md").write_text("SOUL-V1", encoding="utf-8")
    ws2 = eng.workspace_for("s:1")
    assert (ws2 / "SOUL.md").read_text(
        encoding="utf-8"
    ) == "SOUL-V1"  # added to an existing workspace
    (ws2 / "SOUL.md").write_text("local edit", encoding="utf-8")
    eng.workspace_for("s:1")
    assert (ws2 / "SOUL.md").read_text(encoding="utf-8") == "local edit"  # never overwrites edits
