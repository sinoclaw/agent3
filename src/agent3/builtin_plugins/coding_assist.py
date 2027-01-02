"""Coding-assist middleware as a builtin plugin.

Injects post-write lint / read tracking / stale-write guard middleware inside
the core SecurityMiddleware (registered after security) when ``coding_assist``
is enabled.
"""

from __future__ import annotations

from pathlib import Path


def _safe_path(workspace: Path, raw: str) -> Path:
    text = str(raw or "").strip()
    if not text:
        raise ValueError("path is required")
    root = workspace.resolve()
    candidate = (
        (root / text.lstrip("/")).resolve() if text.startswith("/") else (root / text).resolve()
    )
    if candidate != root and root not in candidate.parents:
        raise ValueError("path is outside the workspace")
    return candidate


def register(api):
    if api.workspace is None:
        return
    if not api.feature_enabled("coding_assist", default=False):
        return
    from agent3.core.coding_assist import make_coding_assist_middleware

    api.register_middleware(
        make_coding_assist_middleware(api.workspace),
        default_on=True,
        feature="coding_assist",
    )

    from langchain_core.tools import tool

    ws = Path(api.workspace)

    @tool
    def lsp_definition(path: str, line: int, column: int) -> str:
        """Find the definition of the symbol at 1-based line/column in a workspace file."""
        from agent3.core import lsp_client

        try:
            p = _safe_path(ws, path)
        except ValueError as exc:
            return f"error: {exc}"
        out = lsp_client.lsp_definition(p, ws, int(line), int(column))
        return "\n".join(out) if out else "no definition found (or no LSP server installed)"

    @tool
    def lsp_references(path: str, line: int, column: int) -> str:
        """Find references to the symbol at 1-based line/column in a workspace file."""
        from agent3.core import lsp_client

        try:
            p = _safe_path(ws, path)
        except ValueError as exc:
            return f"error: {exc}"
        out = lsp_client.lsp_references(p, ws, int(line), int(column))
        return "\n".join(out) if out else "no references found (or no LSP server installed)"

    @tool
    def lsp_symbols(path: str) -> str:
        """List document symbols (classes/functions/methods) in a workspace file."""
        from agent3.core import lsp_client

        try:
            p = _safe_path(ws, path)
        except ValueError as exc:
            return f"error: {exc}"
        out = lsp_client.lsp_symbols(p, ws)
        return "\n".join(out) if out else "no symbols found (or no LSP server installed)"

    @tool
    def lsp_diagnostics(path: str) -> str:
        """Get current language-server diagnostics for a workspace file."""
        from agent3.core import lsp_client

        try:
            p = _safe_path(ws, path)
        except ValueError as exc:
            return f"error: {exc}"
        out = lsp_client.lsp_diagnostics(p, ws)
        return "\n".join(out) if out else "no diagnostics (or no LSP server installed)"

    for lsp_tool in (lsp_definition, lsp_references, lsp_symbols, lsp_diagnostics):
        api.register_tool(lsp_tool, default_on=True, feature="coding_assist")

    @tool
    def repo_map(query: str = "", limit: int = 80) -> str:
        """Outline project code symbols (classes/functions/methods) across the workspace."""
        from agent3.core.repo_map import build_repo_map

        return build_repo_map(ws, query=query, limit=int(limit))

    api.register_tool(repo_map, default_on=True, feature="coding_assist")

    import os as _os

    if str(_os.environ.get("AGENT3_VERIFY", "")).strip().lower() in {"1", "true", "yes", "on"}:

        @tool
        def verify_project(command: str = "", timeout: int = 120) -> str:
            """Run the project's detected test/lint command (from manifests) and return output.

            Leave command empty to pick the first detected verify command; never runs arbitrary shell.
            """
            from agent3.core import coding_context

            res = coding_context.run_verify(ws, command=command, timeout=float(timeout))
            if res.get("error") and "command" not in res:
                return f"verify failed: {res['error']}"
            lines = [f"$ {res.get('command', command)}", f"exit_code={res.get('returncode')}"]
            if res.get("error"):
                lines.append(f"error: {res['error']}")
            if res.get("output"):
                lines.append(str(res["output"]))
            if res.get("truncated"):
                lines.append("(output truncated at 4000 chars)")
            return "\n".join(lines)

        api.register_tool(verify_project, default_on=True, feature="coding_assist")
