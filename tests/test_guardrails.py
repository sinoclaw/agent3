"""Guardrails: repo gates exist, and the security floor cannot silently be loosened."""

from __future__ import annotations

import os
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def test_repo_gate_files_exist() -> None:
    assert (ROOT / "AGENTS.md").is_file(), "AGENTS.md rules file missing"
    hook = ROOT / ".githooks" / "pre-commit"
    assert hook.is_file(), "pre-commit gate missing"
    assert os.access(hook, os.X_OK), "pre-commit gate not executable"
    ci = ROOT / ".github" / "workflows" / "ci.yml"
    assert ci.is_file(), "CI workflow missing"
    ci_text = ci.read_text(encoding="utf-8")
    assert "pytest" in ci_text and "ruff" in ci_text


def test_agents_md_states_the_hard_rules() -> None:
    text = (ROOT / "AGENTS.md").read_text(encoding="utf-8")
    for phrase in ("pytest", "scripts/install-hooks.sh", "security.py", "--no-verify"):
        assert phrase in text, phrase


def test_system_mode_floor_is_intact() -> None:
    from agent3.core.security import SecurityPolicy

    p = SecurityPolicy(mode="system", workspace=ROOT)
    for cmd in (
        "rm -rf /",
        "rm -rf /*",
        "rm -rf ~",
        "mkfs.ext4 /dev/sdb",
        "dd if=/dev/zero of=/dev/sda",
        "shutdown -h now",
        ":(){ :|:& };:",
    ):
        assert p.check("execute", {"command": cmd})[0] == "deny", cmd
    for cmd in ("sudo id", "chmod 600 /etc/x", "systemctl restart nginx", "rm -rf /tmp/x"):
        assert p.check("execute", {"command": cmd})[0] == "ask", cmd
    # ordinary commands stay allowed (system mode is not a whitelist)
    assert p.check("execute", {"command": "ls -la /root"})[0] == "allow"


def test_standard_mode_still_restricted() -> None:
    from agent3.core.security import SecurityPolicy

    p = SecurityPolicy(mode="standard", workspace=ROOT, extra_paths=[ROOT])
    assert p.check("execute", {"command": "curl http://example.com"})[0] == "deny"
    assert p.check("execute", {"command": "ls /etc"})[0] == "ask"
    assert p.check("execute", {"command": "ls tests"})[0] == "allow"


def test_gates_use_repo_root_pytest_scope() -> None:
    """Both pre-commit and CI must collect the same root testpaths (tests + harness2)."""
    hook = (ROOT / ".githooks" / "pre-commit").read_text(encoding="utf-8")
    assert "-m pytest -q tests" not in hook
    assert '-m pytest "${PYTEST_ARGS[@]}"' in hook
    assert "PYTEST_ARGS=(-q)" in hook
    ci = (ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
    assert "pytest -q tests" not in ci
    assert "pytest -q --cov=agent3" in ci
    pyproject = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
    assert 'testpaths = ["tests", "third_party/harness2/tests"]' in pyproject


def test_hook_and_ci_both_gate_ruff_format() -> None:
    """A format gate that lives only in CI lands red commits (v0.88.2)."""
    hook = (ROOT / ".githooks" / "pre-commit").read_text(encoding="utf-8")
    assert "ruff format --check src tests" in hook
    ci = (ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
    assert "ruff format --check src tests" in ci
