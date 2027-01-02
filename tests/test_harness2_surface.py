"""Harness² deepagents prompt advertises the plugin/hook editable surface."""

from __future__ import annotations


def test_deepagents_prompt_lists_plugins_and_hooks() -> None:
    from harness2.core import prompts

    st = prompts._SURFACE_TEXTS["deepagents"]
    assert "plugin/<name>.py" in st.surface_md and "hooks.json" in st.surface_md
    assert "register(api)" in st.surface_md
    assert "AGENT3_PLUGIN_TOOLS=1" in st.surface_md
    assert "plugin/<name>.py" in st.inv and "hooks.json" in st.inv
