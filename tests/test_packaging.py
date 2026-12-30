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
    "langchain_openai": "langchain-openai",
    "langchain_core": "langchain-core",
    "harness2": "",
    "acp": "agent-client-protocol",
    "cognition": "polycog-cognition",
    "pydantic_ai": "pydantic-ai-slim",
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
        name = re.split(r"[<>=!~\[\s]", spec, 1)[0].strip().lower().replace("_", "-")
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
