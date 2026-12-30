"""Tests for the memory wiring in the system prompt (no network)."""

from __future__ import annotations

from pathlib import Path

from agent3.core.substrate import MEMORY_NOTE, build_system_prompt


def test_system_prompt_appends_memory_note_and_context(tmp_path: Path) -> None:
    (tmp_path / "systemprompt.md").write_text("You are an agent.\n", encoding="utf-8")
    plain = build_system_prompt(tmp_path)
    assert plain.strip() == "You are an agent."

    with_tools = build_system_prompt(tmp_path, tools=[object()])
    assert MEMORY_NOTE.strip() in with_tools
    assert "memory_recall" in with_tools

    with_mem = build_system_prompt(
        tmp_path, tools=[object()], memory_context="- 事实: agent³ 记忆用 Hindsight"
    )
    assert "Recalled long-term memory" in with_mem
    assert "Hindsight" in with_mem
