"""SecurityPolicy edge branches + middleware output scrubbing / deny paths."""

from __future__ import annotations

from pathlib import Path

import pytest
from langchain_core.messages import ToolMessage

from agent3.core.security import ALLOW, ASK, DENY, SecurityPolicy, make_security_middleware
from agent3.infra import obs


def test_policy_constructor_and_path_edges(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="unknown security mode"):
        SecurityPolicy(mode="bogus")
    p = SecurityPolicy(mode="standard", workspace=tmp_path)
    assert (
        SecurityPolicy(mode="standard")._outside_paths("cat /etc/hosts") == []
    )  # no workspace → []

    # _within_roots with an unusable path → False (exception branch)
    assert p._within_roots("\x00") is False

    # _outside_paths: symlink loop raises inside resolve() → token skipped, no crash
    loop = tmp_path / "loop"
    loop.symlink_to(tmp_path / "loop2")
    (tmp_path / "loop2").symlink_to(loop)
    assert p._outside_paths(f"cat {loop}") == []
    # an absolute path outside the workspace is reported
    assert p._outside_paths("cat /etc/hosts") == ["/etc/hosts"]


def test_policy_check_branches(tmp_path: Path) -> None:
    sys_pol = SecurityPolicy(mode="system", approver=lambda *a: True)
    assert sys_pol.check("read_file", {"file_path": "/etc/hosts"}) == (ALLOW, "")
    assert sys_pol.check("unknown_tool", {}) == (ALLOW, "")
    assert sys_pol._check_shell_system("  ") == (DENY, "empty command")
    assert sys_pol.check("execute", {"command": "rm -rf /"})[0] == DENY
    assert sys_pol.check("execute", {"command": "curl http://x"})[0] == ASK
    assert sys_pol.check("execute", {"command": "ls -la"})[0] == ALLOW

    std = SecurityPolicy(mode="standard", workspace=tmp_path)
    assert std._check_shell("   ") == (DENY, "empty command")
    assert std._check_shell("pip list") == (ALLOW, "")
    assert std._check_shell("pip3 show x") == (ALLOW, "")
    assert std._check_shell("pip install x")[0] == ASK
    assert std.check("write_file", {"file_path": "../escape.txt"})[0] == DENY
    assert std.check("read_file", {"file_path": "/virtual/x"}) == (ALLOW, "")
    assert std.check("totally_unknown", {}) == (ALLOW, "")
    assert std.check("execute", {})[0] in (ASK, DENY, ALLOW)
    strict = SecurityPolicy(mode="strict")
    assert strict.check("execute", {"command": "ls"})[0] == DENY
    assert SecurityPolicy(mode="off").check("execute", {"command": "rm -rf /"}) == (ALLOW, "")


def test_check_shell_segment_deny_and_compound_ask(tmp_path: Path, monkeypatch) -> None:
    p = SecurityPolicy(mode="standard", workspace=tmp_path)

    def fake_simple(seg: str):
        if "bad" in seg:
            return DENY, "segment denied"
        if "risky" in seg:
            return ASK, "segment ask"
        return ALLOW, ""

    monkeypatch.setattr(p, "_check_simple", fake_simple)
    assert p._check_shell("echo ok && echo bad") == (DENY, "segment denied")
    assert p._check_shell("echo risky | echo ok") == (ASK, "segment ask")
    assert p._check_shell("echo ok; echo ok") == (ALLOW, "")


def test_decide_approver_exception(tmp_path: Path) -> None:
    def boom(tool, args, reason):  # noqa: ANN001, ANN202, ARG001
        raise RuntimeError("approver crashed")

    pol = SecurityPolicy(mode="standard", workspace=tmp_path, approver=boom)
    decision, reason = pol.decide("execute", {"command": "cat /etc/hosts"})
    assert decision == DENY and "[rejected]" in reason
    assert pol.events and pol.events[-1]["decision"] == DENY

    no_appr = SecurityPolicy(mode="standard", workspace=tmp_path)
    d2, r2 = no_appr.decide("execute", {"command": "cat /etc/hosts"})
    assert d2 == DENY and "[no approver: denied]" in r2


class _Req:
    def __init__(self, name: str = "execute", args: dict | None = None) -> None:
        self.tool_call = {"name": name, "args": args or {"command": "ls -la"}, "id": "call_1"}


def test_middleware_obs_failure_output_scrub_and_deny(tmp_path: Path, monkeypatch, caplog) -> None:
    pol = SecurityPolicy(mode="standard", workspace=tmp_path, approver=lambda *a: True)
    mw = make_security_middleware(pol)

    def handler(req):  # noqa: ANN001, ANN202
        return ToolMessage(content="tool output", tool_call_id="call_1", name="execute")

    # obs.record failure must not break the tool call
    monkeypatch.setattr(
        obs, "record", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("obs down"))
    )
    res = mw.wrap_tool_call(_Req(), handler)
    assert res.content == "tool output"

    # secret in tool output is redacted
    secret = "sk-" + "a" * 24
    monkeypatch.setattr(obs, "record", lambda *a, **k: None)
    res2 = mw.wrap_tool_call(
        _Req(),
        lambda r: ToolMessage(content=f"key={secret}", tool_call_id="call_1", name="execute"),
    )
    assert "REDACTED" in res2.content and secret not in res2.content

    # read-only content attribute: scrub failure swallowed, original result returned
    class _Frozen:
        def __init__(self) -> None:
            self._c = f"key={secret}"
            self.status = "success"

        @property
        def content(self):  # noqa: ANN201
            return self._c

        @content.setter
        def content(self, v):  # noqa: ANN001
            raise AttributeError("read-only")

    frozen = _Frozen()
    out = mw.wrap_tool_call(_Req(), lambda r: frozen)
    assert out is frozen and out.content == f"key={secret}"

    # deny decision returns an error ToolMessage
    deny_pol = SecurityPolicy(mode="system", workspace=tmp_path)
    mw_deny = make_security_middleware(deny_pol)
    res3 = mw_deny.wrap_tool_call(_Req(args={"command": "rm -rf /"}), handler)
    assert res3.status == "error" and res3.content.startswith("Blocked by agent3 security policy:")
