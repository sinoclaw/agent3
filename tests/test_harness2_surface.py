"""Harness² deepagents prompt advertises the plugin/hook editable surface."""

from __future__ import annotations


def test_deepagents_prompt_lists_plugins_and_hooks() -> None:
    from harness2.core import prompts

    st = prompts._SURFACE_TEXTS["deepagents"]
    assert "plugin/<name>.py" in st.surface_md and "hooks.json" in st.surface_md
    assert "register(api)" in st.surface_md
    assert "AGENT3_PLUGIN_TOOLS=1" in st.surface_md
    assert "plugin/<name>.py" in st.inv and "hooks.json" in st.inv


def test_deepagents_validation_requires_plugin_register_and_hook_scripts() -> None:
    import json

    import pytest
    from harness2.core import tree

    from agent3.core.surface import DEEPAGENTS_SURFACE

    hooks = json.dumps(
        {
            "hooks": {
                "PreToolUse": [
                    {
                        "matcher": "write_file",
                        "hooks": [{"type": "command", "command": "python3 scripts/guard.py"}],
                    }
                ]
            }
        }
    )
    with pytest.raises(ValueError, match="register"):
        tree.validate(
            DEEPAGENTS_SURFACE,
            {"systemprompt.md": "prompt", "plugin/nope.py": "x = 1\n"},
        )
    with pytest.raises(ValueError, match=r"scripts/guard\.py"):
        tree.validate(
            DEEPAGENTS_SURFACE,
            {"systemprompt.md": "prompt", "hooks.json": hooks},
        )
    ok = tree.validate(
        DEEPAGENTS_SURFACE,
        {
            "systemprompt.md": "prompt",
            "hooks.json": hooks,
            "scripts/guard.py": "print('{}')\n",
            "plugin/guard.py": "def register(api):\n    pass\n",
        },
    )
    assert ok["plugins"] == 1 and ok["hooks"] == 1


def test_validate_plugin_sources_rejects_invalid_harness_plugins() -> None:
    from agent3.core import plugins as PL

    bad_anchor = PL.validate_plugin_sources(
        {
            "plugin/x.py": (
                "class M:\n"
                "    def wrap_tool_call(self, request, handler):\n"
                "        return handler(request)\n"
                "def register(api):\n"
                "    api.register_middleware(M(), default_on=True, anchor='outermost')\n"
            )
        }
    )
    assert not bad_anchor.ok and any("reserved" in e for e in bad_anchor.errors)

    bad_hooks = PL.validate_plugin_sources({"hooks.json": "{}"})
    assert not bad_hooks.ok

    ok = PL.validate_plugin_sources(
        {
            "plugin/x.py": "def register(api):\n    pass\n",
            "hooks.json": '{"hooks": {"PreToolUse": [{"hooks": [{"type": "command", "command": "true"}]}]}}',
        }
    )
    assert ok.ok
