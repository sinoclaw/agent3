"""Tests for the agent³ security policy (pure classification, no network)."""

from __future__ import annotations

from pathlib import Path

from agent3.security import ALLOW, ASK, DENY, SecurityPolicy


def _policy(tmp_path: Path, **kw) -> SecurityPolicy:
    return SecurityPolicy(mode=kw.pop("mode", "standard"), workspace=tmp_path, **kw)


def test_dangerous_shell_is_denied(tmp_path: Path) -> None:
    p = _policy(tmp_path)
    for cmd in (
        "rm -rf /tmp/x",
        "sudo ls",
        "curl http://example.com",
        "cat /etc/shadow",
        "chmod 777 .",
        "systemctl restart nginx",
        "git push origin main",
        "ssh root@host",
        "cat ~/.ssh/id_rsa",
        "cat .git-credentials",
    ):
        decision, _ = p.check("execute", {"command": cmd})
        assert decision == DENY, cmd


def test_outside_workspace_path_needs_approval(tmp_path: Path) -> None:
    p = _policy(tmp_path)
    decision, reason = p.check("execute", {"command": "ls /etc"})
    assert decision == ASK and "/etc" in reason
    decision, _ = p.check("execute", {"command": "python3 /opt/evil.py"})
    assert decision == ASK


def test_allowed_shell_and_file_tools(tmp_path: Path) -> None:
    p = _policy(tmp_path)
    assert p.check("execute", {"command": "python3 scripts/summarize.py ledger.csv"})[0] == ALLOW
    assert p.check("execute", {"command": "ls -la"})[0] == ALLOW
    assert p.check("read_file", {"file_path": "/ledger.csv"})[0] == ALLOW
    assert p.check("write_file", {"file_path": "/answer.txt", "content": "x"})[0] == ALLOW
    assert p.check("write_file", {"file_path": "/../etc/passwd", "content": "x"})[0] == DENY


def test_strict_denies_shell_and_off_allows_everything(tmp_path: Path) -> None:
    strict = _policy(tmp_path, mode="strict")
    assert strict.check("execute", {"command": "ls"})[0] == DENY
    off = _policy(tmp_path, mode="off")
    assert off.check("execute", {"command": "rm -rf /"})[0] == ALLOW


def test_approver_resolves_ask_and_records_events(tmp_path: Path) -> None:
    p = _policy(tmp_path, approver=lambda tool, args, reason: True)
    decision, reason = p.decide("execute", {"command": "pip install requests"})
    assert decision == ALLOW and "approved" in reason
    assert p.events and p.events[-1]["decision"] == ALLOW

    denied = _policy(tmp_path)
    assert denied.decide("execute", {"command": "pip install requests"})[0] == DENY
    assert denied.events[-1]["decision"] == DENY


def test_unknown_tool_is_allowed_by_default(tmp_path: Path) -> None:
    p = _policy(tmp_path)
    assert p.check("memory_recall", {"query": "x"})[0] == ALLOW


def test_extra_paths_allow_read_of_own_source() -> None:
    import tempfile

    from agent3.security import SecurityPolicy

    # NOTE: use /tmp explicitly — the harness kernel's TMPDIR lives under /root/.hermes (a denied path)
    base = Path(tempfile.mkdtemp(dir="/tmp"))
    repo = base / "repo"
    (repo / "src").mkdir(parents=True)
    (repo / "src" / "a.py").write_text("x = 1\n")
    p = SecurityPolicy(mode="standard", workspace=base / "ws", extra_paths=[repo])
    assert p.check("execute", {"command": f"cat {repo}/src/a.py"})[0] == "allow"
    assert p.check("execute", {"command": f"ls {repo} | head -5"})[0] == "allow"
    # other outside paths still need approval
    assert p.check("execute", {"command": "cat /etc/hosts"})[0] == "ask"
    assert p.check("execute", {"command": f"cat {repo}/../secret"})[0] == "ask"


def test_absolute_binary_inside_allowed_root() -> None:
    import tempfile

    from agent3.security import SecurityPolicy

    base = Path(tempfile.mkdtemp(dir="/tmp"))
    venv = base / "venv" / "bin"
    venv.mkdir(parents=True)
    (venv / "python").write_text("#!/bin/sh\n")
    p = SecurityPolicy(mode="standard", workspace=base / "ws", extra_paths=[base])
    assert p.check("execute", {"command": f"{venv}/python -m pytest"})[0] == "allow"
    # a binary with a non-allowlisted basename is still denied
    (venv / "evil").write_text("#!/bin/sh\n")
    assert p.check("execute", {"command": f"{venv}/evil"})[0] == "ask"
    # allowlisted basename outside our roots still needs approval
    assert p.check("execute", {"command": "/usr/bin/python3 -m pytest"})[0] == "ask"


def test_prose_is_not_flagged_as_scheduler_or_path(tmp_path) -> None:
    from agent3.security import SecurityPolicy

    p = SecurityPolicy(mode="standard", workspace=tmp_path)
    assert p.check("execute", {"command": 'echo "hello at world"'})[0] == "allow"
    assert p.check("execute", {"command": 'echo "a / b"'})[0] == "allow"
    assert p.check("execute", {"command": "at now + 5 minutes"})[0] == "deny"
    assert p.check("execute", {"command": "crontab -l"})[0] == "deny"
