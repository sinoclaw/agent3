"""Minimal stdio LSP client for post-write diagnostics.

No third-party dependencies: speaks the LSP base protocol (Content-Length framed
JSON-RPC) directly. A language server is used only if its binary is on PATH (or
an explicit ``AGENT3_LSP_SERVER`` command is set); when no server is installed
this module silently returns ``[]`` so editing keeps working.

Supported languages / auto-detected servers:

* ``.py`` — ``basedpyright-langserver --stdio`` / ``pyright-langserver --stdio`` / ``pylsp``
* ``.go`` — ``gopls``
* ``.ts/.tsx/.js/.jsx`` — ``typescript-language-server --stdio``
* ``.rs`` — ``rust-analyzer``
* ``.c/.h/.cc/.cpp/.hpp`` — ``clangd``

Switch: ``AGENT3_LSP=off``. Timeouts: ``AGENT3_LSP_TIMEOUT`` (default 5s init,
4s diagnostics, capped at 30s).
"""

from __future__ import annotations

import atexit
import json
import logging
import os
import shlex
import shutil
import signal
import subprocess
import threading
import time
import urllib.parse
from pathlib import Path
from typing import Any

log = logging.getLogger("agent3.lsp")

_EXT_LANG = {
    ".py": "python",
    ".go": "go",
    ".ts": "typescript",
    ".tsx": "typescriptreact",
    ".js": "javascript",
    ".jsx": "javascriptreact",
    ".rs": "rust",
    ".c": "c",
    ".h": "c",
    ".cc": "cpp",
    ".cpp": "cpp",
    ".hpp": "cpp",
}

_SERVER_CANDIDATES: dict[str, list[list[str]]] = {
    "python": [
        ["basedpyright-langserver", "--stdio"],
        ["pyright-langserver", "--stdio"],
        ["pylsp"],
    ],
    "go": [["gopls"]],
    "typescript": [["typescript-language-server", "--stdio"]],
    "typescriptreact": [["typescript-language-server", "--stdio"]],
    "javascript": [["typescript-language-server", "--stdio"]],
    "javascriptreact": [["typescript-language-server", "--stdio"]],
    "rust": [["rust-analyzer"]],
    "c": [["clangd"]],
    "cpp": [["clangd"]],
}

_SEVERITY = {1: "ERROR", 2: "WARN", 3: "INFO", 4: "HINT"}
MAX_DIAGNOSTICS = 15


def _env_on(name: str, default: bool = True) -> bool:
    raw = os.environ.get(name)
    if raw is None:
        return default
    return raw.strip().lower() not in ("0", "off", "false", "no")


def _timeout(env: str, default: float) -> float:
    try:
        return max(0.1, min(float(os.environ.get(env, str(default))), 30.0))
    except ValueError:
        return default


def language_id(path: str | Path) -> str | None:
    return _EXT_LANG.get(Path(str(path)).suffix.lower())


def server_command(path: str | Path) -> tuple[list[str] | None, str | None]:
    """Resolve the LSP server command for ``path``; returns (argv, languageId)."""
    lang = language_id(path)
    if lang is None:
        return None, None
    override = os.environ.get("AGENT3_LSP_SERVER", "").strip()
    if override:
        try:
            argv = shlex.split(override)
        except ValueError:
            argv = []
        if argv:
            return argv, lang
    for cand in _SERVER_CANDIDATES.get(lang, []):
        exe = shutil.which(cand[0])
        if exe:
            return [exe, *cand[1:]], lang
    return None, lang


class LspError(RuntimeError):
    pass


class LspSession:
    """One running language server bound to a workspace (cached per process)."""

    def __init__(self, argv: list[str], workspace: Path) -> None:
        self.argv = argv
        self.workspace = workspace.resolve()
        popen_kwargs: dict[str, Any] = {}
        if os.name != "nt":
            # Own process group so a hung language server and its child processes
            # (e.g. basedpyright's node wrapper) can all be reaped on close.
            popen_kwargs["start_new_session"] = True
        self.proc = subprocess.Popen(
            argv,
            cwd=str(self.workspace),
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            **popen_kwargs,
        )
        self._write_lock = threading.Lock()
        self._next_id = 0
        self._pending: dict[int, tuple[threading.Event, dict[str, Any]]] = {}
        self._diags: dict[str, list[dict[str, Any]]] = {}
        self._cond = threading.Condition()
        self._closed = False
        self.capabilities: dict[str, Any] = {}
        self._versions: dict[str, int] = {}
        self._reader = threading.Thread(target=self._read_loop, daemon=True)
        self._reader.start()
        self._initialize()

    # -- transport -------------------------------------------------------
    def _send(self, obj: dict[str, Any]) -> None:
        data = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        header = f"Content-Length: {len(data)}\r\n\r\n".encode("ascii")
        with self._write_lock:
            if self.proc.stdin is None or self.proc.poll() is not None:
                raise LspError("language server is not running")
            try:
                self.proc.stdin.write(header + data)
                self.proc.stdin.flush()
            except OSError as exc:
                raise LspError(f"write failed: {exc}") from exc

    def _read_message(self) -> dict[str, Any] | None:
        if self.proc.stdout is None:
            return None
        length = None
        while True:
            line = self.proc.stdout.readline()
            if not line:
                return None
            if line in (b"\r\n", b"\n"):
                break
            if line.lower().startswith(b"content-length:"):
                try:
                    length = int(line.split(b":", 1)[1].strip())
                except ValueError:
                    length = None
        if length is None:
            return None
        body = self.proc.stdout.read(length)
        if not body:
            return None
        try:
            return json.loads(body.decode("utf-8", "replace"))
        except ValueError:
            return None

    def _read_loop(self) -> None:
        try:
            while not self._closed:
                msg = self._read_message()
                if msg is None:
                    break
                self._dispatch(msg)
        except Exception as exc:
            log.debug("lsp reader stopped: %s", exc)
        finally:
            with self._cond:
                self._closed = True
                self._cond.notify_all()
            for ev, box in list(self._pending.values()):
                box["error"] = {"message": "language server exited"}
                ev.set()

    def _dispatch(self, msg: dict[str, Any]) -> None:
        if "id" in msg and "method" in msg:
            # server -> client request: answer politely so the server can proceed
            method = str(msg.get("method") or "")
            result: Any = [] if method == "workspace/configuration" else None
            try:
                self._send({"jsonrpc": "2.0", "id": msg["id"], "result": result})
            except LspError:
                pass
            return
        if "method" in msg:
            method = msg.get("method")
            params = msg.get("params") or {}
            if method == "textDocument/publishDiagnostics":
                uri = str(params.get("uri") or "")
                with self._cond:
                    self._diags[uri] = list(params.get("diagnostics") or [])
                    self._cond.notify_all()
            return
        if "id" in msg:
            mid = msg["id"]
            with self._cond:
                entry = self._pending.pop(mid, None)
                if entry is not None:
                    ev, box = entry
                    if "error" in msg:
                        box["error"] = msg["error"]
                    else:
                        box["result"] = msg.get("result")
                    ev.set()

    def request(self, method: str, params: dict[str, Any], timeout: float) -> Any:
        self._next_id += 1
        mid = self._next_id
        ev = threading.Event()
        box: dict[str, Any] = {}
        with self._cond:
            self._pending[mid] = (ev, box)
        try:
            self._send({"jsonrpc": "2.0", "id": mid, "method": method, "params": params})
        except LspError:
            with self._cond:
                self._pending.pop(mid, None)
            raise
        if not ev.wait(timeout):
            with self._cond:
                self._pending.pop(mid, None)
            raise LspError(f"request {method} timed out after {timeout:g}s")
        if "error" in box:
            raise LspError(f"{method} error: {box['error']}")
        return box.get("result")

    def notify(self, method: str, params: dict[str, Any]) -> None:
        self._send({"jsonrpc": "2.0", "method": method, "params": params})

    def _initialize(self) -> None:
        tout = _timeout("AGENT3_LSP_INIT_TIMEOUT", 5.0)
        result = self.request(
            "initialize",
            {
                "processId": os.getpid(),
                "rootUri": self.workspace.as_uri(),
                "workspaceFolders": [
                    {"uri": self.workspace.as_uri(), "name": self.workspace.name or "workspace"}
                ],
                "capabilities": {
                    "textDocument": {
                        "synchronization": {"didOpen": True, "didChange": True},
                        "publishDiagnostics": {"relatedInformation": False},
                        "diagnostic": {"dynamicRegistration": False},
                    }
                },
            },
            tout,
        )
        if isinstance(result, dict):
            self.capabilities = dict(result.get("capabilities") or {})
        self.notify("initialized", {})

    def alive(self) -> bool:
        return not self._closed and self.proc.poll() is None

    # -- diagnostics / navigation ---------------------------------------
    def _position(self, line: int, character: int) -> dict[str, int]:
        return {"line": max(0, int(line) - 1), "character": max(0, int(character) - 1)}

    def _open_text(self, path: Path, lang: str, text: str) -> str:
        uri = path.resolve().as_uri()
        self._publish(uri, lang, text)
        return uri

    def definition(
        self, path: Path, lang: str, text: str, line: int, character: int, timeout: float
    ) -> Any:
        uri = self._open_text(path, lang, text)
        return self.request(
            "textDocument/definition",
            {"textDocument": {"uri": uri}, "position": self._position(line, character)},
            timeout,
        )

    def references(
        self,
        path: Path,
        lang: str,
        text: str,
        line: int,
        character: int,
        timeout: float,
        *,
        include_declaration: bool = True,
    ) -> Any:
        uri = self._open_text(path, lang, text)
        return self.request(
            "textDocument/references",
            {
                "textDocument": {"uri": uri},
                "position": self._position(line, character),
                "context": {"includeDeclaration": include_declaration},
            },
            timeout,
        )

    def document_symbols(self, path: Path, lang: str, text: str, timeout: float) -> Any:
        uri = self._open_text(path, lang, text)
        return self.request("textDocument/documentSymbol", {"textDocument": {"uri": uri}}, timeout)

    def _publish(self, uri: str, lang: str, text: str) -> None:
        if uri not in self._versions:
            self._versions[uri] = 1
            self.notify(
                "textDocument/didOpen",
                {
                    "textDocument": {
                        "uri": uri,
                        "languageId": lang,
                        "version": 1,
                        "text": text,
                    }
                },
            )
        else:
            self._versions[uri] += 1
            self.notify(
                "textDocument/didChange",
                {
                    "textDocument": {"uri": uri, "version": self._versions[uri]},
                    "contentChanges": [{"text": text}],
                },
            )

    def diagnostics(self, path: Path, lang: str, text: str, timeout: float) -> list[dict[str, Any]]:
        uri = path.resolve().as_uri()
        with self._cond:
            self._diags.pop(uri, None)
        self._publish(uri, lang, text)
        deadline = time.monotonic() + timeout
        with self._cond:
            while uri not in self._diags:
                remaining = deadline - time.monotonic()
                if remaining <= 0 or self._closed:
                    break
                self._cond.wait(timeout=min(remaining, 0.2))
            items = self._diags.get(uri)
        if items is not None:
            return items
        # pull diagnostics if the server advertises diagnosticProvider
        if (self.capabilities.get("diagnosticProvider") or {}) and self.alive():
            result = self.request(
                "textDocument/diagnostic", {"textDocument": {"uri": uri}}, timeout
            )
            if isinstance(result, dict):
                return list(result.get("items") or [])
        return []

    def _kill_process_group(self) -> None:
        if self.proc.poll() is not None:
            return
        if os.name != "nt" and hasattr(os, "killpg"):
            try:
                os.killpg(self.proc.pid, signal.SIGKILL)
                return
            except OSError:
                pass
        try:
            self.proc.kill()
        except OSError:
            pass

    def close(self) -> None:
        if self._closed:
            return
        try:
            self.request("shutdown", {}, 1.0)
            self.notify("exit", {})
        except Exception:
            pass
        try:
            self.proc.wait(timeout=1.0)
        except Exception:
            self._kill_process_group()
            try:
                self.proc.wait(timeout=1.0)
            except Exception:
                pass
        with self._cond:
            self._closed = True
            self._cond.notify_all()


_SESSIONS: dict[tuple[str, str], LspSession] = {}
_SESSIONS_LOCK = threading.RLock()


def _format(path: Path, workspace: Path, diagnostics: list[dict[str, Any]]) -> list[str]:
    out: list[str] = []
    try:
        rel = path.resolve().relative_to(workspace.resolve())
    except ValueError:
        rel = path
    for d in diagnostics[:MAX_DIAGNOSTICS]:
        rng = d.get("range") or {}
        start = rng.get("start") or {}
        line = int(start.get("line", 0)) + 1
        col = int(start.get("character", 0)) + 1
        sev = _SEVERITY.get(int(d.get("severity", 1) or 1), "ERROR")
        raw_msg = str(d.get("message") or "")
        msg = (raw_msg.splitlines()[0] if raw_msg.splitlines() else "")[:200]
        code = d.get("code")
        suffix = f" [{code}]" if code not in (None, "") else ""
        out.append(f"{rel}:{line}:{col}: {sev} {msg}{suffix}")
    return out


def _session_for(
    path: Path, workspace: Path, timeout: float
) -> tuple[LspSession | None, str | None]:
    if not _env_on("AGENT3_LSP", True):
        return None, None
    argv, lang = server_command(path)
    if not argv or not lang:
        return None, None
    ws = workspace.resolve()
    key = (" ".join(argv), str(ws))
    with _SESSIONS_LOCK:
        session = _SESSIONS.get(key)
        if session is not None and not session.alive():
            session = None
        if session is None:
            session = LspSession(argv, ws)
            _SESSIONS[key] = session
    return session, lang


def _uri_path(uri: str) -> Path | None:
    try:
        parsed = urllib.parse.urlparse(uri)
        if parsed.scheme != "file":
            return None
        return Path(urllib.parse.unquote(parsed.path))
    except Exception:
        return None


def _format_location(item: Any, workspace: Path, default_uri: str = "") -> str | None:
    if not isinstance(item, dict):
        return None
    uri = str(item.get("targetUri") or item.get("uri") or default_uri)
    rng = item.get("targetRange") or item.get("range") or {}
    if not uri or not isinstance(rng, dict):
        return None
    p = _uri_path(uri)
    if p is None:
        return None
    try:
        rel = p.resolve().relative_to(workspace.resolve())
    except ValueError:
        rel = p
    start = rng.get("start") or {}
    line = int(start.get("line", 0)) + 1
    col = int(start.get("character", 0)) + 1
    return f"{rel}:{line}:{col}"


def _format_locations(result: Any, workspace: Path) -> list[str]:
    items = result if isinstance(result, list) else ([result] if isinstance(result, dict) else [])
    out: list[str] = []
    for item in items:
        line = _format_location(item, workspace)
        if line and line not in out:
            out.append(line)
    return out


def lsp_definition(
    path: str | Path, workspace: str | Path, line: int, character: int, timeout: float | None = None
) -> list[str]:
    """Return definition locations for 1-based line/character as ``path:line:col`` strings."""
    p = Path(path)
    if not p.is_file():
        return []
    ws = Path(workspace).resolve()
    tout = _timeout("AGENT3_LSP_TIMEOUT", 4.0) if timeout is None else max(0.1, min(timeout, 30.0))
    try:
        session, lang = _session_for(p, ws, tout)
        if session is None or lang is None:
            return []
        text = p.read_text(encoding="utf-8", errors="replace")
        return _format_locations(session.definition(p, lang, text, line, character, tout), ws)
    except Exception as exc:
        log.debug("lsp definition failed: %s", exc)
        return []


def lsp_references(
    path: str | Path, workspace: str | Path, line: int, character: int, timeout: float | None = None
) -> list[str]:
    """Return reference locations for 1-based line/character as ``path:line:col`` strings."""
    p = Path(path)
    if not p.is_file():
        return []
    ws = Path(workspace).resolve()
    tout = _timeout("AGENT3_LSP_TIMEOUT", 4.0) if timeout is None else max(0.1, min(timeout, 30.0))
    try:
        session, lang = _session_for(p, ws, tout)
        if session is None or lang is None:
            return []
        text = p.read_text(encoding="utf-8", errors="replace")
        return _format_locations(session.references(p, lang, text, line, character, tout), ws)
    except Exception as exc:
        log.debug("lsp references failed: %s", exc)
        return []


_SYMBOL_KINDS = {
    1: "File",
    2: "Module",
    3: "Namespace",
    4: "Package",
    5: "Class",
    6: "Method",
    7: "Property",
    8: "Field",
    9: "Constructor",
    10: "Enum",
    11: "Interface",
    12: "Function",
    13: "Variable",
    14: "Constant",
    15: "String",
    16: "Number",
    17: "Boolean",
    18: "Array",
    19: "Object",
    20: "Key",
    21: "Null",
    22: "EnumMember",
    23: "Struct",
    24: "Event",
    25: "Operator",
    26: "TypeParameter",
}


def _format_symbols(
    items: Any, workspace: Path, depth: int = 0, default_uri: str = ""
) -> list[str]:
    out: list[str] = []
    if not isinstance(items, list):
        return out
    for item in items:
        if not isinstance(item, dict):
            continue
        name = str(item.get("name") or "?")
        kind = _SYMBOL_KINDS.get(int(item.get("kind") or 0), "Symbol")
        loc = item.get("location")
        if not isinstance(loc, dict):
            loc = item
        where = _format_location(loc, workspace, default_uri) or ""
        where = f" @ {where}" if where else ""
        out.append(f"{'  ' * depth}{name} ({kind}){where}")
        children = item.get("children")
        if isinstance(children, list) and children:
            out.extend(_format_symbols(children, workspace, depth + 1, default_uri))
    return out


def lsp_symbols(path: str | Path, workspace: str | Path, timeout: float | None = None) -> list[str]:
    """Return document symbols (names/kinds/locations) for a workspace file."""
    p = Path(path)
    if not p.is_file():
        return []
    ws = Path(workspace).resolve()
    tout = _timeout("AGENT3_LSP_TIMEOUT", 4.0) if timeout is None else max(0.1, min(timeout, 30.0))
    try:
        session, lang = _session_for(p, ws, tout)
        if session is None or lang is None:
            return []
        text = p.read_text(encoding="utf-8", errors="replace")
        return _format_symbols(
            session.document_symbols(p, lang, text, tout), ws, default_uri=p.resolve().as_uri()
        )
    except Exception as exc:
        log.debug("lsp symbols failed: %s", exc)
        return []


def lsp_diagnostics(
    path: str | Path, workspace: str | Path, timeout: float | None = None
) -> list[str]:
    """Return formatted diagnostics for ``path`` via a workspace LSP server (or [])."""
    if not _env_on("AGENT3_LSP", True):
        return []
    p = Path(path)
    if not p.is_file():
        return []
    argv, lang = server_command(p)
    if not argv or not lang:
        return []
    ws = Path(workspace).resolve()
    key = (" ".join(argv), str(ws))
    tout = _timeout("AGENT3_LSP_TIMEOUT", 4.0) if timeout is None else max(0.1, min(timeout, 30.0))
    session: LspSession | None = None
    try:
        with _SESSIONS_LOCK:
            session = _SESSIONS.get(key)
            if session is not None and not session.alive():
                session = None
            if session is None:
                session = LspSession(argv, ws)
                _SESSIONS[key] = session
        text = p.read_text(encoding="utf-8", errors="replace")
        diags = session.diagnostics(p, lang, text, tout)
        # ERROR only by default: strict-mode linters (basedpyright) bury real errors
        # under dozens of WARN lines. AGENT3_LSP_WARNINGS=1 brings warnings back.
        max_sev = 2 if _env_on("AGENT3_LSP_WARNINGS", False) else 1
        diags = [d for d in diags if int(d.get("severity", 1) or 1) <= max_sev]
        return _format(p, ws, diags)
    except Exception as exc:
        log.debug("lsp diagnostics unavailable for %s: %s", p, exc)
        with _SESSIONS_LOCK:
            if session is not None and _SESSIONS.get(key) is session:
                _SESSIONS.pop(key, None)
        if session is not None:
            try:
                session.close()
            except Exception:
                pass
        return []


def close_lsp_sessions(workspace: str | Path | None = None) -> None:
    """Close cached language servers (all, or only sessions for ``workspace``).

    Passing a workspace is important for short-lived eval rollouts: their workspaces
    are unique, so retaining one server per rollout would leak a process per execution.
    """
    with _SESSIONS_LOCK:
        if workspace is None:
            keys = list(_SESSIONS)
        else:
            target = str(Path(workspace).resolve())
            keys = [key for key in _SESSIONS if key[1] == target]
        sessions = [_SESSIONS.pop(key) for key in keys]
    for s in sessions:
        try:
            s.close()
        except Exception:
            pass


atexit.register(close_lsp_sessions)
