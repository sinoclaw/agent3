"""Packaging gate: every third-party import in src/agent3 must be declared in pyproject."""

from __future__ import annotations

import ast
import re
import sys
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
# import name -> distribution name ('' = vendored / not a distribution)
MODULE_TO_DIST = {
    "yaml": "pyyaml",
    "PIL": "pillow",
    "edge_tts": "edge-tts",
    "octop_gateway": "octop-gateway",
    "hindsight_client": "hindsight-client",
    "hindsight_client_api": "hindsight-client",
    "langchain_openai": "langchain-openai",
    "langchain_core": "langchain-core",
    "harness2": "",
    "acp": "agent-client-protocol",
    "cognition": "polycog-cognition",
    "pydantic_ai": "pydantic-ai-slim",
    "swerex": "swe-rex",
    "docx": "python-docx",
    "pptx": "python-pptx",
}


def _imported_modules(path: Path) -> set[str]:
    mods: set[str] = set()
    tree = ast.parse(path.read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                mods.add(alias.name.split(".")[0])
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
            mods.add(node.module.split(".")[0])
    return mods


def _declared() -> set[str]:
    doc = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    proj = doc["project"]
    specs = list(proj.get("dependencies") or [])
    for extra in (proj.get("optional-dependencies") or {}).values():
        specs.extend(extra)
    names: set[str] = set()
    for spec in specs:
        name = re.split(r"[<>=!~\[\s]", spec, maxsplit=1)[0].strip().lower().replace("_", "-")
        if name:
            names.add(name)
    return names


def test_every_third_party_import_is_declared() -> None:
    declared = _declared()
    stdlib = set(sys.stdlib_module_names) | {"__future__"}
    missing: dict[str, set[str]] = {}
    for p in sorted((ROOT / "src" / "agent3").rglob("*.py")):
        for mod in _imported_modules(p):
            if mod in stdlib or mod in {"agent3", "__future__"}:
                continue
            dist = MODULE_TO_DIST.get(mod, mod.replace("_", "-").lower())
            if not dist:  # vendored
                continue
            if dist not in declared:
                missing.setdefault(dist, set()).add(f"{p.name}:{mod}")
    assert not missing, f"undeclared third-party imports: {missing}"


def test_pyproject_has_console_script_and_ruff_gate() -> None:
    doc = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    assert doc["project"]["scripts"]["agent3"] == "agent3.cli:main"
    assert doc["tool"]["ruff"]["line-length"] == 100


def test_default_self_dir_falls_back_to_the_installed_copy(monkeypatch, tmp_path) -> None:
    """A wheel install has no repo checkout: config must resolve <prefix>/share/agent3/self."""
    from agent3.infra import config

    monkeypatch.delenv("AGENT3_SELF_DIR", raising=False)
    assert config._default_self_dir() == config.REPO_ROOT / "self"

    monkeypatch.setenv("AGENT3_SELF_DIR", str(tmp_path))
    assert config._default_self_dir() == tmp_path

    monkeypatch.delenv("AGENT3_SELF_DIR")
    monkeypatch.setattr(config, "REPO_ROOT", tmp_path / "no-checkout")
    monkeypatch.setattr(sys, "prefix", str(tmp_path / "prefix"))
    assert config._default_self_dir() == tmp_path / "prefix" / "share" / "agent3" / "self"


def test_wheel_ships_the_vendored_harness_and_self_data() -> None:
    doc = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    data_files = doc["tool"]["setuptools"]["data-files"]
    shipped = {path for paths in data_files.values() for path in paths}
    assert "self/*.md" in shipped  # systemprompt.md, SOUL.md, USER.md
    assert any(p.startswith("skills/") for p in shipped)
    # every skill directory in the repo-level bundled source must be covered by a glob
    assert (ROOT / "skills").is_dir()
    for skill in sorted((ROOT / "skills").iterdir()):
        if skill.is_dir():
            assert f"skills/{skill.name}/*" in shipped, skill.name
    package_dir = doc["tool"]["setuptools"]["package-dir"]
    assert package_dir["harness2"] == "third_party/harness2/harness2"
    where = doc["tool"]["setuptools"]["packages"]["find"]["where"]
    assert "third_party/harness2" in where
