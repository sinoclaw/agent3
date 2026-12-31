"""``agent3 pairing`` — admission control for IM chats (paired.json, mode 0600)."""

from __future__ import annotations

import argparse
import json
import time
from pathlib import Path

from .. import SLUG
from ..channels.pairing import PAIRING_FILE, PairingStore


def _store(args: argparse.Namespace) -> PairingStore:
    return PairingStore(Path(args.output).expanduser() / PAIRING_FILE)


def _fmt_ts(ts: float | None) -> str:
    if not ts:
        return "-"
    return time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(float(ts)))


def _cmd_list(args: argparse.Namespace) -> int:
    store = _store(args)
    paired = store.list_paired()
    pending = store.list_pending()
    if args.json:
        print(
            json.dumps(
                {"store": str(store.path), "paired": paired, "pending": pending},
                ensure_ascii=False,
                indent=2,
            )
        )
        return 0
    print(f"store: {store.path}")
    print(f"paired ({len(paired)}):")
    if not paired:
        print("  (none)")
    for key, e in sorted(paired.items()):
        name = e.get("display_name") or ""
        note = e.get("note") or ""
        extra = " ".join(x for x in [f"({name})" if name else "", f"[{note}]" if note else ""] if x)
        print(f"  {key} {extra} paired_at={_fmt_ts(e.get('paired_at'))}".rstrip())
    print(f"pending ({len(pending)}):")
    if not pending:
        print("  (none)")
    for code, e in sorted(pending.items(), key=lambda kv: float(kv[1].get("created_at") or 0)):
        name = e.get("display_name") or ""
        left = max(0, int(float(e.get("expires_at") or 0) - time.time()))
        print(
            f"  {code}  {e.get('channel_id')}:{e.get('subject_id')}"
            f" {('(' + name + ')') if name else ''} expires_in={left}s"
        )
    return 0


def _cmd_approve(args: argparse.Namespace) -> int:
    store = _store(args)
    res = store.approve(args.code)
    if not res:
        print("未找到该配对码（可能已过期或已被使用）。", flush=True)
        return 1
    name = f" ({res.get('display_name')})" if res.get("display_name") else ""
    print(f"✅ 已授权：{res['identity']}{name} — 写入 {store.path}", flush=True)
    return 0


def _cmd_add(args: argparse.Namespace) -> int:
    store = _store(args)
    try:
        res = store.add(
            args.identity,
            display_name=args.display_name or "",
            note=args.note or "",
            chat_type=args.chat_type,
        )
    except ValueError as exc:
        print(f"✗ {exc}", flush=True)
        return 2
    print(f"✅ 已加入白名单：{res['identity']} — 写入 {store.path}", flush=True)
    return 0


def _cmd_revoke(args: argparse.Namespace) -> int:
    store = _store(args)
    removed = store.revoke(args.identity)
    if not removed:
        print(f"未找到已授权的：{args.identity}", flush=True)
        return 1
    for key in removed:
        print(f"🗑 已撤销：{key}", flush=True)
    return 0


def cmd_pairing(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog=f"{SLUG} pairing",
        description="IM admission control: list/approve/add/revoke paired chats",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=Path("gateway_runs"),
        help="gateway output dir (holds paired.json)",
    )
    sub = parser.add_subparsers(dest="action", required=True)

    p_list = sub.add_parser("list", help="show paired chats and pending pairing codes")
    p_list.add_argument("--json", action="store_true")
    p_list.set_defaults(func=_cmd_list)

    p_approve = sub.add_parser("approve", help="approve a pairing code shown in the chat")
    p_approve.add_argument("code")
    p_approve.set_defaults(func=_cmd_approve)

    p_add = sub.add_parser("add", help="whitelist a chat directly (channel_id:subject_id)")
    p_add.add_argument("identity")
    p_add.add_argument("--display-name", default="")
    p_add.add_argument("--note", default="")
    p_add.add_argument("--chat-type", default="direct")
    p_add.set_defaults(func=_cmd_add)

    p_revoke = sub.add_parser(
        "revoke", help="remove a paired chat (channel_id:subject_id or subject_id)"
    )
    p_revoke.add_argument("identity")
    p_revoke.set_defaults(func=_cmd_revoke)

    args = parser.parse_args(argv)
    return int(args.func(args))
