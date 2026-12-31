from __future__ import annotations

import subprocess
from pathlib import Path

from agent3.core.coding_context import (
    collect_coding_context,
    render_coding_context,
)
from agent3.core.substrate import build_system_prompt


def test_non_code_workspace_is_ignored(tmp_path: Path) -> None:
    ws = tmp_path / "ws"
    ws.mkdir()
    (ws / "README.md").write_text("# notes\n", encoding="utf-8")
    (ws / "skills" / "x").mkdir(parents=True)
    (ws / "skills" / "x" / "SKILL.md").write_text("---\nname: x\n---\n", encoding="utf-8")
    assert collect_coding_context(ws) is None
    assert render_coding_context(None) == ""


def test_python_project_context_files_and_verify(tmp_path: Path) -> None:
    ws = tmp_path / "proj"
    ws.mkdir()
    (ws / "pyproject.toml").write_text(
        "[tool.pytest.ini_options]\n[tool.ruff]\nline-length = 100\n", encoding="utf-8"
    )
    (ws / "tests").mkdir()
    (ws / "AGENTS.md").write_text(
        "Always run pytest and ruff before committing.\n", encoding="utf-8"
    )
    (ws / ".cursorrules").write_text("Use 4 spaces.\n", encoding="utf-8")
    info = collect_coding_context(ws)
    assert info is not None
    assert "pyproject.toml" in info["markers"]
    assert info["package_manager"] == "pip"
    assert "python -m pytest -q" in info["verify_commands"]
    assert "ruff check ." in info["verify_commands"]
    names = [n for n, _ in info["context_files"]]
    assert names == ["AGENTS.md", ".cursorrules"]
    block = render_coding_context(info)
    assert "## Coding workspace context" in block
    assert "Always run pytest and ruff" in block
    assert "python -m pytest -q" in block
    prompt = build_system_prompt(ws, coding_context=block)
    assert "## Coding workspace context" in prompt


def test_node_project_package_manager_and_makefile(tmp_path: Path) -> None:
    ws = tmp_path / "web"
    ws.mkdir()
    (ws / "package.json").write_text(
        '{"scripts": {"test": "vitest", "lint": "eslint .", "build": "vite build"}}',
        encoding="utf-8",
    )
    (ws / "pnpm-lock.yaml").write_text("lockfileVersion: 9\n", encoding="utf-8")
    (ws / "Makefile").write_text("test:\n\techo test\ncheck:\n\techo check\n", encoding="utf-8")
    info = collect_coding_context(ws)
    assert info is not None
    assert info["package_manager"] == "pnpm"
    assert "pnpm run test" in info["verify_commands"]
    assert "pnpm run lint" in info["verify_commands"]
    assert "make test" in info["verify_commands"]
    assert "make check" in info["verify_commands"]
    assert "AGENTS.md" not in render_coding_context(info)


def test_git_state_is_reported(tmp_path: Path) -> None:
    ws = tmp_path / "repo"
    ws.mkdir()
    (ws / "app.py").write_text("print('hi')\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(ws), "init", "-q"], check=True)
    subprocess.run(["git", "-C", str(ws), "config", "user.email", "t@example.com"], check=True)
    subprocess.run(["git", "-C", str(ws), "config", "user.name", "t"], check=True)
    subprocess.run(["git", "-C", str(ws), "add", "app.py"], check=True)
    subprocess.run(["git", "-C", str(ws), "commit", "-q", "-m", "init"], check=True)
    info = collect_coding_context(ws)
    assert info is not None and info["has_git"] and info["has_code"]
    assert "Git:" in render_coding_context(info)
    assert info["git"] and "clean" in info["git"]
