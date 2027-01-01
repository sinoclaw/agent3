"""Opt-in namespace sandbox for the execute tool (real unshare + substrate wiring)."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from agent3.core import sandbox as SB
from agent3.core import substrate as SUB


def test_wrap_command_flags_and_quoting(tmp_path: Path) -> None:
    ws = tmp_path / "ws dir"
    ws.mkdir()
    extra = tmp_path / "extra"
    extra.mkdir()
    cmd = SB.wrap_command(
        "echo 'hi there' && touch a.txt", ws, extra_rw=[extra, tmp_path / "missing"]
    )
    assert cmd.startswith("unshare --user --map-root-user --mount --pid --fork --uts --ipc --net")
    assert "--mount-proc" in cmd
    assert "mount -o remount,bind,ro /" in cmd
    assert "mount --bind" in cmd and str(ws) in cmd
    assert str(extra) in cmd and str(tmp_path / "missing") not in cmd
    assert "export HOME=" in cmd and "export TMPDIR=" in cmd
    assert "exec sh -c" in cmd
    with pytest.raises(FileNotFoundError):
        SB.wrap_command("true", tmp_path / "nope")
    no_net = SB.wrap_command("true", ws, net=False)
    assert "--net" not in no_net


def test_extra_rw_paths_env(monkeypatch, tmp_path: Path) -> None:
    a = tmp_path / "a"
    b = tmp_path / "b"
    a.mkdir()
    b.mkdir()
    monkeypatch.setenv(
        "AGENT3_SANDBOX_RW", f"{a}{SB.os.pathsep}/nonexistent{SB.os.pathsep}/{SB.os.pathsep}{b}"
    )
    assert SB.extra_rw_paths() == [a.resolve(), b.resolve()]
    monkeypatch.delenv("AGENT3_SANDBOX_RW", raising=False)
    assert SB.extra_rw_paths() == []
    assert not SB.sandbox_enabled()
    monkeypatch.setenv("AGENT3_SANDBOX", "1")
    assert SB.sandbox_enabled()


def test_sandbox_unavailable_is_fail_closed(monkeypatch) -> None:
    monkeypatch.setattr(SB, "sandbox_available", lambda: False)
    with pytest.raises(RuntimeError, match="refusing to run unsandboxed"):
        SB.ensure_sandbox_supported()


def test_substrate_wires_sandbox_backend(tmp_path: Path, monkeypatch) -> None:
    cap: dict = {}
    monkeypatch.setattr(SUB, "build_agent", lambda **kw: cap.update(kw) or "AGENT")
    monkeypatch.setattr(SB, "ensure_sandbox_supported", lambda: None)
    ws = tmp_path / "ws"
    ws.mkdir()
    flags = {
        "model": object(),
        "security": "standard",
        "web": False,
        "browser": False,
        "vision": False,
        "tts": False,
        "imagegen": False,
        "stt": False,
        "video": False,
        "a2a_client": False,
        "mcp_servers": False,
        "cognition": False,
        "worldgraph": False,
        "workflow": False,
    }
    monkeypatch.delenv("AGENT3_SANDBOX", raising=False)
    sub = SUB.DeepAgentsSubstrate(**flags)
    sub.build(ws)
    # local default is a cancellable LocalShellBackend, not None
    assert cap.get("backend") is not None
    assert Path(cap["backend"].cwd).resolve() == ws.resolve()
    monkeypatch.setenv("AGENT3_SANDBOX", "1")
    cap.clear()
    sub2 = SUB.DeepAgentsSubstrate(**flags)
    sub2.build(ws)
    cls = SB.SandboxedShellBackend.cls()
    assert isinstance(cap["backend"], cls)
    assert Path(cap["backend"].cwd).resolve() == ws.resolve()
    # sandbox=True field works without env
    monkeypatch.delenv("AGENT3_SANDBOX", raising=False)
    cap.clear()
    SUB.DeepAgentsSubstrate(**flags, sandbox=True).build(ws)
    assert isinstance(cap["backend"], cls)
    # strict mode keeps its no-shell FilesystemBackend (sandbox is not needed there)
    monkeypatch.setenv("AGENT3_SANDBOX", "1")
    cap.clear()
    SUB.DeepAgentsSubstrate(**{**flags, "security": "strict"}).build(ws)
    assert not isinstance(cap["backend"], cls)


@pytest.mark.skipif(not SB.sandbox_available(), reason="unprivileged unshare userns unavailable")
def test_sandbox_backend_real_isolation(tmp_path: Path) -> None:
    ws = tmp_path / "ws"
    ws.mkdir()
    extra = tmp_path / "extra"
    extra.mkdir()
    cls = SB.SandboxedShellBackend.cls()
    backend = cls(
        root_dir=str(ws),
        virtual_mode=True,
        env=SUB.shell_env(),
        extra_rw=[extra],
    )
    # workspace writes succeed
    r = backend.execute("echo hi > inside.txt && cat inside.txt")
    assert r.exit_code == 0 and "hi" in r.output and (ws / "inside.txt").read_text().strip() == "hi"
    # HOME / TMPDIR point at the workspace
    r = backend.execute(
        "echo HOME=$HOME; python3 -c 'import tempfile; print(tempfile.NamedTemporaryFile(delete=False).name)'"
    )
    assert str(ws.resolve()) in r.output
    # writes outside workspace are blocked (read-only root).  Probe a path on the host
    # root, not under /tmp: /tmp can be a separate rw mount (e.g. when the test itself
    # already runs inside an agent3 sandbox), which would not be remounted read-only.
    probe = f"/var/tmp/agent3-outside-probe-{os.getpid()}.txt"
    r = backend.execute(f"echo x > {probe}")
    assert r.exit_code != 0 and not Path(probe).exists()
    ro_probe = f"/var/tmp/agent3-ro-probe-{os.getpid()}.txt"
    r = backend.execute(f"echo x > {ro_probe}")
    assert r.exit_code != 0 and "Read-only file system" in (
        r.output + r.stderr if hasattr(r, "stderr") else r.output
    )
    # extra_rw dir is writable
    r = backend.execute(f"echo ok > {extra / 'e.txt'} && cat {extra / 'e.txt'}")
    assert r.exit_code == 0 and (extra / "e.txt").read_text().strip() == "ok"
    # network egress is blocked (new netns, no route outside)
    r = backend.execute(
        'python3 -c "import socket; s=socket.socket(); s.settimeout(1); '
        "print('CONNECT', s.connect_ex(('1.1.1.1', 80)))\""
    )
    assert "CONNECT 0" not in r.output
    # read-only host files remain readable (documented limit)
    r = backend.execute("cat /etc/hostname")
    assert r.exit_code == 0 and r.output.strip()


def test_doctor_sandbox_check(monkeypatch) -> None:
    from agent3.cli import doctor as D

    monkeypatch.delenv("AGENT3_SANDBOX", raising=False)
    chk = D.check_sandbox()
    assert chk.status == D.OK and "disabled" in chk.detail
    monkeypatch.setenv("AGENT3_SANDBOX", "1")
    monkeypatch.setattr(SB, "sandbox_available", lambda: True)
    chk2 = D.check_sandbox()
    assert chk2.status == D.OK and "enabled" in chk2.detail
    monkeypatch.setattr(SB, "sandbox_available", lambda: False)
    chk3 = D.check_sandbox()
    assert chk3.status == D.WARN and "fail closed" in chk3.detail
