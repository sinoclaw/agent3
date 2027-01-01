"""execute_code: persistent kernel, tool RPC allowlist, security classification."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest
from langchain_core.tools import tool

from agent3.core.security import ALLOW, ASK, DENY, SecurityPolicy
from agent3.tools import code_exec as CE


@tool
def read_file(file_path: str) -> str:
    """fake read"""
    return f"<{file_path}>"


@tool
def web_search(query: str) -> str:
    """fake search"""
    return f"hits for {query}"


@tool
def write_file(file_path: str, content: str = "") -> str:
    """fake write"""
    return f"wrote {file_path}"


@tool
def execute(command: str) -> str:
    """fake shell"""
    return command


@pytest.fixture(autouse=True)
def _no_stray_kernels():
    yield
    CE.shutdown_kernels()


def test_kernel_persists_state_and_returns_output(tmp_path: Path) -> None:
    out = CE.run_code(tmp_path, "x = 41\nprint('hello')")
    assert "hello" in out
    assert "42" in CE.run_code(tmp_path, "x + 1")
    assert CE.run_code(tmp_path, "None") == "(no output)"


def test_script_errors_do_not_kill_the_kernel(tmp_path: Path) -> None:
    out = CE.run_code(tmp_path, "1/0")
    assert "ZeroDivisionError" in out
    assert "still alive" in CE.run_code(tmp_path, "print('still alive')")


def test_tool_rpc_allowlist(tmp_path: Path) -> None:
    runtime = SimpleNamespace(tools=[read_file, web_search, execute])
    out = CE.run_code(
        tmp_path,
        'print(read_file(file_path="a.txt"))\nprint(web_search(query="cats"))',
        runtime,
    )
    assert "<a.txt>" in out and "hits for cats" in out
    # the shell is never even installed as a stub inside the kernel
    out = CE.run_code(tmp_path, "execute(command='ls')", runtime)
    assert "NameError" in out
    # unknown / missing tools report an error instead of raising
    assert "not available" in CE.run_code(tmp_path, "web_search(query='x')", None)


def test_rpc_tools_obey_security_policy(tmp_path: Path) -> None:
    """execute_code RPC must not bypass the per-tool security policy."""
    policy = SecurityPolicy(mode="standard", workspace=tmp_path, read_only=True)
    holder = {"policy": policy}
    runtime = SimpleNamespace(tools=[read_file, write_file])
    out = CE.run_code(
        tmp_path,
        'print(read_file(file_path="ok.txt"))\nprint(write_file(file_path="bad.txt", content="x"))',
        runtime,
        policy_holder=holder,
    )
    assert "<ok.txt>" in out
    assert "blocked by security policy" in out
    assert "wrote bad.txt" not in out


def test_tool_call_budget(tmp_path: Path) -> None:
    runtime = SimpleNamespace(tools=[read_file])
    out = CE.run_code(
        tmp_path,
        "for i in range(5):\n    print(read_file(file_path=str(i)))",
        runtime,
        max_tool_calls=2,
    )
    assert "budget exhausted" in out


def test_timeout_restarts_the_kernel(tmp_path: Path) -> None:
    out = CE.run_code(tmp_path, "import time\ntime.sleep(5)", timeout=0.5)
    assert "timed out" in out
    assert "fresh" in CE.run_code(tmp_path, "print('fresh')", timeout=10)


@pytest.mark.skipif(
    not __import__("agent3.core.sandbox", fromlist=["sandbox_available"]).sandbox_available(),
    reason="unprivileged unshare userns unavailable",
)
def test_sandboxed_execute_code_kernel_blocks_host_write(tmp_path: Path, monkeypatch) -> None:
    """AGENT3_SANDBOX=1 must also sandbox the persistent Python kernel."""
    monkeypatch.setenv("AGENT3_SANDBOX", "1")
    out = CE.run_code(tmp_path, "open('inside.txt','w').write('ok')\nprint('wrote')")
    assert "wrote" in out
    out = CE.run_code(
        tmp_path,
        "try:\n open('/etc/agent3_sbx_probe','w').write('x')\n print('BAD')\n"
        "except Exception as e:\n print('denied:', type(e).__name__)",
    )
    assert "OSError" in out or "PermissionError" in out or "Read-only file system" in out
    assert "BAD" not in out


def test_security_policy_classifies_execute_code() -> None:
    ws = Path("/tmp/ws-policy")
    strict = SecurityPolicy(mode="strict", workspace=ws)
    assert strict.check("execute_code", {"code": "print(1)"})[0] == DENY
    system = SecurityPolicy(mode="system", workspace=ws)
    assert system.check("execute_code", {"code": "print(1)"})[0] == ALLOW
    assert (
        system.check("execute_code", {"code": 'import os; os.system("shutdown -h now")'})[0] == DENY
    )
    assert (
        system.check("execute_code", {"code": "import os; os.system('systemctl restart x')"})[0]
        == ASK
    )
    standard = SecurityPolicy(mode="standard", workspace=ws)
    assert standard.check("execute_code", {"code": "print(1)"})[0] == ASK


def test_agent_can_run_a_tool_chain_in_one_step(tmp_path: Path) -> None:
    """Model → execute_code → read_file RPC → result, through the real deepagents graph."""
    from langchain_core.language_models.chat_models import BaseChatModel
    from langchain_core.messages import AIMessage
    from langchain_core.outputs import ChatGeneration, ChatResult

    from agent3.core.substrate import DeepAgentsSubstrate

    class _Scripted(BaseChatModel):
        @property
        def _llm_type(self) -> str:
            return "scripted"

        def bind_tools(self, tools, **kwargs):
            return self

        def _generate(self, messages, stop=None, run_manager=None, **kwargs):
            tool_msgs = [m for m in messages if getattr(m, "type", "") == "tool"]
            if not tool_msgs:
                code = 'write_file(file_path="a.txt", content="hello")\nprint(read_file(file_path="a.txt"))'
                msg = AIMessage(
                    content="",
                    tool_calls=[{"name": "execute_code", "args": {"code": code}, "id": "c1"}],
                )
            else:
                msg = AIMessage(content="FINAL " + str(tool_msgs[-1].content))
            return ChatResult(generations=[ChatGeneration(message=msg)])

    ws = tmp_path / "ws"
    sub = DeepAgentsSubstrate(model=_Scripted(), memory_bank=None, security="system")
    result = sub.build(ws).invoke(
        {"messages": [{"role": "user", "content": "hi"}]}, {"recursion_limit": 20}
    )
    final = str(result["messages"][-1].content)
    assert "hello" in final and final.startswith("FINAL ")
    assert (ws / "a.txt").read_text(encoding="utf-8") == "hello"
    assert [e["tool"] for e in sub.last_policy.events] == ["execute_code"]
