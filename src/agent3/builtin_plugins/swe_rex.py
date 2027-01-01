"""SWE-ReX shell backend plugin for agent3's ``execute`` tool.

Select with ``AGENT3_SHELL_BACKEND=swe-rex``.  Requires the optional
``swe-rex`` package installed in the runtime environment (the plugin imports it
lazily inside the factory, so a missing package fails closed when selected, not
at agent startup).

The backend subclasses deepagents' ``LocalShellBackend`` so file tools keep
working in the workspace, and routes ``execute`` through SWE-ReX's persistent
bash session (``swerex.runtime.local.LocalRuntime``).  This is the first
plugin-backed shell runtime; a remote/container runtime can be added by
changing the runtime construction in the factory.
"""

from __future__ import annotations

import asyncio
import concurrent.futures
import shlex
import threading
from pathlib import Path
from typing import Any


def register(api):
    def factory(ctx):
        from deepagents.backends.local_shell import LocalShellBackend
        from deepagents.backends.protocol import ExecuteResponse

        class SweRexShellBackend(LocalShellBackend):
            def __init__(self, context: dict[str, Any]):
                super().__init__(
                    root_dir=str(context["root_dir"]),
                    virtual_mode=bool(context.get("virtual_mode", True)),
                    env=dict(context.get("env") or {}),
                )
                self._ctx = context
                self._bridge_lock = threading.Lock()
                self._loop: asyncio.AbstractEventLoop | None = None
                self._thread: threading.Thread | None = None
                self._runtime: Any = None
                self._session = "agent3"

            def _start_bridge(self) -> None:
                if self._runtime is not None:
                    return
                from swerex.runtime.abstract import BashAction, CreateBashSessionRequest
                from swerex.runtime.local import LocalRuntime

                root = str(Path(self._ctx["root_dir"]))
                env = dict(self._ctx.get("env") or {})

                async def _init():
                    rt = LocalRuntime()
                    await rt.create_session(CreateBashSessionRequest(session=self._session))
                    setup = [f"cd {shlex.quote(root)}"]
                    setup.extend(
                        f"export {key}={shlex.quote(str(env[key]))}"
                        for key in ("PATH", "HOME", "LANG", "LC_ALL", "PYTHONPATH")
                        if env.get(key) is not None
                    )
                    await rt.run_in_session(
                        BashAction(
                            command="; ".join(setup),
                            session=self._session,
                            check="silent",
                            timeout=15,
                        )
                    )
                    return rt

                loop = asyncio.new_event_loop()
                thread = threading.Thread(
                    target=loop.run_forever, name="agent3-swe-rex", daemon=True
                )
                thread.start()
                try:
                    self._runtime = asyncio.run_coroutine_threadsafe(_init(), loop).result(
                        timeout=30
                    )
                except Exception:
                    loop.call_soon_threadsafe(loop.stop)
                    thread.join(timeout=1)
                    loop.close()
                    raise
                self._loop = loop
                self._thread = thread

            def _run(self, coro):
                assert self._loop is not None
                return asyncio.run_coroutine_threadsafe(coro, self._loop).result(timeout=360)

            def execute(self, command: str, *, timeout: int | None = None) -> ExecuteResponse:
                from swerex.runtime.abstract import BashAction

                if not command or not isinstance(command, str):
                    return ExecuteResponse(
                        output="Error: Command must be a non-empty string.",
                        exit_code=1,
                        truncated=False,
                    )
                effective_timeout = timeout if timeout is not None else self._default_timeout
                if effective_timeout <= 0:
                    raise ValueError(f"timeout must be positive, got {effective_timeout}")
                with self._bridge_lock:
                    try:
                        self._start_bridge()
                        obs = self._run(
                            self._runtime.run_in_session(
                                BashAction(
                                    command=command,
                                    session=self._session,
                                    timeout=effective_timeout,
                                    check="silent",
                                )
                            )
                        )
                    except concurrent.futures.TimeoutError:
                        self.close()
                        return ExecuteResponse(
                            output=f"SWE-ReX command timed out after {effective_timeout}s",
                            exit_code=1,
                            truncated=False,
                        )
                    except Exception as exc:
                        self.close()
                        detail = str(exc).splitlines()[0][:300]
                        return ExecuteResponse(
                            output=f"SWE-ReX execute failed: {type(exc).__name__}: {detail}",
                            exit_code=1,
                            truncated=False,
                        )
                output = obs.output or "<no output>"
                exit_code = obs.exit_code
                if exit_code not in (None, 0):
                    output = f"{output.rstrip()}\n\nExit code: {exit_code}"
                if obs.failure_reason:
                    output = f"{output.rstrip()}\n\n{obs.failure_reason}"
                truncated = False
                raw = output.encode("utf-8")
                if len(raw) > self._max_output_bytes:
                    output = raw[: self._max_output_bytes].decode("utf-8", errors="ignore")
                    output += f"\n\n... Output truncated at {self._max_output_bytes} bytes."
                    truncated = True
                return ExecuteResponse(
                    output=output,
                    exit_code=0 if exit_code is None else int(exit_code),
                    truncated=truncated,
                )

            def close(self) -> None:
                loop, runtime = self._loop, self._runtime
                self._loop = None
                self._runtime = None
                if loop is None:
                    return
                if runtime is not None:
                    try:
                        asyncio.run_coroutine_threadsafe(runtime.close(), loop).result(timeout=5)
                    except Exception:
                        pass
                loop.call_soon_threadsafe(loop.stop)
                if self._thread is not None:
                    self._thread.join(timeout=1)
                loop.close()
                self._thread = None

        return SweRexShellBackend(ctx)

    api.register_shell_backend("swe-rex", factory)
