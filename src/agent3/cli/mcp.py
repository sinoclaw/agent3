"""`agent3 mcp` — inspect and exercise configured MCP servers (list / test / call)."""

from __future__ import annotations

import argparse
import json

from .. import SLUG


def _client_for(server):
    from ..tools.mcp import make_client

    return make_client(server)


def cmd_mcp(argv: list[str] | None = None) -> int:  # noqa: PLR0912
    from ..tools import mcp

    parser = argparse.ArgumentParser(
        prog=f"{SLUG} mcp",
        description="MCP servers from ~/.agent3/mcp.json (or $AGENT3_MCP_CONFIG): list / test / call.",
    )
    sub = parser.add_subparsers(dest="action", required=True)
    p_list = sub.add_parser("list", help="list configured servers and their tools")
    p_list.add_argument("--json", action="store_true")
    p_test = sub.add_parser("test", help="connect to servers and report reachability")
    p_test.add_argument("server", nargs="?")
    p_call = sub.add_parser("call", help='call a tool: mcp call SERVER TOOL \'{"k":"v"}\'')
    p_call.add_argument("server")
    p_call.add_argument("tool")
    p_call.add_argument("arguments", nargs="?", default="{}")
    p_auth = sub.add_parser(
        "auth", help="OAuth for an MCP server: print URL, then exchange a code / show status"
    )
    p_auth.add_argument("server")
    p_auth.add_argument(
        "--code", default="", help="authorization code pasted back from the browser"
    )
    p_auth.add_argument("--redirect-uri", default="", help="OAuth redirect URI to use")
    p_auth.add_argument("--status", action="store_true", help="show stored token status")
    p_auth.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)

    path = mcp.mcp_config_path()
    try:
        servers = mcp.load_mcp_servers()
    except mcp.McpError as exc:
        print(f"error: {exc}")
        return 1
    if not servers:
        print(f"(no MCP servers configured: {path})")
        return 0

    if args.action == "auth":
        target = next((s for s in servers if s.name == args.server), None)
        if target is None:
            print(f"no such server: {args.server}")
            return 1
        from ..core import mcp_oauth

        try:
            if args.status:
                info = mcp_oauth.token_status(target.name)
                print(json.dumps(info, ensure_ascii=False) if args.json else str(info))
                return 0
            if not target.uses_oauth:
                print(
                    f"server {target.name!r} is not configured for OAuth; "
                    'add "auth": "oauth" or "oauth": {...} to its mcp.json entry'
                )
                return 1
            if args.code:
                res = mcp_oauth.complete_auth(target.name, args.code)
                print(
                    json.dumps(res, ensure_ascii=False, indent=2)
                    if args.json
                    else f"authorized: {target.name}"
                )
                return 0
            res = mcp_oauth.start_auth(
                target.name, target.url, target.oauth, redirect_uri=args.redirect_uri
            )
            if args.json:
                print(json.dumps(res, ensure_ascii=False, indent=2))
            else:
                print(f"Open this URL to authorize {target.name}:\n{res['authorize_url']}")
                print(
                    "After the redirect, copy the `code` query parameter and run:\n"
                    f"  agent3 mcp auth {target.name} --code <CODE>"
                )
            return 0
        except Exception as exc:
            print(f"error: {exc}")
            return 1

    if args.action == "list":
        rows = []
        for s in servers:
            row = {
                "name": s.name,
                "transport": s.transport,
                "target": s.url or s.command,
                "enabled": s.enabled,
                "tools": [],
                "error": "",
            }
            if s.enabled:
                try:
                    row["tools"] = [t.name for t in _client_for(s).list_tools()]
                except Exception as exc:
                    row["error"] = str(exc)[:200]
            rows.append(row)
        if args.json:
            print(json.dumps({"config": str(path), "servers": rows}, ensure_ascii=False, indent=2))
            return 0
        print(f"config: {path}")
        for r in rows:
            state = (
                "off"
                if not r["enabled"]
                else (f"error: {r['error']}" if r["error"] else f"{len(r['tools'])} tool(s)")
            )
            print(f"  {r['name']:<16} [{r['transport']}] {r['target']}  [{state}]")
            for t in r["tools"]:
                print(f"      · {t}")
        return 0

    if args.action == "test":
        targets = [s for s in servers if (args.server is None or s.name == args.server)]
        if not targets:
            print(f"no such server: {args.server}")
            return 1
        failed = 0
        for s in targets:
            if not s.enabled:
                print(f"{s.name}: disabled")
                continue
            try:
                tools = _client_for(s).list_tools()
                print(f"{s.name}: OK — {len(tools)} tool(s): " + ", ".join(t.name for t in tools))
            except Exception as exc:
                failed += 1
                print(f"{s.name}: FAIL — {str(exc)[:200]}")
        return 1 if failed else 0

    # call
    target = next((s for s in servers if s.name == args.server), None)
    if target is None:
        print(f"no such server: {args.server}")
        return 1
    try:
        arguments = json.loads(args.arguments or "{}")
        if not isinstance(arguments, dict):
            raise ValueError("arguments must be a JSON object")
    except Exception as exc:
        print(f"error: invalid arguments JSON: {exc}")
        return 1
    try:
        out = _client_for(target).call_tool(args.tool, arguments)
    except Exception as exc:
        print(f"error: {exc}")
        return 1
    print(out)
    return 0
