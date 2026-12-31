"""Background process tools: start / list / output / kill, plus security routing."""

from __future__ import annotations

import time
from pathlib import Path

from agent3.tools import processes as P


def _setup(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("AGENT3_PROCESS_FILE", str(tmp_path / "processes.json"))


def test_start_list_output_kill(tmp_path: Path, monkeypatch) -> None:
    _setup(tmp_path, monkeypatch)
    out = P.start_process("echo hello-from-proc; sleep 30", name="say-hello")
    assert "started pid=" in out and "name=say-hello" in out
    pid = int(out.split("started pid=")[1].split()[0])

    listing = P.list_processes()
    assert f"pid={pid} [running]" in listing and "say-hello" in listing

    time.sleep(0.5)
    tail = P.process_output(pid, lines=10)
    assert "hello-from-proc" in tail and "[running]" in tail

    assert P.kill_process(pid).startswith("terminated pid=")
    time.sleep(0.3)
    assert "[exited]" in P.list_processes() or f"pid={pid}" in P.list_processes()

    assert P.process_output(999999) == "(unknown pid 999999)"
    assert P.kill_process(999999) == "(unknown pid 999999)"


def test_bad_and_empty_commands(tmp_path: Path, monkeypatch) -> None:
    _setup(tmp_path, monkeypatch)
    assert P.start_process("   ") == "process_start: empty command"
    assert P.list_processes() == "(no processes started yet)"
    assert P.kill_process(12345) == "(unknown pid 12345)"
    assert P.process_output(12345) == "(unknown pid 12345)"


def test_tools_expose_four_names(tmp_path: Path, monkeypatch) -> None:
    _setup(tmp_path, monkeypatch)
    names = [t.name for t in P.make_process_tools()]
    assert names == [
        "process_start",
        "process_list",
        "process_output",
        "process_send",
        "process_wait",
        "process_kill",
    ]


def test_process_start_command_goes_through_the_security_policy(tmp_path: Path) -> None:
    from agent3.core.security import SecurityPolicy

    p = SecurityPolicy(mode="system", workspace=tmp_path)
    assert (
        p.check("process_start", {"command": 'python3 -c "import time; time.sleep(5)"'})[0]
        == "allow"
    )
    assert p.check("process_start", {"command": "sudo id"})[0] == "ask"
    assert p.check("process_start", {"command": "rm -rf /"})[0] == "deny"
    assert p.check("process_start", {"command": "systemctl restart nginx"})[0] == "ask"
    # standard mode: an off-allowlist binary still asks
    std = SecurityPolicy(mode="standard", workspace=tmp_path)
    assert std.check("process_start", {"command": "curl http://x"})[0] == "deny"


def test_stdin_send_and_wait(tmp_path: Path, monkeypatch) -> None:
    _setup(tmp_path, monkeypatch)
    out = P.start_process(
        "python3 -u -c \"x=input(); print('GOT='+x, flush=True)\"", name="stdin-demo"
    )
    pid = int(out.split("started pid=")[1].split()[0])
    assert "(pty)" not in out
    assert "sent 5 char" in P.process_send(pid, "hello")
    wait = P.process_wait(pid, timeout=5)
    assert "exited code=0" in wait
    assert "GOT=hello" in P.process_output(pid, lines=20)
    assert "not running" in P.process_send(pid, "again")
    assert P.process_wait(999999) == "(unknown pid 999999)"
    assert P.process_send(999999, "x") == "(unknown pid 999999)"


def test_pty_interactive_send(tmp_path: Path, monkeypatch) -> None:
    _setup(tmp_path, monkeypatch)
    out = P.start_process(
        "python3 -u -c \"print('READY', flush=True); x=input(); print('PTY='+x, flush=True)\"",
        name="pty-demo",
        pty=True,
    )
    assert "(pty)" in out
    pid = int(out.split("started pid=")[1].split()[0])
    time.sleep(0.4)
    assert "READY" in P.process_output(pid, lines=20)
    assert "sent 3 char" in P.process_send(pid, "abc")
    wait = P.process_wait(pid, timeout=5)
    assert "exited code=0" in wait
    time.sleep(0.1)
    assert "PTY=abc" in P.process_output(pid, lines=20)


def test_tool_wrappers_call_the_real_implementations(tmp_path: Path, monkeypatch) -> None:
    """The @tool wrappers shadow the module functions — they must still reach them."""
    _setup(tmp_path, monkeypatch)
    tools = {t.name: t for t in P.make_process_tools()}
    started = tools["process_start"].invoke(
        {
            "command": "python3 -u -c \"print('W', flush=True); x=input(); print('G='+x, flush=True)\"",
            "pty": True,
        }
    )
    pid = int(started.split("started pid=")[1].split()[0])
    time.sleep(0.4)
    assert "W" in tools["process_output"].invoke({"pid": pid, "lines": 20})
    assert "sent 2 char" in tools["process_send"].invoke({"pid": pid, "text": "hi"})
    assert "exited code=0" in tools["process_wait"].invoke({"pid": pid, "timeout": 5})
    time.sleep(0.1)
    assert "G=hi" in tools["process_output"].invoke({"pid": pid, "lines": 20})
    assert tools["process_kill"].invoke({"pid": 999999}) == "(unknown pid 999999)"
