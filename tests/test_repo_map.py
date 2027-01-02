"""Tests for the bounded project-wide repo map / symbol outline."""

from __future__ import annotations

from pathlib import Path

from agent3.core.repo_map import build_repo_map, collect_repo_symbols


def test_python_and_js_symbols_and_skips(tmp_path: Path) -> None:
    (tmp_path / "pkg").mkdir()
    (tmp_path / "pkg" / "mod.py").write_text(
        "class Foo:\n    def method(self):\n        pass\n\ndef top(x):\n    return x\n",
        encoding="utf-8",
    )
    (tmp_path / "web").mkdir()
    (tmp_path / "web" / "app.ts").write_text(
        "export async function loadUser() {}\nclass Store {}\n", encoding="utf-8"
    )
    (tmp_path / "node_modules").mkdir()
    (tmp_path / "node_modules" / "dep.js").write_text("function nope() {}\n", encoding="utf-8")
    syms = collect_repo_symbols(tmp_path)
    names = {(s["file"], s["name"], s["kind"]) for s in syms}
    assert ("pkg/mod.py", "Foo", "class") in names
    assert ("pkg/mod.py", "method", "def") in names
    assert ("pkg/mod.py", "top", "def") in names
    assert ("web/app.ts", "loadUser", "function") in names
    assert ("web/app.ts", "Store", "class") in names
    assert all("node_modules" not in s["file"] for s in syms)


def test_repo_map_query_and_limit(tmp_path: Path) -> None:
    (tmp_path / "a.py").write_text(
        "def alpha():\n    pass\n\ndef beta():\n    pass\n", encoding="utf-8"
    )
    out = build_repo_map(tmp_path)
    assert "repo_map: 2/2 symbol(s)" in out and "def alpha" in out and "def beta" in out
    q = build_repo_map(tmp_path, query="alpha")
    assert "repo_map: 1/1 symbol(s) matching 'alpha'" in q and "alpha" in q and "beta" not in q
    lim = build_repo_map(tmp_path, limit=1)
    assert "repo_map: 1/2 symbol(s)" in lim and "more" in lim
