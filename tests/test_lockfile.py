"""requirements.lock.txt must stay consistent with pyproject.toml."""

from __future__ import annotations

import tomllib
from pathlib import Path

from packaging.requirements import Requirement
from packaging.utils import canonicalize_name
from packaging.version import Version

ROOT = Path(__file__).resolve().parents[1]


def _pyproject() -> dict:
    return tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))


def _lock_lines() -> list[str]:
    text = (ROOT / "requirements.lock.txt").read_text(encoding="utf-8")
    return [line.strip() for line in text.splitlines() if line.strip() and not line.startswith("#")]


def _lock_pins() -> dict[str, Version]:
    pins: dict[str, Version] = {}
    for line in _lock_lines():
        name, sep, version = line.partition("==")
        assert sep, f"lock line is not a `name==version` pin: {line!r}"
        key = canonicalize_name(name)
        assert key not in pins, f"duplicate pin for {key} in requirements.lock.txt"
        pins[key] = Version(version)
    return pins


def _declared_requirements() -> list[Requirement]:
    project = _pyproject()["project"]
    specs = list(project["dependencies"])
    for extra in (project.get("optional-dependencies") or {}).values():
        specs.extend(extra)
    return [Requirement(spec) for spec in specs]


def test_lock_pins_are_wellformed_and_unique() -> None:
    pins = _lock_pins()
    assert len(pins) > 50, "lock file looks truncated"


def test_every_declared_dependency_is_locked_and_satisfied() -> None:
    pins = _lock_pins()
    missing: list[str] = []
    unsatisfied: list[str] = []
    for req in _declared_requirements():
        key = canonicalize_name(req.name)
        pinned = pins.get(key)
        if pinned is None:
            missing.append(f"{req.name} ({req})")
        elif req.specifier and pinned not in req.specifier:
            unsatisfied.append(f"{req} pinned at {pinned}")
    assert not missing, f"declared in pyproject.toml but missing from the lock: {missing}"
    assert not unsatisfied, f"lock pin violates the pyproject.toml constraint: {unsatisfied}"


def test_lock_header_matches_project_version() -> None:
    header = (ROOT / "requirements.lock.txt").read_text(encoding="utf-8").splitlines()[0]
    assert _pyproject()["project"]["version"] in header


def test_package_version_matches_project_version() -> None:
    """release.yml fails at tag time if __version__ drifts from pyproject — catch it in CI."""
    from agent3 import __version__

    assert __version__ == _pyproject()["project"]["version"]
