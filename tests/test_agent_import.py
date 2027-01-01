"""External agent import + per-profile import-sync.json (sync-imports)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from agent3.cli.agent_import import cmd_import_agent
from agent3.infra import config


@pytest.fixture()
def profile_home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setenv("AGENT3_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("AGENT3_PROFILE", "demo")
    home = config.agent3_home()
    home.mkdir(parents=True, exist_ok=True)
    (home / "profile.yaml").write_text("name: demo\nmemory_bank: agent3-demo\n", encoding="utf-8")
    return home


def _make_claude(root: Path) -> Path:
    src = root / ".claude"
    (src / "skills" / "foo" / "scripts").mkdir(parents=True)
    (src / "CLAUDE.md").write_text("# Global rule\n\nAlways run tests.\n", encoding="utf-8")
    (src / "skills" / "foo" / "SKILL.md").write_text(
        "---\nname: foo\ndescription: foo skill\n---\n\nDo foo.\n", encoding="utf-8"
    )
    (src / "skills" / "foo" / "scripts" / "run.py").write_text("print(1)\n", encoding="utf-8")
    (src / "skills" / "foo" / ".env").write_text("LEAK=1\n", encoding="utf-8")
    (src / "skills" / "foo" / ".credentials.json").write_text("{}", encoding="utf-8")
    (src / "settings.json").write_text(
        json.dumps(
            {
                "mcpServers": {
                    "local": {
                        "command": "npx",
                        "args": ["-y", "srv"],
                        "env": {"SAFE": "1", "API_TOKEN": "secret-value"},
                    },
                    "web": {
                        "url": "http://127.0.0.1:9999/mcp",
                        "headers": {"Authorization": "Bearer secret", "X-Trace": "ok"},
                    },
                },
                "permissions": {"allow": ["Bash(ls:*)"], "deny": ["Bash(rm:*)"]},
            }
        ),
        encoding="utf-8",
    )
    (src.parent / ".claude.json").write_text(
        json.dumps({"mcpServers": {"extra": {"command": "echo"}}}), encoding="utf-8"
    )
    (src / ".credentials.json").write_text('{"token": "initial"}', encoding="utf-8")
    return src


def test_claude_import_sync_manifest_and_conflicts(
    tmp_path: Path,
    profile_home: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    from agent3.tools import memory

    calls: list[dict] = []
    monkeypatch.setattr(
        memory,
        "retain_text",
        lambda content, **kw: calls.append({"content": content, **kw}) or "saved",
    )
    src = _make_claude(tmp_path)
    manifest = profile_home / "import-sync.json"

    # preview/dry-run touches nothing
    assert cmd_import_agent(["claude-code", "--source", str(src), "--dry-run"]) == 0
    assert not manifest.exists()
    assert not (profile_home / "skills").exists()
    assert calls == []
    capsys.readouterr()

    assert cmd_import_agent(["claude-code", "--source", str(src), "--yes"]) == 0
    out = capsys.readouterr().out
    assert "stripped secret env/headers" in out
    assert "mcp.local.env.API_TOKEN" in out
    assert "mcp.web.headers.Authorization" in out
    entry = json.loads(manifest.read_text(encoding="utf-8"))["agents"]["claude-code"]
    assert entry["source"] == str(src.resolve())
    assert entry["imported_skills"] == ["foo"]
    assert entry["imported_mcp"] == ["extra", "local", "web"]
    assert entry["last_import"] > 0
    assert entry["digest"]
    assert entry["instructions_digest"]
    assert entry["skill_digests"]["foo"]

    skill_dir = profile_home / "skills" / "claude-code-imports" / "foo"
    assert (skill_dir / "SKILL.md").is_file()
    assert (skill_dir / "scripts" / "run.py").is_file()
    assert not (skill_dir / ".env").exists()
    assert not (skill_dir / ".credentials.json").exists()
    mcp = json.loads((profile_home / "mcp.json").read_text(encoding="utf-8"))["servers"]
    assert mcp["local"]["env"] == {"SAFE": "1"}
    assert mcp["web"]["headers"] == {"X-Trace": "ok"}
    assert mcp["extra"]["command"] == "echo"
    instructions = profile_home / "imports" / "claude-code" / "instructions.md"
    assert "Always run tests." in instructions.read_text(encoding="utf-8")
    assert len(calls) == 1
    assert calls[0]["bank_id"] == "agent3-demo"
    assert calls[0]["document_id"] == "import-agent-claude-code-instructions"
    assert calls[0]["update_mode"] == "replace"
    assert "import-agent" in calls[0]["tags"]

    # credential refresh alone never triggers sync
    (src / ".credentials.json").write_text('{"token": "rotated"}', encoding="utf-8")
    assert cmd_import_agent(["--sync"]) == 0
    out = capsys.readouterr().out
    assert "unchanged (digest match)" in out
    assert len(calls) == 1

    # source change updates instructions and skill; sync is prompt-free
    (src / "CLAUDE.md").write_text(
        "# Global rule\n\nAlways run tests.\nBe kind.\n", encoding="utf-8"
    )
    (src / "skills" / "foo" / "SKILL.md").write_text(
        "---\nname: foo\n---\n\nDo foo v2.\n", encoding="utf-8"
    )
    assert cmd_import_agent(["--sync"]) == 0
    capsys.readouterr()
    assert len(calls) == 2
    assert "Be kind." in calls[1]["content"]
    assert "Do foo v2." in (skill_dir / "SKILL.md").read_text(encoding="utf-8")
    entry2 = json.loads(manifest.read_text(encoding="utf-8"))["agents"]["claude-code"]
    assert entry2["digest"] != entry["digest"]

    # locally edited imported skill is preserved on sync unless --overwrite
    (skill_dir / "SKILL.md").write_text("my local custom edit\n", encoding="utf-8")
    (src / "skills" / "foo" / "SKILL.md").write_text(
        "---\nname: foo\n---\n\nDo foo v3.\n", encoding="utf-8"
    )
    assert cmd_import_agent(["--sync"]) == 0
    out = capsys.readouterr().out
    assert "modified locally" in out
    assert (skill_dir / "SKILL.md").read_text(encoding="utf-8") == "my local custom edit\n"
    assert cmd_import_agent(["--sync", "--overwrite"]) == 0
    assert "Do foo v3." in (skill_dir / "SKILL.md").read_text(encoding="utf-8")

    assert cmd_import_agent(["--status"]) == 0
    status = capsys.readouterr().out
    assert "claude-code:" in status
    assert str(src.resolve()) in status


def test_codex_and_cursor_plans_and_unsupported(
    tmp_path: Path,
    profile_home: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from agent3.tools import memory

    calls: list[dict] = []
    monkeypatch.setattr(
        memory,
        "retain_text",
        lambda content, **kw: calls.append({"content": content, **kw}) or "saved",
    )
    codex = tmp_path / ".codex"
    (codex / "memories").mkdir(parents=True)
    (codex / "skills" / "codexskill").mkdir(parents=True)
    (codex / "AGENTS.md").write_text("Codex rules\n", encoding="utf-8")
    (codex / "memories" / "note.md").write_text("Remember this.\n", encoding="utf-8")
    (codex / "skills" / "codexskill" / "SKILL.md").write_text("# skill\n", encoding="utf-8")
    (codex / "config.toml").write_text(
        '[mcp_servers.note]\ncommand = "notes-mcp"\nargs = ["--stdio"]\n'
        '[mcp_servers.note.env]\nSAFE = "yes"\nSECRET_KEY = "hidden"\n',
        encoding="utf-8",
    )
    assert cmd_import_agent(["codex", "--source", str(codex), "--yes"]) == 0
    instructions = profile_home / "imports" / "codex" / "instructions.md"
    text = instructions.read_text(encoding="utf-8")
    assert "Codex rules" in text and "Remember this." in text
    assert (profile_home / "skills" / "codex-imports" / "codexskill" / "SKILL.md").is_file()
    mcp = json.loads((profile_home / "mcp.json").read_text(encoding="utf-8"))["servers"]
    assert mcp["note"]["command"] == "notes-mcp"
    assert mcp["note"]["env"] == {"SAFE": "yes"}

    cursor = tmp_path / ".cursor"
    (cursor / "rules").mkdir(parents=True)
    (cursor / "skills" / "cat" / "cskill").mkdir(parents=True)
    (cursor / "AGENTS.md").write_text("Cursor agents\n", encoding="utf-8")
    (cursor / "rules" / "style.mdc").write_text(
        "---\ndescription: x\n---\n\nKeep lines short.\n", encoding="utf-8"
    )
    (cursor / "skills" / "cat" / "cskill" / "SKILL.md").write_text("# c\n", encoding="utf-8")
    (cursor / "mcp.json").write_text(
        json.dumps({"mcpServers": {"cur": {"url": "http://localhost:7/mcp"}}}),
        encoding="utf-8",
    )
    assert cmd_import_agent(["cursor", "--source", str(cursor), "--yes"]) == 0
    ctext = (profile_home / "imports" / "cursor" / "instructions.md").read_text(encoding="utf-8")
    assert "Cursor agents" in ctext
    assert "Keep lines short." in ctext
    assert "description:" not in ctext
    assert (profile_home / "skills" / "cursor-imports" / "cskill" / "SKILL.md").is_file()
    assert "cur" in json.loads((profile_home / "mcp.json").read_text(encoding="utf-8"))["servers"]
    assert len(calls) == 2

    assert cmd_import_agent(["unknown-agent", "--source", str(cursor), "--yes"]) == 2
    assert cmd_import_agent(["claude-code", "--source", str(tmp_path / "missing"), "--yes"]) == 1
    assert cmd_import_agent(["--sync", "claude-code"]) == 1
