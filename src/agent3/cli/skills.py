"""``agent3 skills`` — search / install Hermes-compatible skills into the user library."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from .. import SLUG
from ..core import skills as SK
from ..infra import config


def _sources(extra: list[str] | None) -> list[Path]:
    roots = [config.user_skills_dir(), config.DEFAULT_SELF_DIR / "skills"]
    roots.extend(Path(item).expanduser() for item in extra or [])
    out: list[Path] = []
    seen: set[str] = set()
    for root in roots:
        key = str(root)
        if key not in seen:
            seen.add(key)
            out.append(root)
    return out


def _search(args: argparse.Namespace) -> int:
    roots = _sources(args.source)
    hits = SK.search_skills(args.query or "", roots, limit=args.limit)
    user_lib = config.user_skills_dir()
    builtin = config.DEFAULT_SELF_DIR / "skills"
    if args.json:
        rows = [
            {
                "name": s.name,
                "description": s.description,
                "path": str(s.path),
                "root": str(s.root),
                "source": s.source,
                "tags": list(s.tags),
                "installed": (user_lib / s.name).exists() or (builtin / s.name).exists(),
            }
            for s in hits
        ]
        print(
            json.dumps(
                {"query": args.query or "", "sources": [str(r) for r in roots], "skills": rows},
                ensure_ascii=False,
                indent=2,
            )
        )
        return 0
    if not hits:
        print(f"没有匹配的技能（搜索源：{', '.join(str(r) for r in roots)}）")
        return 1
    print(f"找到 {len(hits)} 个技能（搜索源：{', '.join(str(r) for r in roots)}）")
    for s in hits:
        installed = (user_lib / s.name).exists() or (builtin / s.name).exists()
        mark = "✓" if installed else " "
        desc = s.description.replace("\n", " ")
        if len(desc) > 120:
            desc = desc[:117] + "…"
        print(f"{mark} {s.name} — {desc}")
        print(f"    {s.root}")
    return 0


def _install(args: argparse.Namespace) -> int:
    dest_root = (
        config.user_skills_dir() if args.target == "home" else config.DEFAULT_SELF_DIR / "skills"
    )
    try:
        res = SK.install_skill(
            args.source,
            dest_root,
            force=args.force,
            manifest=args.target == "home",
            origin=args.origin,
        )
    except FileExistsError as exc:
        print(f"✗ {exc}", file=sys.stderr, flush=True)
        return 1
    except (ValueError, OSError) as exc:
        print(f"✗ {exc}", file=sys.stderr, flush=True)
        return 1
    if args.json:
        print(
            json.dumps(
                {
                    "name": res.name,
                    "source": str(res.source),
                    "destination": str(res.destination),
                    "files": res.files,
                    "bytes": res.bytes,
                },
                ensure_ascii=False,
            )
        )
        return 0
    print(f"✅ 已安装技能 '{res.name}'：{res.source} → {res.destination}")
    print(f"   {len(res.files)} 个文件 / {res.bytes} 字节")
    if args.target == "home":
        print(
            "   新会话和现有会话的下一轮都会自动装载（工作区同步，无需重启网关；同名内置文件不覆盖）"
        )
    else:
        print("   已写入默认 harness（self/skills），会被所有新会话与现有会话下一轮装载")
    return 0


def _list_modified(args: argparse.Namespace) -> int:
    rows = SK.list_modified_skills(config.user_skills_dir())
    if args.json:
        print(json.dumps({"skills": rows}, ensure_ascii=False, indent=2))
        return 0
    if not rows:
        print("没有 manifest 跟踪的技能（先用 skills install 安装）")
        return 0
    changed = [r for r in rows if r["status"] != "clean"]
    print(f"manifest 跟踪 {len(rows)} 个技能，{len(changed)} 个被修改/缺失：")
    for r in rows:
        if args.all or r["status"] != "clean":
            mark = {"clean": "✓", "modified": "~", "missing": "!"}.get(r["status"], "?")
            extra = f" [{r['origin']}]" if r.get("origin") else ""
            print(f"{mark} {r['name']}  {r['status']}{extra}")
    return 0


def _reset(args: argparse.Namespace) -> int:
    ok = SK.reset_skill_manifest(config.user_skills_dir(), args.name)
    if not ok:
        print(f"✗ '{args.name}' 不在 manifest 里", file=sys.stderr, flush=True)
        return 1
    print(f"✅ 已清除 manifest 条目 '{args.name}'（下次安装/同步会重新记录基线）")
    return 0


def cmd_skills(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog=f"{SLUG} skills",
        description="search and install Hermes-compatible skills (SKILL.md directories)",
    )
    sub = parser.add_subparsers(dest="action", required=True)

    p_search = sub.add_parser(
        "search", help="search local skill sources (name/description/tags/body)"
    )
    p_search.add_argument("query", nargs="?", default="")
    p_search.add_argument(
        "--source", action="append", default=None, help="extra skill root to scan (repeatable)"
    )
    p_search.add_argument("--limit", type=int, default=30)
    p_search.add_argument("--json", action="store_true")
    p_search.set_defaults(func=_search)

    p_install = sub.add_parser("install", help="install a local skill directory into the library")
    p_install.add_argument("source", help="skill directory (or a SKILL.md / tree with one skill)")
    p_install.add_argument("--force", action="store_true", help="replace an existing skill")
    p_install.add_argument(
        "--target",
        choices=("home", "self"),
        default="home",
        help="home = ~/.agent3/skills user library (default); self = default harness self/skills",
    )
    p_install.add_argument("--json", action="store_true")
    p_install.add_argument(
        "--origin", default="", help="provenance label recorded in the library manifest"
    )
    p_install.set_defaults(func=_install)

    p_mod = sub.add_parser(
        "list-modified", help="list manifest-tracked skills that changed since install"
    )
    p_mod.add_argument("--all", action="store_true", help="also show clean skills")
    p_mod.add_argument("--json", action="store_true")
    p_mod.set_defaults(func=_list_modified)

    p_reset = sub.add_parser(
        "reset", help="clear one skill's manifest baseline (future install re-baselines)"
    )
    p_reset.add_argument("name")
    p_reset.set_defaults(func=_reset)

    args = parser.parse_args(argv)
    return int(args.func(args))
