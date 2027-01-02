"""``agent3 skills`` — search / install Hermes-compatible skills into the user library."""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

from .. import SLUG
from ..core import self_review as SR
from ..core import skill_guard
from ..core import skill_hub as SKH
from ..core import skills as SK
from ..core.turn_engine import ESSENTIAL_SKILLS
from ..infra import config


def _sources(extra: list[str] | None) -> list[Path]:
    roots = [
        config.user_skills_dir(),
        config.bundled_skills_dir(),
        *([config.skill_create_dir()] if config.skill_create_dir() is not None else []),
        *config.external_skills_dirs(),
    ]
    roots.extend(Path(item).expanduser() for item in extra or [])
    out: list[Path] = []
    seen: set[str] = set()
    for root in roots:
        key = str(root)
        if key not in seen:
            seen.add(key)
            out.append(root)
    return out


def _project_rows(roots: list[Path], disabled: set[str]) -> list[dict]:
    rows = SK.readonly_library_entries(roots, tier="project", disabled=disabled)
    cache_dir = config.agent3_home() / "cache" / "project_skill_scans"
    for row in rows:
        if not row.get("valid"):
            row["quarantined"] = False
            continue
        scan = skill_guard.scan_skill_cached(Path(row["path"]).parent, cache_dir)
        row["quarantined"] = scan.get("verdict") == "dangerous"
        if row["quarantined"]:
            row["quarantine_findings"] = [
                f["pattern_id"] for f in scan.get("findings", []) if f.get("severity") == "critical"
            ]
    return rows


def _search(args: argparse.Namespace) -> int:
    roots = _sources(args.source)
    hits = SK.search_skills(args.query or "", roots, limit=args.limit)
    user_lib = config.user_skills_dir()
    builtin = config.bundled_skills_dir()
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
    if args.target == "home":
        dest_root = config.user_skills_dir()
    elif args.target == "create":
        create_dir = config.skill_create_dir()
        if create_dir is None:
            print(
                "✗ --target create 需要先配置 skills.create_dir（config.yaml 或 AGENT3_SKILLS_CREATE_DIR）",
                file=sys.stderr,
                flush=True,
            )
            return 1
        dest_root = create_dir
    else:
        dest_root = config.bundled_skills_dir()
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
    print(f"✅ 已安装技能 '{res.name}'：{res.source_ref or res.source} → {res.destination}")
    print(f"   {len(res.files)} 个文件 / {res.bytes} 字节")
    if args.target == "home":
        print(
            "   新会话和现有会话的下一轮都会自动装载（工作区同步，无需重启网关；同名内置文件不覆盖）"
        )
    elif args.target == "create":
        print("   已写入 skills.create_dir（优先级在用户库之后、external 之前）")
    else:
        print("   已写入默认内置技能目录（skills/），会被所有新会话与现有会话下一轮装载")
    return 0


def _browse(args: argparse.Namespace) -> int:
    limit = max(1, int(args.limit))
    page = max(1, int(args.page))
    try:
        report = SKH.search_hub(
            config.agent3_home(),
            args.query or "",
            tap=args.tap,
            limit=10_000,
            refresh=args.refresh,
        )
    except (ValueError, OSError) as exc:
        print(f"✗ {exc}", file=sys.stderr, flush=True)
        return 1
    total = int(report.get("total", len(report["results"])))
    pages = max(1, (total + limit - 1) // limit)
    page = min(page, pages)
    start = (page - 1) * limit
    page_rows = report["results"][start : start + limit]
    payload = {
        "query": report.get("query", ""),
        "taps": report.get("taps", 0),
        "total": total,
        "page": page,
        "limit": limit,
        "pages": pages,
        "results": page_rows,
        "errors": report.get("errors", []),
    }
    if args.json:
        print(json.dumps(payload, ensure_ascii=False, indent=2))
        return 0
    for err in payload["errors"]:
        print(f"! tap {err['tap']}: {err['error']}", file=sys.stderr)
    if not payload["taps"]:
        print("未配置 tap（使用 `agent3 skills tap add <dir|owner/repo|url>` 添加）")
        return 0
    print(f"共 {total} 个技能 · 第 {page}/{pages} 页（每页 {limit}）")
    for row in page_rows:
        print(f"{row['tap']}/{row['name']}  {row['description']}")
    return 0


def _list_modified(args: argparse.Namespace) -> int:
    if getattr(args, "bundled", False):
        rows = SK.list_modified_bundled_skills(
            config.bundled_skills_dir(), config.known_session_workspaces()
        )
        if args.json:
            print(json.dumps({"skills": rows}, ensure_ascii=False, indent=2))
            return 0
        if not rows:
            print("没有修改过的内置技能工作区副本")
            return 0
        for r in rows:
            print(f"~ {r['name']}  {r['workspace']}")
        return 0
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
    if SK.reset_skill_manifest(config.user_skills_dir(), args.name):
        print(f"✅ 已清除 manifest 条目 '{args.name}'（下次安装/同步会重新记录基线）")
        return 0
    self_source = config.bundled_skills_dir()
    if args.name in SK.bundled_skill_names(self_source):
        workspaces = config.known_session_workspaces()
        if getattr(args, "restore", False):
            if not getattr(args, "yes", False):
                print(
                    f"需要 --yes 确认：将把现有工作区副本归档到 .agent3/skill_backups 后从内置源恢复 '{args.name}'",
                    file=sys.stderr,
                    flush=True,
                )
                return 1
            results = [
                SK.restore_bundled_skill_in_workspace(ws, self_source, args.name)
                for ws in workspaces
            ]
            if args.json:
                print(
                    json.dumps(
                        {"name": args.name, "action": "restored", "results": results},
                        ensure_ascii=False,
                    )
                )
            else:
                print(f"✅ 已恢复内置技能 '{args.name}'（{len(results)} 个工作区，旧副本已归档）")
            return 0
        # re-baseline workspace seed to the current copy so future upstream updates apply
        changed = 0
        for ws in workspaces:
            seed = SK._read_ws_seed(ws)
            current = SK._skill_tree_digests(ws / "skills" / args.name)
            if not current:
                continue
            for key in list(seed):
                if key.startswith(f"skills/{args.name}/"):
                    seed.pop(key, None)
            for rel, digest in current.items():
                seed[f"skills/{args.name}/{rel}"] = digest
            SK._write_ws_seed(ws, seed)
            changed += 1
        if args.json:
            print(
                json.dumps(
                    {"name": args.name, "action": "manifest_cleared", "workspaces": changed},
                    ensure_ascii=False,
                )
            )
        else:
            print(f"✅ 已重置内置技能 '{args.name}' 的 seed 基线（{changed} 个工作区）")
        return 0
    print(f"✗ '{args.name}' 不在 manifest 里（也不是内置技能）", file=sys.stderr, flush=True)
    return 1


def _list(args: argparse.Namespace) -> int:
    rows = SK.library_entries(config.user_skills_dir())
    for row in rows:
        row.setdefault("tier", "user")
        row.setdefault("read_only", False)
    external_roots = config.external_skills_dirs()
    project_roots: list[Path] = []
    if config.project_skills_discovery():
        root = SK.find_project_root(Path.cwd())
        if root is not None and config.is_project_root_trusted(root):
            project_roots = SK.candidate_project_skill_dirs(root)
    disabled_readonly = config.configured_disabled_skills() | SK.read_disabled(
        config.user_skills_dir()
    )
    create_dir = config.skill_create_dir()
    create_roots = [create_dir] if create_dir is not None else []
    rows.extend(
        SK.readonly_library_entries(
            [config.bundled_skills_dir()], tier="builtin", disabled=disabled_readonly
        )
    )
    rows.extend(
        SK.readonly_library_entries(create_roots, tier="create", disabled=disabled_readonly)
    )
    rows.extend(
        SK.readonly_library_entries(external_roots, tier="external", disabled=disabled_readonly)
    )
    project_rows = _project_rows(project_roots, disabled_readonly)
    quarantined = sorted(r["name"] for r in project_rows if r.get("quarantined"))
    rows.extend(r for r in project_rows if not r.get("quarantined"))
    source_filter = str(getattr(args, "source", "all") or "all").lower()
    if source_filter in {"local", "user"}:
        source_filter = "user"
    if source_filter != "all":
        rows = [r for r in rows if r.get("tier") == source_filter]
    if getattr(args, "enabled_only", False):
        rows = [
            r
            for r in rows
            if not r.get("disabled") and not r.get("revoked") and not r.get("quarantined")
        ]
    if args.json:
        print(
            json.dumps(
                {
                    "skills": rows,
                    "source": source_filter,
                    "tiers": {
                        "user": config.user_skills_dir().as_posix(),
                        "builtin": config.bundled_skills_dir().as_posix(),
                        "create": [p.as_posix() for p in create_roots],
                        "external": [p.as_posix() for p in external_roots],
                        "project": [p.as_posix() for p in project_roots],
                        "project_quarantined": quarantined,
                    },
                },
                ensure_ascii=False,
                indent=2,
            )
        )
        return 0
    if quarantined:
        print(
            f"! 已隔离 {len(quarantined)} 个项目技能（dangerous）：{', '.join(quarantined)}",
            file=sys.stderr,
            flush=True,
        )
    if not rows:
        print("没有匹配技能" if source_filter != "all" else "用户技能库为空")
        return 0
    print(f"共 {len(rows)} 个技能（source={source_filter}）：")
    for row in rows:
        mark = {
            "clean": "✓",
            "modified": "~",
            "unmanaged": "+",
            "invalid": "!",
            "missing": "!",
        }.get(row.get("status", ""), "?")
        desc = str(row.get("description") or row.get("error") or "").replace("\n", " ")
        if len(desc) > 80:
            desc = desc[:77] + "…"
        origin = f" [{row.get('origin')}]" if row.get("origin") else ""
        flags = ""
        if row.get("revoked"):
            flags += " [revoked]"
        if row.get("disabled"):
            flags += " [disabled]"
        if row.get("locked"):
            flags += " [locked]"
        if row.get("pinned"):
            flags += " [pinned]"
        if row.get("state") and row.get("state") not in ("active", "untracked"):
            flags += f" [{row['state']}]"
        if row.get("tier") in {"external", "project", "create"}:
            flags += f" [{row['tier']} read-only]"
        print(f"{mark} {row['name']}  {desc}{origin}{flags}")
    return 0


def _trust(args: argparse.Namespace) -> int:
    if getattr(args, "path", None):
        root = Path(args.path).expanduser().resolve()
        if not root.is_dir():
            print(f"✗ 不是目录：{root}", file=sys.stderr, flush=True)
            return 1
    else:
        root = SK.find_project_root(Path.cwd())
        if root is None:
            print(
                "✗ 当前不在 git 仓库内；请从项目目录运行或显式传入项目根路径",
                file=sys.stderr,
                flush=True,
            )
            return 1
    trusted = [p.resolve() for p in config.trusted_project_dirs()]
    if getattr(args, "trust", True):
        already = root in trusted
        if not already:
            trusted.append(root)
            config.update_skills_config({"trusted_project_dirs": [str(p) for p in trusted]})
        count = sum(len(SK.iter_skills(d)) for d in SK.candidate_project_skill_dirs(root))
        payload = {"trusted": str(root), "already": already, "skills": count}
        if args.json:
            print(json.dumps(payload, ensure_ascii=False))
        else:
            print(f"✅ 已信任项目：{root}")
            if count:
                print(f"   {count} 个项目技能将在该仓库内会话中加载（高于用户库/内置层）")
            else:
                print("   暂无项目技能——可放到 .agent3/skills/ 或 .agents/skills/")
        return 0
    if root not in trusted:
        if args.json:
            print(json.dumps({"trusted": str(root), "removed": False}, ensure_ascii=False))
        else:
            print(f"{root} 未被信任。")
        return 0
    kept = [p for p in trusted if p != root]
    config.update_skills_config({"trusted_project_dirs": [str(p) for p in kept]})
    if args.json:
        print(json.dumps({"trusted": str(root), "removed": True}, ensure_ascii=False))
    else:
        print(f"✅ 已取消信任：{root}（该项目技能将不再加载）")
    return 0


def _opt_out(args: argparse.Namespace) -> int:
    res = SK.set_bundled_opt_out(config.no_bundled_skills_marker(), True)
    if not res["ok"]:
        print(f"✗ {res['message']}", file=sys.stderr, flush=True)
        return 1
    if not args.remove:
        if args.json:
            print(
                json.dumps(
                    {
                        "ok": True,
                        "opt_out": True,
                        "marker": res["marker"],
                        "changed": res["changed"],
                    },
                    ensure_ascii=False,
                )
            )
        else:
            print(f"✅ {res['message']}（marker: {res['marker']}）")
        return 0
    workspaces = config.known_session_workspaces()
    preview = SK.remove_pristine_bundled_skills(
        workspaces, config.bundled_skills_dir(), dry_run=True
    )
    if not args.yes:
        payload = {"ok": False, "needs_yes": True, **preview}
        if args.json:
            print(json.dumps(payload, ensure_ascii=False))
        else:
            print(
                f"将删除 {len(preview['removed'])} 个未修改的内置技能副本（{len(workspaces)} 个工作区）；"
                "需要 --yes 确认，未执行删除。"
            )
            if preview["removed"]:
                print("  " + ", ".join(preview["removed"][:20]))
        return 1
    result = SK.remove_pristine_bundled_skills(
        workspaces, config.bundled_skills_dir(), dry_run=False
    )
    if args.json:
        print(json.dumps({"ok": True, "opt_out": True, **result}, ensure_ascii=False))
    else:
        print(f"✅ {res['message']}")
        print(
            f"   已删除 {len(result.get('removed_copies', result['removed']))} 个未修改内置副本（用户改过的保留）"
        )
    return 0


def _opt_in(args: argparse.Namespace) -> int:
    res = SK.set_bundled_opt_out(config.no_bundled_skills_marker(), False)
    if not res["ok"]:
        print(f"✗ {res['message']}", file=sys.stderr, flush=True)
        return 1
    seeded: list[str] = []
    if args.sync:
        names = SK.bundled_skill_names(config.bundled_skills_dir())
        for ws in config.known_session_workspaces():
            for name in names:
                if (ws / "skills" / name).exists():
                    continue
                result = SK.restore_bundled_skill_in_workspace(
                    ws, config.bundled_skills_dir(), name
                )
                if result.get("ok"):
                    seeded.append(f"{ws}:{name}")
    if args.json:
        print(
            json.dumps(
                {
                    "ok": True,
                    "opt_out": False,
                    "marker": res["marker"],
                    "changed": res["changed"],
                    "seeded": seeded,
                },
                ensure_ascii=False,
            )
        )
    else:
        print(f"✅ {res['message']}")
        if args.sync:
            print(f"   已重新 seed {len(seeded)} 个内置技能副本")
    return 0


def _inspect(args: argparse.Namespace) -> int:
    try:
        info = SK.skill_info(config.user_skills_dir(), args.name)
    except ValueError:
        roots = list(config.external_skills_dirs())
        create_dir = config.skill_create_dir()
        if create_dir is not None:
            roots.insert(0, create_dir)
        roots.append(config.bundled_skills_dir())
        project_roots: list[Path] = []
        if config.project_skills_discovery():
            root = SK.find_project_root(Path.cwd())
            if root is not None and config.is_project_root_trusted(root):
                project_roots = SK.candidate_project_skill_dirs(root)
                roots.extend(project_roots)
        found = SK.find_readonly_skill(roots, args.name)
        if found is None:
            try:
                hub_hit = SKH.resolve_hub_skill(config.agent3_home(), args.name)
                if hub_hit.get("type") == "registry":
                    origin = f"hub:{hub_hit['tap']}"
                    source = str(hub_hit.get("source") or "")
                    info = {
                        "name": hub_hit.get("name") or args.name,
                        "description": str(hub_hit.get("description") or ""),
                        "tags": list(hub_hit.get("tags") or []),
                        "path": "",
                        "status": "available",
                        "digest": str(hub_hit.get("digest") or ""),
                        "origin": origin,
                        "source": source,
                        "trust_level": SK.skill_trust_level(origin, source),
                        "disabled": False,
                        "revoked": False,
                        "locked": False,
                        "pinned": False,
                        "files": [],
                        "bytes": 0,
                        "preview": "",
                    }
                    if args.json:
                        print(json.dumps(info, ensure_ascii=False, indent=2))
                        return 0
                    print(f"name:        {info['name']}")
                    print(f"description: {info['description']}")
                    print("path:        -")
                    print(f"status:      {info['status']}")
                    print(f"digest:      {info['digest']}")
                    print(f"origin:      {info['origin']}")
                    print(f"source:      {info['source'] or '-'}")
                    print(f"trust:       {info['trust_level']}")
                    print("files:       0 (0 bytes)")
                    print("preview:     registry metadata only (install to read SKILL.md)")
                    return 0
                taps = SKH.load_taps(config.agent3_home())
                entry = taps[hub_hit["tap"]]
                tap_root = SKH._tap_root(config.agent3_home(), hub_hit["tap"], entry, False)
                rel = str(hub_hit.get("path") or "")
                skill = SK.load_skill(tap_root / rel if rel and rel != "." else tap_root)
                origin = f"hub:{hub_hit['tap']}"
                info = {
                    "name": skill.name,
                    "description": skill.description,
                    "tags": list(skill.tags),
                    "path": str(skill.path),
                    "status": "available",
                    "digest": SK.skill_digest(skill.root),
                    "origin": origin,
                    "source": str(hub_hit.get("source") or ""),
                    "trust_level": SK.skill_trust_level(origin, str(hub_hit.get("source") or "")),
                    "disabled": False,
                    "revoked": False,
                    "locked": False,
                    "pinned": False,
                    "files": [
                        {"path": rel, "bytes": size} for rel, size in SK._skill_files(skill.root)
                    ],
                    "bytes": sum(size for _, size in SK._skill_files(skill.root)),
                    "preview": "\n".join(skill.path.read_text(encoding="utf-8").splitlines()[:50]),
                }
                if args.json:
                    print(json.dumps(info, ensure_ascii=False, indent=2))
                    return 0
                print(f"name:        {info['name']}")
                print(f"description: {info['description']}")
                print(f"path:        {info['path']}")
                print(f"status:      {info['status']}")
                print(f"digest:      {info['digest']}")
                print(f"origin:      {info['origin']}")
                print(f"trust:       {info['trust_level']}")
                print(f"files:       {len(info['files'])} ({info['bytes']} bytes)")
                print("SKILL.md (first 50 lines):")
                print(info["preview"])
                return 0
            except ValueError as hub_exc:
                print(f"✗ {hub_exc}", file=sys.stderr, flush=True)
                return 1
        source_root, skill = found
        status = "read-only"
        if any(skill.root.resolve().is_relative_to(Path(pr).resolve()) for pr in project_roots):
            cache_dir = config.agent3_home() / "cache" / "project_skill_scans"
            scan = skill_guard.scan_skill_cached(skill.root, cache_dir)
            if scan.get("verdict") == "dangerous":
                status = "quarantined"
        info = SK.readonly_skill_info(source_root, skill, status=status)
    if args.json:
        print(json.dumps(info, ensure_ascii=False, indent=2))
        return 0
    print(f"name:        {info['name']}")
    print(f"description: {info['description']}")
    print(f"path:        {info['path']}")
    print(f"status:      {info['status']}")
    flags = [
        label
        for key, label in (
            ("disabled", "disabled"),
            ("revoked", "revoked"),
            ("locked", "locked"),
            ("pinned", "pinned"),
        )
        if info.get(key)
    ]
    print(f"flags:       {', '.join(flags) or '-'}")
    print(f"digest:      {info['digest']}")
    print(f"origin:      {info['origin'] or '-'}")
    print(f"source:      {info['source'] or '-'}")
    if info.get("trust_level"):
        print(f"trust:       {info['trust_level']}")
    print(f"files:       {len(info['files'])} ({info['bytes']} bytes)")
    if info.get("preview"):
        print("SKILL.md (first 50 lines):")
        print(info["preview"])
    return 0


def _audit(args: argparse.Namespace) -> int:
    report = SK.audit_library(config.user_skills_dir(), name=args.name, deep=args.deep)
    if not args.json and args.deep:
        verdicts = {
            str(r.get("guard_verdict"))
            for r in report["results"]
            if r.get("guard_verdict") and r.get("guard_verdict") != "skipped"
        }
        if verdicts:
            print(f"skills_guard verdicts: {', '.join(sorted(verdicts))}")
        summary = report["summary"]
        print(
            f"skills_guard 扫描 {summary.get('guard_scanned', 0)} 个 / "
            f"跳过 {summary.get('guard_skipped', 0)} 个（builtin/user/agent-created）"
        )
        trust = summary.get("trust") or {}
        if trust:
            print("信任层级：" + " / ".join(f"{k} {v}" for k, v in sorted(trust.items())))
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        summary = report["summary"]
        print(
            f"审计 {summary['skills']} 个技能：{summary['errors']} 个错误，"
            f"{summary['warnings']} 个警告"
        )
        for row in report["results"]:
            for issue in row["issues"]:
                mark = "✗" if issue["severity"] == "error" else "!"
                print(f"{mark} {row['name']}: [{issue['code']}] {issue['message']}")
    return 0 if report["ok"] else 1


def _toggle_skill(name: str, disabled: bool) -> tuple[dict[str, object] | None, str | None]:
    try:
        return SK.set_skill_disabled(config.user_skills_dir(), name, disabled), None
    except (ValueError, OSError) as exc:
        external_roots = config.external_skills_dirs()
        create_dir = config.skill_create_dir()
        create_roots = [create_dir] if create_dir is not None else []
        project_roots: list[Path] = []
        if config.project_skills_discovery():
            root = SK.find_project_root(Path.cwd())
            if root is not None and config.is_project_root_trusted(root):
                project_roots = SK.candidate_project_skill_dirs(root)
        found = SK.find_readonly_skill(external_roots, name)
        tier = "external" if found is not None else None
        if found is None:
            found = SK.find_readonly_skill(create_roots, name)
            tier = "create" if found is not None else tier
        if found is None:
            found = SK.find_readonly_skill(project_roots, name)
            tier = "project" if found is not None else tier
        if found is None and name in SK.bundled_skill_names(config.bundled_skills_dir()):
            tier = "builtin"
        if tier is None:
            return None, str(exc)
        names = config.configured_disabled_skills()
        if disabled:
            names.add(name)
        else:
            names.discard(name)
        config.update_skills_config({"disabled": sorted(names)})
        return {"name": name, "disabled": disabled, "tier": tier}, None


def _set_disabled(args: argparse.Namespace, disabled: bool) -> int:
    result, error = _toggle_skill(args.name, disabled)
    if result is None:
        print(f"✗ {error}", file=sys.stderr, flush=True)
        return 1
    if args.json:
        print(json.dumps(result, ensure_ascii=False))
    else:
        state = "disabled" if disabled else "enabled"
        print(f"✅ {result['name']}: {state}（下一回合/重载后生效）")
    return 0


def _repair_official(args: argparse.Namespace) -> int:
    bundled = config.bundled_skills_dir()
    if args.name not in SK.bundled_skill_names(bundled):
        print(f"✗ '{args.name}' 不是内置技能", file=sys.stderr, flush=True)
        return 1
    workspaces = (
        [Path(args.workspace).expanduser()]
        if getattr(args, "workspace", None)
        else config.known_session_workspaces()
    )
    needs_confirm = bool(args.restore and not args.yes)
    try:
        result = SK.repair_official_bundled_skill(
            workspaces, bundled, args.name, restore=args.restore, dry_run=needs_confirm
        )
    except (ValueError, OSError) as exc:
        print(f"✗ {exc}", file=sys.stderr, flush=True)
        return 1
    if args.json:
        payload = {"needs_yes": needs_confirm, **result}
        print(json.dumps(payload, ensure_ascii=False, indent=2))
    else:
        for row in result["results"]:
            print(f"{row['action']:<16} {row['workspace']}")
        if needs_confirm:
            print(
                "需要 --yes 确认：将先归档被修改的工作区副本，再从内置源恢复",
                file=sys.stderr,
                flush=True,
            )
        else:
            print(
                f"✅ repair-official '{args.name}'：补回 {len(result['backfilled'])}，"
                f"恢复 {len(result['restored'])}，保留修改 {len(result['kept'])}"
            )
    return 1 if needs_confirm else 0


def _config(args: argparse.Namespace) -> int:
    """Non-interactive equivalent of Hermes' ``skills config``."""
    if args.name:
        if not args.state:
            print("✗ 需要 <name> on|off", file=sys.stderr, flush=True)
            return 1
        state = args.state.strip().lower()
        if state not in {
            "on",
            "off",
            "enable",
            "disable",
            "enabled",
            "disabled",
            "1",
            "0",
            "true",
            "false",
        }:
            print(f"✗ 无效状态：{args.state}（使用 on/off）", file=sys.stderr, flush=True)
            return 1
        disabled = state in {"off", "disable", "disabled", "0", "false"}
        return _set_disabled(args, disabled)
    rows = SK.library_entries(config.user_skills_dir())
    for row in rows:
        row.setdefault("tier", "user")
        row.setdefault("read_only", False)
    disabled_readonly = config.configured_disabled_skills() | SK.read_disabled(
        config.user_skills_dir()
    )
    create_dir = config.skill_create_dir()
    create_roots = [create_dir] if create_dir is not None else []
    external_roots = config.external_skills_dirs()
    project_roots: list[Path] = []
    if config.project_skills_discovery():
        root = SK.find_project_root(Path.cwd())
        if root is not None and config.is_project_root_trusted(root):
            project_roots = SK.candidate_project_skill_dirs(root)
    rows.extend(
        SK.readonly_library_entries(
            [config.bundled_skills_dir()], tier="builtin", disabled=disabled_readonly
        )
    )
    rows.extend(
        SK.readonly_library_entries(create_roots, tier="create", disabled=disabled_readonly)
    )
    rows.extend(
        SK.readonly_library_entries(external_roots, tier="external", disabled=disabled_readonly)
    )
    rows.extend(_project_rows(project_roots, disabled_readonly))
    for row in rows:
        if row.get("tier") == "user" and row.get("name") in disabled_readonly:
            row["disabled"] = True
    if args.json:
        print(json.dumps({"skills": rows}, ensure_ascii=False, indent=2))
        return 0
    if not rows:
        print("没有可用技能")
        return 0
    enabled = sum(1 for r in rows if not r.get("disabled") and not r.get("quarantined"))
    print(f"技能配置：{enabled}/{len(rows)} enabled")
    for row in sorted(rows, key=lambda r: (str(r.get("tier", "")), str(r.get("name", "")))):
        if row.get("quarantined"):
            mark = "blk"
        elif row.get("disabled"):
            mark = "off"
        else:
            mark = "on "
        tier = row.get("tier", "")
        extra = " [quarantined]" if row.get("quarantined") else ""
        print(
            f"[{mark}] {row.get('tier', '')}:{row.get('name', '')}  {row.get('description', '')[:60]} ({tier}){extra}"
        )
    return 0


def _disable(args: argparse.Namespace) -> int:
    return _set_disabled(args, True)


def _enable(args: argparse.Namespace) -> int:
    return _set_disabled(args, False)


def _diff(args: argparse.Namespace) -> int:
    try:
        result = SK.diff_skill(config.user_skills_dir(), args.name)
    except (ValueError, OSError) as exc:
        if args.name in SK.bundled_skill_names(config.bundled_skills_dir()):
            workspaces = (
                [Path(args.workspace).expanduser()]
                if getattr(args, "workspace", None)
                else config.known_session_workspaces()
            )
            try:
                result = SK.diff_bundled_skill(config.bundled_skills_dir(), args.name, workspaces)
            except (ValueError, OSError) as exc2:
                print(f"✗ {exc2}", file=sys.stderr, flush=True)
                return 1
            if args.json:
                print(json.dumps(result, ensure_ascii=False))
                return 0
            if not result["workspaces"]:
                print(
                    f"✗ '{args.name}' 没有工作区副本（可用 --workspace 指定）",
                    file=sys.stderr,
                    flush=True,
                )
                return 1
            for row in result["workspaces"]:
                if row["changed"]:
                    print(f"== {row['workspace']} ==")
                    print(row["diff"], end="")
                else:
                    print(f"'{args.name}' @ {row['workspace']} 与内置源一致（无差异）")
            return 0
        print(f"✗ {exc}", file=sys.stderr, flush=True)
        return 1
    if args.json:
        print(json.dumps(result, ensure_ascii=False))
        return 0
    if not result["changed"]:
        print(f"'{result['name']}' 与源一致（无差异）")
    else:
        print(result["diff"], end="")
    return 0


def _set_pin(args: argparse.Namespace, pinned: bool) -> int:
    try:
        result = SK.set_skill_pin(config.user_skills_dir(), args.name, pinned)
    except (ValueError, OSError) as exc:
        print(f"✗ {exc}", file=sys.stderr, flush=True)
        return 1
    if args.json:
        print(json.dumps(result, ensure_ascii=False))
    else:
        print(f"✅ {result['name']}: {'pinned' if pinned else 'unpinned'}")
    return 0


def _pin(args: argparse.Namespace) -> int:
    return _set_pin(args, True)


def _unpin(args: argparse.Namespace) -> int:
    return _set_pin(args, False)


def _pending_list(args: argparse.Namespace) -> int:
    rows = SR.list_pending(config.user_skills_dir())
    if args.json:
        print(json.dumps({"pending": rows}, ensure_ascii=False, indent=2))
        return 0
    if not rows:
        print("没有待审批的技能改动")
        return 0
    for row in rows:
        names = ", ".join(
            f"{a.get('op', '?')} {a.get('name', '?')}" for a in row.get("actions", [])
        )
        print(f"{row['id']}  {row.get('source', '')}  {names}")
    return 0


def _pending_show(args: argparse.Namespace) -> int:
    item = SR.get_pending(config.user_skills_dir(), args.pending_id)
    if item is None:
        print(f"✗ pending skill action not found: {args.pending_id!r}", file=sys.stderr, flush=True)
        return 1
    print(json.dumps(item, ensure_ascii=False, indent=2))
    return 0


def _pending_approve(args: argparse.Namespace) -> int:
    try:
        result = SR.approve_pending(config.user_skills_dir(), args.pending_id)
    except (ValueError, OSError) as exc:
        print(f"✗ 审批失败：{exc}", file=sys.stderr, flush=True)
        return 1
    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    else:
        names = ", ".join(f"{c['op']} {c['name']}" for c in result["changes"]) or "-"
        print(f"✅ 已批准 {result['id']}：{names}")
    return 0


def _pending_reject(args: argparse.Namespace) -> int:
    try:
        result = SR.reject_pending(config.user_skills_dir(), args.pending_id)
    except (ValueError, OSError) as exc:
        print(f"✗ 拒绝失败：{exc}", file=sys.stderr, flush=True)
        return 1
    if args.json:
        print(json.dumps(result, ensure_ascii=False))
    else:
        print(f"✅ 已拒绝 {result['id']}")
    return 0


def _curator_status(args: argparse.Namespace) -> int:
    report = SK.curator_status(config.user_skills_dir())
    report["stale_after_days"] = config.curator_stale_after_days()
    report["archive_after_days"] = config.curator_archive_after_days()
    report["archive_ttl_days"] = config.curator_archive_ttl_days()
    report["auto_enabled"] = config.curator_enabled()
    report["interval_hours"] = config.curator_interval_hours()
    report["min_idle_hours"] = config.curator_min_idle_hours()
    report["backup_enabled"] = config.curator_backup_enabled()
    report["backup_keep"] = config.curator_backup_keep()
    report["consolidate"] = config.curator_consolidate()
    report["prune_builtins"] = config.curator_prune_builtins()
    report["write_approval"] = config.write_approval_skills()
    report["guard_agent_created"] = config.guard_agent_created_skills()
    report["template_vars"] = config.skill_template_vars()
    report["index_desc_limit"] = config.skill_index_desc_limit()
    root = config.user_skills_dir()
    report["pending"] = len(SR.list_pending(root))
    backups = SK.list_library_backups(root.parent / SK.BACKUP_DIR)
    report["backups"] = len(backups)
    report["last_backup"] = (
        time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(backups[0]["mtime"])) if backups else None
    )
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
        return 0
    states = report.get("states") or {}
    lifecycle = " / ".join(f"{k} {v}" for k, v in sorted(states.items())) or "none"
    auto = "off" if not report["auto_enabled"] else ("paused" if report["paused"] else "running")
    print(
        f"技能维护：库内 {report['skills']}，tracked {report['tracked']}；{lifecycle}；"
        f"pinned {report['pinned']} / locked {report.get('locked', 0)} / "
        f"disabled {report['disabled']} / revoked {report['revoked']}；"
        f"待审批 {report['pending']} / 备份 {report['backups']}；自动策展 {auto}；"
        f"写入审批 {'on' if report['write_approval'] else 'off'} / "
        f"创建守卫 {'on' if report['guard_agent_created'] else 'off'}；"
        f"LLM 合并 {'on' if report['consolidate'] else 'off'}；"
        f"清理内置 {'on' if report['prune_builtins'] else 'off'}"
    )
    if report.get("last_run_at"):
        print(f"最近 curate 运行时间戳：{report['last_run_at']}")
    return 0


def _curator_pause(args: argparse.Namespace) -> int:
    result = SK.set_curator_paused(config.user_skills_dir(), bool(args.paused))
    if args.json:
        print(json.dumps(result, ensure_ascii=False))
    else:
        print(f"✅ 自动策展已{'暂停' if result['paused'] else '恢复'}")
    return 0


def _curator_lock(args: argparse.Namespace) -> int:
    try:
        result = SK.set_skill_locked(config.user_skills_dir(), args.name, bool(args.locked))
    except (ValueError, OSError) as exc:
        print(f"✗ {exc}", file=sys.stderr, flush=True)
        return 1
    if args.json:
        print(json.dumps(result, ensure_ascii=False))
    elif result["locked"]:
        print(
            f"✅ 已锁定 '{result['name']}'：self-review、安装/重装、归档/卸载与工作区文件写入将拒绝改动；"
            "用 `skills curator unlock` 解锁"
        )
    else:
        print(f"✅ 已解锁 '{result['name']}'")
    return 0


def _curator_usage(args: argparse.Namespace) -> int:
    rows = SK.curator_usage_rows(config.user_skills_dir())
    if args.json:
        print(json.dumps({"skills": rows}, ensure_ascii=False, indent=2))
        return 0
    if not rows:
        print("没有 usage 记录")
        return 0
    for row in rows:
        last = row.get("last_used_at") or "-"
        print(
            f"{row['name']}  state={row['state']}  used={row['used_count']}  "
            f"last={last}{'  [pinned]' if row.get('pinned') else ''}"
        )
    return 0


def _curator_ledger(args: argparse.Namespace) -> int:
    rows = SK.read_curator_ledger(config.user_skills_dir(), limit=args.limit)
    if args.json:
        print(json.dumps({"entries": rows}, ensure_ascii=False, indent=2))
        return 0
    if not rows:
        print("curator ledger 为空")
        return 0
    for doc in rows:
        for action in doc.get("actions") or []:
            print(
                f"{doc.get('id', '')}  {doc.get('date', '')}  "
                f"{action.get('action', ''):<16} {action.get('name', '')}  "
                f"{action.get('archived_to', '')}".rstrip()
            )
    return 0


def _curator_archive(args: argparse.Namespace) -> int:
    try:
        result = SK.archive_curator_skill(config.user_skills_dir(), args.name)
    except (ValueError, OSError) as exc:
        print(f"✗ {exc}", file=sys.stderr, flush=True)
        return 1
    if args.json:
        print(json.dumps(result, ensure_ascii=False))
    else:
        print(f"✅ 已归档 '{result['name']}' → {result['archived']}")
    return 0


def _curator_list_archived(args: argparse.Namespace) -> int:
    rows = [p.name for p in SK.list_archives(config.user_skills_dir())]
    if args.json:
        print(json.dumps({"archives": rows}, ensure_ascii=False, indent=2))
        return 0
    if not rows:
        print("没有归档技能")
        return 0
    for name in rows:
        print(name)
    return 0


def _curator_unmanaged(args: argparse.Namespace) -> int:
    rows = SK.curator_list_unmanaged(config.user_skills_dir())
    if args.json:
        print(json.dumps({"skills": rows}, ensure_ascii=False, indent=2))
        return 0
    if not rows:
        print("没有未纳管的技能")
        return 0
    for row in rows:
        print(f"{row['name']}  {row.get('description', '')}")
    print(f"共 {len(rows)} 个；用 `skills curator adopt <name>` 或 `--all-unmanaged --apply` 纳管")
    return 0


def _curator_adopt(args: argparse.Namespace) -> int:
    try:
        result = SK.curator_adopt_skills(
            config.user_skills_dir(),
            args.names,
            all_unmanaged=bool(args.all_unmanaged),
            apply=bool(args.apply),
        )
    except (ValueError, OSError) as exc:
        print(f"✗ {exc}", file=sys.stderr, flush=True)
        return 1
    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0
    if result["apply"]:
        print(f"✅ 已纳管 {result['count']} 个技能：{', '.join(result['adopted']) or '-'}")
    elif result["count"]:
        print(f"将纳管 {result['count']} 个技能（dry-run，加 --apply 才写入）：")
        print("  " + ", ".join(result["would_adopt"]))
    else:
        print("没有需要纳管的技能")
    return 0


def _curator_rollback(args: argparse.Namespace) -> int:
    entry = getattr(args, "entry", None)
    if entry:
        try:
            result = SK.rollback_curator_entry(
                config.user_skills_dir(), str(entry), apply=bool(args.apply)
            )
        except (ValueError, OSError) as exc:
            print(f"✗ rollback 失败：{exc}", file=sys.stderr, flush=True)
            return 1
        if args.json:
            print(json.dumps(result, ensure_ascii=False, indent=2))
        elif not result["apply"]:
            names = [a["name"] for a in result["actions"]]
            print(
                f"ledger {result['entry_id']} 可恢复归档 {len(names)} 个：{', '.join(names) or '-'}"
                "（dry-run，加 --apply 执行）"
            )
        else:
            print(
                f"✅ ledger {result['entry_id']} rollback：恢复 "
                f"{', '.join(result['restored']) or '-'}；跳过 {len(result['skipped'])}"
            )
        return 0
    archive = getattr(args, "archive", None)
    if not archive:
        rows = SK.list_library_backups(config.agent3_home() / SK.BACKUP_DIR)
        if not rows:
            print("✗ 没有可用备份，无法 rollback", file=sys.stderr, flush=True)
            return 1
        archive = str(config.agent3_home() / SK.BACKUP_DIR / rows[0]["name"])
    try:
        result = SK.restore_library_backup(
            config.user_skills_dir(),
            archive,
            apply=bool(args.apply),
            metadata=bool(args.metadata),
        )
    except (ValueError, OSError) as exc:
        print(f"✗ rollback 失败：{exc}", file=sys.stderr, flush=True)
        return 1
    if args.json:
        print(json.dumps(result, ensure_ascii=False))
        return 0
    if not result["applied"]:
        print(
            f"备份内容（dry-run，未改动）：{len(result['skills'])} 个技能；加 --apply 执行 rollback"
        )
    else:
        print(f"✅ rollback 完成：恢复 {len(result['restored'])} 个技能 → {archive}")
    return 0


def _curator_prune(args: argparse.Namespace) -> int:
    days = args.days if args.days is not None else config.curator_archive_after_days()
    report = SK.curator_prune(config.user_skills_dir(), days=days, apply=bool(args.apply))
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
        return 0
    if not report["actions"]:
        print(f"没有空闲 >= {report['days']}d 的可归档技能")
        return 0
    for row in report["actions"]:
        print(f"{row['action']:<16} {row['name']}  age={row['age_days']}d")
    if not report["apply"]:
        print("dry-run（未改动；加 --apply 才归档）")
    return 0


def _curator_prune_builtins(args: argparse.Namespace) -> int:
    enabled = config.curator_prune_builtins()
    bundled = SK.bundled_skill_names(config.bundled_skills_dir())
    disabled = config.configured_disabled_skills()
    essential = sorted(name for name in bundled if name in ESSENTIAL_SKILLS)
    already = sorted(name for name in bundled if name in disabled)
    candidates = sorted(
        name for name in bundled if name not in disabled and name not in ESSENTIAL_SKILLS
    )
    result: dict[str, object] = {
        "enabled": enabled,
        "apply": bool(args.apply),
        "candidates": candidates,
        "already_disabled": already,
        "essential_skipped": essential,
        "disabled": [],
    }
    if args.apply:
        if not enabled:
            msg = "curator.prune_builtins is off; set curator.prune_builtins: true or AGENT3_CURATOR_PRUNE_BUILTINS=1"
            if args.json:
                result["error"] = msg
                print(json.dumps(result, ensure_ascii=False, indent=2))
            else:
                print(f"✗ {msg}", file=sys.stderr, flush=True)
            return 1
        if candidates:
            config.update_skills_config({"disabled": sorted(disabled | set(candidates))})
            for name in candidates:
                SK.append_skill_audit(
                    config.agent3_home(),
                    "DISABLE",
                    name,
                    verdict="disabled",
                    detail="prune_builtins",
                )
        result["disabled"] = candidates
    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0
    if not candidates:
        print(
            f"没有可清理的内置技能（已禁用 {len(already)} 个，保留 essential {len(essential)} 个）"
        )
        return 0
    print(f"可清理内置技能 {len(candidates)} 个：{', '.join(candidates)}")
    if essential:
        print(f"保留 essential：{', '.join(essential)}")
    if not args.apply:
        print("dry-run（未改动；加 --apply 才写入 skills.disabled）")
    elif result["disabled"]:
        print(f"✅ 已禁用 {len(candidates)} 个内置技能")
    return 0


def _curator_purge(args: argparse.Namespace) -> int:
    days = args.days if args.days is not None else config.curator_archive_ttl_days()
    try:
        report = SK.curator_purge_archives(
            config.user_skills_dir(), days=days, apply=bool(args.apply)
        )
    except (ValueError, OSError) as exc:
        print(f"✗ {exc}", file=sys.stderr, flush=True)
        return 1
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
        return 0
    if report["apply"]:
        print(f"✅ 已删除 {len(report['purged'])} 个归档目录（> {report['days']}d）")
        for item in report["failed"]:
            print(f"✗ {item['name']}: {item['error']}", file=sys.stderr)
    else:
        items = report["would_purge"]
        if not items:
            print(f"没有超过 {report['days']}d 的归档")
        else:
            for row in items:
                print(f"would_purge  {row['name']}  age={row['age_days']}d")
            print("dry-run（未删除；加 --apply 才删除）")
    return 0


def _curate(args: argparse.Namespace) -> int:
    stale_days = (
        args.stale_days if args.stale_days is not None else config.curator_stale_after_days()
    )
    archive_days = (
        args.archive_days if args.archive_days is not None else config.curator_archive_after_days()
    )
    try:
        report = SK.curate_library(
            config.user_skills_dir(),
            stale_days=stale_days,
            archive_days=archive_days,
            apply=args.apply,
        )
    except (ValueError, OSError) as exc:
        print(f"✗ {exc}", file=sys.stderr, flush=True)
        return 1
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
        return 0
    mode = "apply" if report["applied"] else "dry-run（未改动，加 --apply 才归档）"
    print(
        f"curate: {len(report['actions'])} 个已跟踪技能，"
        f"stale={report['stale_days']}d archive={report['archive_days']}d，{mode}"
    )
    for item in report["actions"]:
        if item["action"] in ("keep",):
            continue
        print(
            f"  {item['action']:<14} {item['name']}  "
            f"state={item['state']} age={item['age_days']}d used={item['used_count']}"
        )
    return 0


def _snapshot_export(args: argparse.Namespace) -> int:
    try:
        snapshot = SK.export_snapshot(config.user_skills_dir())
        out_path = Path(args.file).expanduser()
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(
            json.dumps(snapshot, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
        try:
            out_path.chmod(0o600)
        except OSError:
            pass
    except (ValueError, OSError) as exc:
        print(f"✗ {exc}", file=sys.stderr, flush=True)
        return 1
    if args.json:
        print(json.dumps({"file": str(out_path), "skills": len(snapshot["skills"])}))
    else:
        print(f"✅ 导出 {len(snapshot['skills'])} 个技能配置 → {out_path}")
    return 0


def _snapshot_import(args: argparse.Namespace) -> int:
    try:
        in_path = Path(args.file).expanduser()
        snapshot = json.loads(in_path.read_text(encoding="utf-8"))
        result = SK.import_snapshot(
            config.user_skills_dir(), snapshot, force=bool(getattr(args, "force", False))
        )
    except (ValueError, OSError) as exc:
        print(f"✗ {exc}", file=sys.stderr, flush=True)
        return 1
    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    else:
        print(
            f"导入完成：安装 {len(result['installed'])}，跳过 {len(result['skipped'])}，"
            f"错误 {len(result['errors'])}"
        )
        for err in result["errors"]:
            print(f"✗ {err['name']}: {err['error']}")
    return 0 if result["ok"] else 1


def _skill_audit_log(args: argparse.Namespace) -> int:
    try:
        rows = SK.read_skill_audit(
            config.agent3_home(),
            limit=max(1, int(args.limit)),
            action=getattr(args, "action", None),
            skill_name=getattr(args, "skill", None),
            verdict=getattr(args, "verdict", None),
            since=getattr(args, "since", None),
            until=getattr(args, "until", None),
        )
    except ValueError as exc:
        print(f"✗ {exc}", file=sys.stderr, flush=True)
        return 1
    if args.json:
        print(json.dumps(rows, ensure_ascii=False, indent=2))
        if rows:
            total = SK.skill_audit_stats(
                config.agent3_home(),
                action=getattr(args, "action", None),
                skill_name=getattr(args, "skill", None),
                verdict=getattr(args, "verdict", None),
                since=getattr(args, "since", None),
                until=getattr(args, "until", None),
            )["rows"]
            if total > len(rows):
                print(
                    f"（共 {total} 条匹配，此处仅显示最近 {len(rows)} 条；"
                    f"用 --limit {total} 查看全部）",
                    file=sys.stderr,
                    flush=True,
                )
    else:
        if not rows:
            print("（无技能安全审计记录）")
        for row in rows:
            source = str(row.get("source") or "")
            suffix = f" source={source}" if source else ""
            print(
                f"{row.get('ts', '-')} {row.get('action', '-'):<9} {row.get('skill', '-')} "
                f"[{row.get('trust_level', '-')}/{row.get('verdict', '-')}] "
                f"{row.get('detail', '')}{suffix}"
            )
        if rows:
            total = SK.skill_audit_stats(
                config.agent3_home(),
                action=getattr(args, "action", None),
                skill_name=getattr(args, "skill", None),
                verdict=getattr(args, "verdict", None),
                since=getattr(args, "since", None),
                until=getattr(args, "until", None),
            )["rows"]
            if total > len(rows):
                print(
                    f"（共 {total} 条匹配，此处仅显示最近 {len(rows)} 条；"
                    f"用 --limit {total} 查看全部）"
                )
    return 0


def _revoke(args: argparse.Namespace) -> int:
    try:
        result = SK.revoke_skill(config.user_skills_dir(), args.name, reason=args.reason or "")
    except (ValueError, OSError) as exc:
        print(f"✗ {exc}", file=sys.stderr, flush=True)
        return 1
    if args.json:
        print(json.dumps(result, ensure_ascii=False))
    else:
        print(f"✅ 已撤销 '{result['name']}'（安装会被拒绝；工作区 pristine 副本会被移除）")
    return 0


def _unrevoke(args: argparse.Namespace) -> int:
    try:
        result = SK.unrevoke_skill(config.user_skills_dir(), args.name)
    except (ValueError, OSError) as exc:
        print(f"✗ {exc}", file=sys.stderr, flush=True)
        return 1
    if args.json:
        print(json.dumps(result, ensure_ascii=False))
    else:
        print(
            f"✅ 已解除撤销 '{result['name']}'"
            if result["removed"]
            else f"'{result['name']}' 不在撤销名单"
        )
    return 0


def _revoked(args: argparse.Namespace) -> int:
    rows = SK.list_revoked(config.user_skills_dir())
    if args.json:
        print(json.dumps({"skills": rows}, ensure_ascii=False, indent=2))
        return 0
    if not rows:
        print("撤销名单为空")
        return 0
    for row in rows:
        reason = f" — {row.get('reason')}" if row.get("reason") else ""
        print(f"✗ {row['name']}{reason}")
    return 0


def _uninstall(args: argparse.Namespace) -> int:
    try:
        result = SK.uninstall_skill(config.user_skills_dir(), args.name)
    except (ValueError, OSError) as exc:
        print(f"✗ {exc}", file=sys.stderr, flush=True)
        return 1
    if args.json:
        print(json.dumps(result, ensure_ascii=False))
    else:
        print(f"✅ 已卸载 '{result['name']}'，归档到 {result['archived']}")
    return 0


def _restore(args: argparse.Namespace) -> int:
    try:
        result = SK.restore_skill(config.user_skills_dir(), args.name, archive=args.archive)
    except (ValueError, FileExistsError, OSError) as exc:
        print(f"✗ {exc}", file=sys.stderr, flush=True)
        return 1
    if args.json:
        print(json.dumps(result, ensure_ascii=False))
    else:
        print(f"✅ 已恢复 '{result['name']}' ← {result['archive']}")
    return 0


def _check(args: argparse.Namespace) -> int:
    report = SK.library_check(config.user_skills_dir(), name=args.name)
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        summary = report["summary"]
        print(
            f"检查 {summary['skills']} 个技能：{summary['errors']} error / "
            f"{summary['warnings']} warning "
            f"(modified={summary['modified']} unmanaged={summary['unmanaged']} "
            f"invalid={summary['invalid']} revoked={summary['revoked']} disabled={summary['disabled']})"
        )
        for issue in report["issues"]:
            mark = "✗" if issue["severity"] == "error" else "!"
            print(f"{mark} {issue['name']}: [{issue['code']}] {issue['message']}")
    return 0 if report["ok"] else 1


def _ignore_duplicates(args: argparse.Namespace) -> int:
    try:
        entry = SK.ignore_duplicate_group(
            config.user_skills_dir(), args.names, note=args.note or ""
        )
    except ValueError as exc:
        print(f"✗ {exc}", file=sys.stderr, flush=True)
        return 1
    if args.json:
        print(json.dumps(entry, ensure_ascii=False))
    else:
        print(f"已忽略重复簇：{', '.join(entry['skills'])}")
    return 0


def _unignore_duplicates(args: argparse.Namespace) -> int:
    try:
        removed = SK.unignore_duplicate_group(config.user_skills_dir(), args.names)
    except ValueError as exc:
        print(f"✗ {exc}", file=sys.stderr, flush=True)
        return 1
    if args.json:
        print(json.dumps({"removed": removed}, ensure_ascii=False))
    else:
        print("已恢复显示该重复簇" if removed else "没有找到该重复簇的忽略记录")
    return 1 if not removed else 0


def _duplicates(args: argparse.Namespace) -> int:
    report = SK.find_duplicates(
        config.user_skills_dir(),
        name_threshold=args.name_threshold,
        desc_threshold=args.desc_threshold,
        include_ignored=getattr(args, "include_ignored", False),
    )
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
        return 0
    summary = report["summary"]
    print(
        f"排查 {summary['skills']} 个技能："
        f"{summary['near_duplicate_clusters']} 个近似重复簇，"
        f"{summary['topic_clusters']} 个同主题簇"
        + (
            f"（另有 {summary.get('ignored_clusters', 0)} 个已忽略簇）"
            if summary.get("ignored_clusters")
            else ""
        )
    )
    for cluster in report["near_duplicates"]:
        print("近似重复: " + ", ".join(cluster["skills"]))
        for pair in cluster["pairs"]:
            print(
                f"  - {pair['a']} ~ {pair['b']} "
                f"(name={pair['name_similarity']}, desc={pair['description_similarity']}, "
                f"shared={','.join(pair['shared_tokens'])})"
            )
    for cluster in report["topic_clusters"]:
        print(f"同主题[{cluster['token']}]: " + ", ".join(cluster["skills"]))
    return 0


def _update(args: argparse.Namespace) -> int:
    if args.all:
        report = SK.update_all(config.user_skills_dir())
        if args.json:
            print(json.dumps(report, ensure_ascii=False, indent=2))
        else:
            print(
                f"更新 {len(report['updated'])} 个技能，跳过 {len(report['skipped'])}，"
                f"失败 {len(report['errors'])}"
            )
            for err in report["errors"]:
                print(f"✗ {err['name']}: {err['error']}")
        return 0 if report["ok"] else 1
    if not args.name:
        print("✗ update 需要技能名，或使用 --all", file=sys.stderr, flush=True)
        return 1
    try:
        result = SK.update_skill(config.user_skills_dir(), args.name)
    except (ValueError, OSError) as exc:
        print(f"✗ {exc}", file=sys.stderr, flush=True)
        return 1
    if args.json:
        print(
            json.dumps(
                {
                    "name": result.name,
                    "source": result.source_ref or str(result.source),
                    "destination": str(result.destination),
                    "files": result.files,
                    "bytes": result.bytes,
                },
                ensure_ascii=False,
            )
        )
    else:
        print(f"✅ 已更新 '{result.name}' ← {result.source_ref or result.source}")
    return 0


def _tap_add(args: argparse.Namespace) -> int:
    try:
        entry = SKH.add_tap(config.agent3_home(), args.source, name=args.name)
    except (ValueError, OSError) as exc:
        print(f"✗ {exc}", file=sys.stderr, flush=True)
        return 1
    if args.json:
        print(json.dumps(entry, ensure_ascii=False))
    else:
        source = entry.get("path") or entry.get("url")
        print(f"✅ tap '{entry['name']}' → {source}")
    return 0


def _tap_remove(args: argparse.Namespace) -> int:
    if not SKH.remove_tap(config.agent3_home(), args.name):
        print(f"✗ tap not found: {args.name}", file=sys.stderr, flush=True)
        return 1
    if args.json:
        print(json.dumps({"name": args.name, "removed": True}))
    else:
        print(f"✅ 已移除 tap '{args.name}'")
    return 0


def _tap_list(args: argparse.Namespace) -> int:
    rows = SKH.list_taps(config.agent3_home())
    if args.json:
        print(json.dumps({"taps": rows}, ensure_ascii=False, indent=2))
        return 0
    if not rows:
        print("未配置 tap（使用 local 目录 / owner/repo / git URL 添加）")
        return 0
    for row in rows:
        source = row.get("path") or row.get("url")
        print(f"{row['name']}  [{row.get('type')}]  {source}")
    return 0


def _hub_search(args: argparse.Namespace) -> int:
    try:
        report = SKH.search_hub(
            config.agent3_home(),
            args.query or "",
            tap=args.tap,
            limit=args.limit,
            refresh=args.refresh,
        )
    except (ValueError, OSError) as exc:
        print(f"✗ {exc}", file=sys.stderr, flush=True)
        return 1
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
        return 0
    for err in report["errors"]:
        print(f"! tap {err['tap']}: {err['error']}", file=sys.stderr)
    for row in report["results"]:
        print(f"{row['tap']}/{row['name']}  {row['description']}")
    if not report["results"]:
        print("没有匹配的技能")
    return 0 if report["results"] or not report["errors"] else 1


def _hub_install(args: argparse.Namespace) -> int:
    try:
        res = SKH.install_from_hub(
            config.agent3_home(),
            args.identifier,
            config.user_skills_dir(),
            force=args.force,
            tap=args.tap,
            refresh=args.refresh,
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
                    "source": res.source_ref or str(res.source),
                    "destination": str(res.destination),
                    "files": res.files,
                    "bytes": res.bytes,
                },
                ensure_ascii=False,
            )
        )
    else:
        print(f"✅ 已从 hub 安装 '{res.name}'：{res.source_ref or res.source} → {res.destination}")
    return 0


def _publish(args: argparse.Namespace) -> int:
    try:
        result = SKH.publish_skill(
            config.agent3_home(),
            args.tap,
            args.skill_dir,
            force=args.force,
            push=args.push,
        )
    except (ValueError, FileExistsError, OSError) as exc:
        print(f"✗ {exc}", file=sys.stderr, flush=True)
        return 1
    if args.json:
        print(json.dumps(result, ensure_ascii=False))
    else:
        pushed = "（pushed）" if result.get("pushed") else ""
        changed = "" if result.get("changed", True) else "，无变更"
        print(
            f"✅ 已发布 '{result['name']}' → tap '{result['tap']}' "
            f"({result['path']}){pushed}{changed}"
        )
    return 0


def _consolidate(args: argparse.Namespace) -> int:
    if getattr(args, "llm", False):
        from ..core import llm as LLM

        try:
            model = LLM.make_chat_model()
        except Exception as exc:
            print(f"✗ 无法创建模型：{exc}", file=sys.stderr, flush=True)
            return 2
        report = SK.apply_llm_consolidation(
            model,
            config.user_skills_dir(),
            include_ignored=getattr(args, "include_ignored", False),
            model_name=LLM.default_model(),
        )
        if args.json:
            print(json.dumps(report, ensure_ascii=False, indent=2))
            return 1 if report.get("error") else 0
        if report.get("error"):
            print(f"⚠ {report['error']}")
        usage = report["usage"]
        print(
            f"LLM 合并建议（只读）：tokens {usage['prompt_tokens']}+"
            f"{usage['completion_tokens']}，费用 ¥{report['cost_cny']}"
        )
        for cluster in report.get("clusters", []):
            print(
                f"- {', '.join(cluster['skills'])} → "
                f"{cluster.get('llm_recommendation', '?')} "
                f"(keep={cluster.get('llm_keep') or '-'}) "
                f"{cluster.get('llm_reason', '')}"
            )
        return 1 if report.get("error") else 0
    report = SK.consolidate_suggestions(
        config.user_skills_dir(), include_ignored=getattr(args, "include_ignored", False)
    )
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
        return 0
    summary = report["summary"]
    if not report["clusters"]:
        print("没有可建议合并的近似重复簇")
        return 0
    print(
        f"合并建议：{summary['clusters']} 簇 / 候选归档 {summary['archive_candidates']} "
        f"/ 需人工确认 {summary['ambiguous']}（只读建议，不执行任何变更）"
    )
    for cluster in report["clusters"]:
        rec = cluster.get("recommendation", "review_merge")
        if rec == "keep_both":
            hint = "建议保留两者（描述/正文相似度低，疑似误判为重复）"
        else:
            hint = "建议人工核对是否合并"
        sim = cluster.get("similarity") or {}
        flags = "（需人工确认）" if cluster["ambiguous"] else ""
        print(f"- {hint}；保留建议 `{cluster['keep']}` {flags}")
        print(f"    相似度：描述 {sim.get('description', 0)} / 正文 {sim.get('body', 0)}")
        for detail in cluster.get("details", []):
            print(
                f"    · `{detail['name']}` {detail['bytes']}B / {detail['files']} 文件 / "
                f"{detail['state']} / used {detail['used_count']} — {detail['description'][:100]}"
            )
        for item in cluster["archive"]:
            reasons = f"（{', '.join(item['reasons'])}）" if item["reasons"] else ""
            print(f"  - 归档候选 `{item['name']}`{reasons}")
        if cluster["commands"]:
            print("    命令：" + "；".join(f"`{c}`" for c in cluster["commands"]))
    return 0


def _outdated(args: argparse.Namespace) -> int:
    try:
        report = SK.check_upstreams(config.user_skills_dir(), args.name)
    except ValueError as exc:
        print(f"✗ {exc}", file=sys.stderr, flush=True)
        return 1
    if args.json:
        print(json.dumps(report, ensure_ascii=False))
    else:
        summary = report["summary"]
        print(
            f"上游检查：{summary['checked']} 个（outdated {summary['outdated']} / "
            f"current {summary['current']} / local_modified {summary['local_modified']} / "
            f"errors {summary['errors']}）"
        )
        for row in report["skills"]:
            flags = []
            if row.get("local_modified"):
                flags.append("local-mod")
            if row.get("error"):
                flags.append(row["error"])
            suffix = f" ({'; '.join(flags)})" if flags else ""
            print(f"- {row['status']} {row['name']}{suffix}")
    return 1 if report["summary"]["errors"] else 0


def _backup_dir(args: argparse.Namespace, attr: str = "output") -> Path:
    value = getattr(args, attr, None)
    if value:
        return Path(value).expanduser()
    return config.agent3_home() / SK.BACKUP_DIR


def _verify_backup(args: argparse.Namespace) -> int:
    try:
        result = SK.verify_library_backup(args.archive)
    except (ValueError, OSError) as exc:
        print(f"✗ 备份校验失败：{exc}", file=sys.stderr, flush=True)
        return 1
    if args.json:
        print(json.dumps(result, ensure_ascii=False))
    else:
        print(
            f"✅ 备份有效：{result['archive']} — {len(result['skills'])} skills / "
            f"{result['files']} files / {result['bytes']} bytes / "
            f"metadata {', '.join(result['metadata']) or '无'}"
        )
    return 0


def _restore_backup(args: argparse.Namespace) -> int:
    try:
        result = SK.restore_library_backup(
            config.user_skills_dir(),
            args.archive,
            apply=args.apply,
            metadata=args.metadata,
        )
    except (ValueError, OSError) as exc:
        print(f"✗ 恢复失败：{exc}", file=sys.stderr, flush=True)
        return 1
    if args.json:
        print(json.dumps(result, ensure_ascii=False))
    elif not result["applied"]:
        print(
            f"备份内容（dry-run，未改动）：{len(result['skills'])} 个技能 "
            f"{', '.join(result['skills'])}；加 --apply 执行恢复"
        )
    else:
        print(
            f"✅ 已恢复 {len(result['restored'])} 个技能：{', '.join(result['restored'])}；"
            f"原目录归档 {len(result['archived_existing'])} 个；"
            f"恢复前备份 {result['pre_backup']}"
        )
    return 0


def _backup(args: argparse.Namespace) -> int:
    try:
        result = SK.create_library_backup(config.user_skills_dir(), _backup_dir(args))
    except (ValueError, OSError) as exc:
        print(f"✗ 备份失败：{exc}", file=sys.stderr, flush=True)
        return 1
    if args.json:
        print(json.dumps(result, ensure_ascii=False))
    else:
        print(
            f"✅ 技能库备份完成：{result['path']} "
            f"（{result['skills']} skills / {result['files']} files / {result['bytes']} bytes）"
        )
    return 0


def _backups(args: argparse.Namespace) -> int:
    rows = SK.list_library_backups(_backup_dir(args, "dir"))
    if args.json:
        print(json.dumps({"backups": rows}, ensure_ascii=False))
        return 0
    if not rows:
        print("没有技能库备份")
        return 0
    print(f"技能库备份（{len(rows)}）：")
    for row in rows:
        stamp = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(row["mtime"]))
        print(f"- {row['name']}  {row['bytes']} bytes  {stamp}")
    return 0


def _report(args: argparse.Namespace) -> int:
    report = SK.library_report(config.user_skills_dir(), _backup_dir(args, "dir"))
    report["pending"] = len(SR.list_pending(config.user_skills_dir()))
    if args.json:
        text = json.dumps(report, ensure_ascii=False, indent=2)
        print(text)
    else:
        check = report["check"]
        dups = report["duplicates"]
        states = report["states"]
        lines = [
            "# 技能库报告",
            "",
            f"- 生成时间：{report['generated_at']}",
            f"- 技能总数：{report['skills']}",
            "- 信任层级："
            + (
                " / ".join(f"{k} {v}" for k, v in sorted((report.get("trust") or {}).items()))
                or "无"
            ),
            f"- 生命周期：active {states.get('active', 0)} / stale {states.get('stale', 0)} / "
            f"archived {states.get('archived', 0)} / untracked {report['untracked']}",
            f"- 标记：pinned {report['pinned']} / locked {report.get('locked', 0)} / "
            f"disabled {report['disabled']} / revoked {report['revoked']} / "
            f"待审批 {report.get('pending', 0)}",
            f"- 检查：{check.get('errors', 0)} error / {check.get('warnings', 0)} warning",
            f"- 重复：{dups.get('near_duplicate_clusters', 0)} 近似簇 / "
            f"{dups.get('topic_clusters', 0)} 同主题簇",
            f"- 自动策展：last_run_at={report['curator']['last_run_at']} "
            f"paused={report['curator']['paused']}",
            f"- 备份：{report['backups']} 个；最新 {report['latest_backup'] or '无'}",
            f"- 安全审计：{report.get('audit', {}).get('rows', 0)} 条（拦截 "
            f"{report.get('audit', {}).get('blocked', 0)}；损坏 "
            f"{report.get('audit', {}).get('invalid', 0)}）",
        ]
        audit_actions = report.get("audit", {}).get("actions") or {}
        if audit_actions:
            lines.append(
                "- 审计动作："
                + " / ".join(f"{key} {value}" for key, value in sorted(audit_actions.items()))
            )
        audit_verdicts = report.get("audit", {}).get("verdicts") or {}
        if audit_verdicts:
            lines.append(
                "- 审计结论："
                + " / ".join(f"{key} {value}" for key, value in sorted(audit_verdicts.items()))
            )
        if report["issues"]:
            lines.append("")
            lines.append("## Issues")
            lines.extend(
                f"- {issue['severity']} `{issue['name']}` [{issue['code']}]"
                for issue in report["issues"][:50]
            )
        if report["duplicate_clusters"]:
            lines.append("")
            lines.append("## 近似重复簇")
            lines.extend(
                "- " + ", ".join(f"`{n}`" for n in cluster["skills"])
                for cluster in report["duplicate_clusters"]
            )
        text = "\n".join(lines)
        if not args.output:
            print(text)
    if args.output:
        out = Path(args.output).expanduser()
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(text + "\n", encoding="utf-8")
        try:
            out.chmod(0o600)
        except OSError:
            pass
        print(f"✅ 报告已写入 {out}")
    return 0


def cmd_skills(argv: list[str] | None = None) -> int:  # noqa: PLR0915
    parser = argparse.ArgumentParser(
        prog=f"{SLUG} skills",
        description="search and install Hermes-compatible skills (SKILL.md directories)",
    )
    sub = parser.add_subparsers(dest="action", required=True)

    p_browse = sub.add_parser(
        "browse", help="browse all available skills from configured taps (paginated)"
    )
    p_browse.add_argument("query", nargs="?", default="")
    p_browse.add_argument("--tap", default=None)
    p_browse.add_argument("--page", type=int, default=1)
    p_browse.add_argument("--limit", type=int, default=20)
    p_browse.add_argument("--refresh", action="store_true")
    p_browse.add_argument("--json", action="store_true")
    p_browse.set_defaults(func=_browse)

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

    p_install = sub.add_parser(
        "install", help="install a local dir, SKILL.md URL, or git URL into the library"
    )
    p_install.add_argument(
        "source", help="local skill dir/SKILL.md, SKILL.md URL, git URL (#subdir=path)"
    )
    p_install.add_argument(
        "--force",
        action="store_true",
        help="replace an existing skill, or install despite a caution scan verdict "
        "(a dangerous verdict is never overridable)",
    )
    p_install.add_argument(
        "--target",
        choices=("home", "self", "create"),
        default="home",
        help="home = user library (default); self = default bundled skills (skills/); create = skills.create_dir",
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
    p_mod.add_argument(
        "--bundled", action="store_true", help="list modified workspace copies of bundled skills"
    )
    p_mod.add_argument("--json", action="store_true")
    p_mod.set_defaults(func=_list_modified)

    p_reset = sub.add_parser(
        "reset", help="clear one skill's manifest baseline (or reset a built-in seed)"
    )
    p_reset.add_argument("name")
    p_reset.add_argument(
        "--restore",
        action="store_true",
        help="built-in: archive workspace copy and re-copy bundled source",
    )
    p_reset.add_argument("--yes", action="store_true", help="confirm built-in --restore")
    p_reset.add_argument("--json", action="store_true")
    p_reset.set_defaults(func=_reset)

    p_trust = sub.add_parser(
        "trust", help="trust a project so its .agent3/skills and .agents/skills load"
    )
    p_trust.add_argument("path", nargs="?", default=None)
    p_trust.add_argument("--json", action="store_true")
    p_trust.set_defaults(func=_trust, trust=True)

    p_untrust = sub.add_parser("untrust", help="revoke project-skill trust for a repo")
    p_untrust.add_argument("path", nargs="?", default=None)
    p_untrust.add_argument("--json", action="store_true")
    p_untrust.set_defaults(func=_trust, trust=False)

    p_opt_out = sub.add_parser(
        "opt-out", help="stop bundled skills from being seeded into new/known workspaces"
    )
    p_opt_out.add_argument(
        "--remove", action="store_true", help="also remove pristine bundled workspace copies"
    )
    p_opt_out.add_argument("--yes", action="store_true", help="confirm --remove deletion")
    p_opt_out.add_argument("--json", action="store_true")
    p_opt_out.set_defaults(func=_opt_out)

    p_opt_in = sub.add_parser("opt-in", help="re-enable bundled-skill seeding")
    p_opt_in.add_argument(
        "--sync", action="store_true", help="seed missing built-ins into known workspaces now"
    )
    p_opt_in.add_argument("--json", action="store_true")
    p_opt_in.set_defaults(func=_opt_in)

    p_repair = sub.add_parser(
        "repair-official",
        help="backfill/restore bundled official skills in workspaces from repo skills/",
    )
    p_repair.add_argument("name")
    p_repair.add_argument(
        "--restore", action="store_true", help="restore modified copies (archives first)"
    )
    p_repair.add_argument("--yes", action="store_true", help="confirm --restore")
    p_repair.add_argument(
        "--workspace", default=None, help="only this workspace (default: all known)"
    )
    p_repair.add_argument("--json", action="store_true")
    p_repair.set_defaults(func=_repair_official)

    p_config = sub.add_parser(
        "config", help="non-interactive skill config: list all tiers or set <name> on/off"
    )
    p_config.add_argument("name", nargs="?", default=None)
    p_config.add_argument("state", nargs="?", default=None)
    p_config.add_argument("--json", action="store_true")
    p_config.set_defaults(func=_config)

    p_list = sub.add_parser("list", help="list skills across tiers (Hermes-style --source filter)")
    p_list.add_argument(
        "--source",
        default="all",
        choices=("all", "local", "user", "builtin", "create", "external", "project"),
        help="tier filter (local = user library; default all)",
    )
    p_list.add_argument("--enabled-only", action="store_true", help="hide disabled skills")
    p_list.add_argument("--json", action="store_true")
    p_list.set_defaults(func=_list)

    p_inspect = sub.add_parser(
        "inspect", help="show metadata for an installed skill or preview a tap skill"
    )
    p_inspect.add_argument("name")
    p_inspect.add_argument("--json", action="store_true")
    p_inspect.set_defaults(func=_inspect)

    p_audit = sub.add_parser(
        "audit", help="static audit: validation, credentials, symlinks, duplicates"
    )
    p_audit.add_argument("name", nargs="?", default=None)
    p_audit.add_argument("--deep", action="store_true", help="AST scan Python files")
    p_audit.add_argument("--json", action="store_true")
    p_audit.set_defaults(func=_audit)

    p_audit_log = sub.add_parser(
        "audit-log", help="show recent skill install/publish security audit rows"
    )
    p_audit_log.add_argument("--limit", type=int, default=20)
    p_audit_log.add_argument(
        "--action", default=None, help="filter by action (BLOCKED/INSTALL/...)"
    )
    p_audit_log.add_argument("--skill", default=None, help="filter by skill name")
    p_audit_log.add_argument("--verdict", default=None, help="filter by verdict")
    p_audit_log.add_argument("--since", default=None, help="only rows at/after ISO date/time")
    p_audit_log.add_argument("--until", default=None, help="only rows at/before ISO date/time")
    p_audit_log.add_argument("--json", action="store_true")
    p_audit_log.set_defaults(func=_skill_audit_log)

    p_disable = sub.add_parser("disable", help="disable a skill (skipped by workspace overlay)")
    p_disable.add_argument("name")
    p_disable.add_argument("--json", action="store_true")
    p_disable.set_defaults(func=_disable)

    p_enable = sub.add_parser("enable", help="re-enable a disabled skill")
    p_enable.add_argument("name")
    p_enable.add_argument("--json", action="store_true")
    p_enable.set_defaults(func=_enable)

    p_diff = sub.add_parser(
        "diff",
        help="diff installed skill vs recorded local source (or bundled skill vs workspace copy)",
    )
    p_diff.add_argument("name")
    p_diff.add_argument("--workspace", default=None)
    p_diff.add_argument("--json", action="store_true")
    p_diff.set_defaults(func=_diff)

    p_pin = sub.add_parser("pin", help="pin a skill (curator never marks/archives it)")
    p_pin.add_argument("name")
    p_pin.add_argument("--json", action="store_true")
    p_pin.set_defaults(func=_pin)

    p_unpin = sub.add_parser("unpin", help="unpin a skill")
    p_unpin.add_argument("name")
    p_unpin.add_argument("--json", action="store_true")
    p_unpin.set_defaults(func=_unpin)

    p_curate = sub.add_parser(
        "curate", help="usage-driven lifecycle: active -> stale -> archive (dry-run by default)"
    )
    p_curate.add_argument("--apply", action="store_true")
    p_curate.add_argument("--stale-days", type=float, default=None)
    p_curate.add_argument("--archive-days", type=float, default=None)
    p_curate.add_argument("--json", action="store_true")
    p_curate.set_defaults(func=_curate)

    p_pending = sub.add_parser(
        "pending", help="pending self-review/learn skill changes (approve/reject)"
    )
    pend_sub = p_pending.add_subparsers(dest="pending_action", required=True)
    p_list_pending = pend_sub.add_parser("list", help="list pending skill changes")
    p_list_pending.add_argument("--json", action="store_true")
    p_list_pending.set_defaults(func=_pending_list)
    p_show_pending = pend_sub.add_parser("show", help="show one pending change (raw JSON)")
    p_show_pending.add_argument("pending_id")
    p_show_pending.set_defaults(func=_pending_show)
    p_approve_pending = pend_sub.add_parser("approve", help="apply one pending change")
    p_approve_pending.add_argument("pending_id")
    p_approve_pending.add_argument("--json", action="store_true")
    p_approve_pending.set_defaults(func=_pending_approve)
    p_reject_pending = pend_sub.add_parser("reject", help="discard one pending change")
    p_reject_pending.add_argument("pending_id")
    p_reject_pending.add_argument("--json", action="store_true")
    p_reject_pending.set_defaults(func=_pending_reject)

    p_curator = sub.add_parser(
        "curator",
        help="curator operations: status/pause/resume/run/usage/ledger/archive/list-archived",
    )
    cur_sub = p_curator.add_subparsers(dest="curator_action", required=True)
    c_status = cur_sub.add_parser("status", help="show curator status and lifecycle counts")
    c_status.add_argument("--json", action="store_true")
    c_status.set_defaults(func=_curator_status)
    c_pause = cur_sub.add_parser("pause", help="pause automatic curation")
    c_pause.add_argument("--json", action="store_true")
    c_pause.set_defaults(func=_curator_pause, paused=True)
    c_resume = cur_sub.add_parser("resume", help="resume automatic curation")
    c_resume.add_argument("--json", action="store_true")
    c_resume.set_defaults(func=_curator_pause, paused=False)
    c_lock = cur_sub.add_parser("lock", help="lock a skill against agent edits/archive/reinstall")
    c_lock.add_argument("name")
    c_lock.add_argument("--json", action="store_true")
    c_lock.set_defaults(func=_curator_lock, locked=True)
    c_unlock = cur_sub.add_parser("unlock", help="unlock a skill")
    c_unlock.add_argument("name")
    c_unlock.add_argument("--json", action="store_true")
    c_unlock.set_defaults(func=_curator_lock, locked=False)
    c_run = cur_sub.add_parser("run", help="run curator lifecycle pass (dry-run unless --apply)")
    c_run.add_argument("--apply", action="store_true")
    c_run.add_argument("--stale-days", type=float, default=None)
    c_run.add_argument("--archive-days", type=float, default=None)
    c_run.add_argument("--json", action="store_true")
    c_run.set_defaults(func=_curate)
    c_usage = cur_sub.add_parser("usage", help="show usage telemetry for tracked skills")
    c_usage.add_argument("--json", action="store_true")
    c_usage.set_defaults(func=_curator_usage)
    c_ledger = cur_sub.add_parser("ledger", help="show curator ledger entries")
    c_ledger.add_argument("--limit", type=int, default=20)
    c_ledger.add_argument("--json", action="store_true")
    c_ledger.set_defaults(func=_curator_ledger)
    c_unmanaged = cur_sub.add_parser(
        "list-unmanaged", help="list skills with no usage/provenance entry"
    )
    c_unmanaged.add_argument("--json", action="store_true")
    c_unmanaged.set_defaults(func=_curator_unmanaged)
    c_adopt = cur_sub.add_parser("adopt", help="adopt unmanaged skills into curator management")
    c_adopt.add_argument("names", nargs="*", default=[])
    c_adopt.add_argument("--all-unmanaged", action="store_true")
    c_adopt.add_argument("--apply", action="store_true")
    c_adopt.add_argument("--json", action="store_true")
    c_adopt.set_defaults(func=_curator_adopt)
    c_prune = cur_sub.add_parser("prune", help="bulk-archive tracked skills idle for >= N days")
    c_prune.add_argument("--days", type=float, default=None)
    c_prune.add_argument("--apply", action="store_true")
    c_prune.add_argument("--json", action="store_true")
    c_prune.set_defaults(func=_curator_prune)
    c_prune_builtins = cur_sub.add_parser(
        "prune-builtins", help="disable bundled built-in skills (gated by curator.prune_builtins)"
    )
    c_prune_builtins.add_argument("--apply", action="store_true")
    c_prune_builtins.add_argument("--json", action="store_true")
    c_prune_builtins.set_defaults(func=_curator_prune_builtins)
    c_purge = cur_sub.add_parser("purge", help="delete archived skill dirs older than N days")
    c_purge.add_argument("--days", type=float, default=None)
    c_purge.add_argument("--apply", action="store_true")
    c_purge.add_argument("--json", action="store_true")
    c_purge.set_defaults(func=_curator_purge)
    c_archive = cur_sub.add_parser("archive", help="manually archive one skill into .archive/")
    c_archive.add_argument("name")
    c_archive.add_argument("--json", action="store_true")
    c_archive.set_defaults(func=_curator_archive)
    c_arch_list = cur_sub.add_parser("list-archived", help="list archived skills")
    c_arch_list.add_argument("--json", action="store_true")
    c_arch_list.set_defaults(func=_curator_list_archived)
    c_restore = cur_sub.add_parser("restore", help="restore an archived skill")
    c_restore.add_argument("name")
    c_restore.add_argument("--archive", default=None)
    c_restore.add_argument("--json", action="store_true")
    c_restore.set_defaults(func=_restore)
    c_cpin = cur_sub.add_parser("pin", help="pin a skill (curator never archives it)")
    c_cpin.add_argument("name")
    c_cpin.add_argument("--json", action="store_true")
    c_cpin.set_defaults(func=_pin)
    c_cunpin = cur_sub.add_parser("unpin", help="unpin a skill")
    c_cunpin.add_argument("name")
    c_cunpin.add_argument("--json", action="store_true")
    c_cunpin.set_defaults(func=_unpin)
    c_cbackup = cur_sub.add_parser("backup", help="archive skills library into a 0600 tar.gz")
    c_cbackup.add_argument("--output", default=None)
    c_cbackup.add_argument("--json", action="store_true")
    c_cbackup.set_defaults(func=_backup)
    c_crollback = cur_sub.add_parser(
        "rollback", help="restore the latest (or given) library snapshot"
    )
    c_crollback.add_argument("--archive", default=None)
    c_crollback.add_argument(
        "--entry", default=None, help="rollback archive actions from a ledger entry id"
    )
    c_crollback.add_argument("--apply", action="store_true")
    c_crollback.add_argument("--metadata", action="store_true")
    c_crollback.add_argument("--json", action="store_true")
    c_crollback.set_defaults(func=_curator_rollback)

    p_revoke = sub.add_parser(
        "revoke", help="revoke a skill (blocks install/update, overlay skips it, audit warns)"
    )
    p_revoke.add_argument("name")
    p_revoke.add_argument("--reason", default="")
    p_revoke.add_argument("--json", action="store_true")
    p_revoke.set_defaults(func=_revoke)

    p_unrevoke = sub.add_parser("unrevoke", help="remove a skill from the revocation list")
    p_unrevoke.add_argument("name")
    p_unrevoke.add_argument("--json", action="store_true")
    p_unrevoke.set_defaults(func=_unrevoke)

    p_revoked = sub.add_parser("revoked", help="list revoked skills")
    p_revoked.add_argument("--json", action="store_true")
    p_revoked.set_defaults(func=_revoked)

    p_snap = sub.add_parser("snapshot", help="export/import skill configurations")
    snap_sub = p_snap.add_subparsers(dest="snapshot_action", required=True)
    s_exp = snap_sub.add_parser("export", help="export installed skill configs to a JSON file")
    s_exp.add_argument("file")
    s_exp.add_argument("--json", action="store_true")
    s_exp.set_defaults(func=_snapshot_export)
    s_imp = snap_sub.add_parser("import", help="reinstall skills from a snapshot JSON file")
    s_imp.add_argument(
        "--force",
        action="store_true",
        help="install despite a caution scan verdict (dangerous never overridable)",
    )
    s_imp.add_argument("file")
    s_imp.add_argument("--json", action="store_true")
    s_imp.set_defaults(func=_snapshot_import)

    p_tap = sub.add_parser("tap", help="manage skill sources (taps)")
    tap_sub = p_tap.add_subparsers(dest="tap_action", required=True)
    t_add = tap_sub.add_parser("add", help="add a local dir / owner/repo / git URL tap")
    t_add.add_argument("source")
    t_add.add_argument("--name", default=None)
    t_add.add_argument("--json", action="store_true")
    t_add.set_defaults(func=_tap_add)
    t_rm = tap_sub.add_parser("remove", help="remove a tap")
    t_rm.add_argument("name")
    t_rm.add_argument("--json", action="store_true")
    t_rm.set_defaults(func=_tap_remove)
    t_list = tap_sub.add_parser("list", help="list configured taps")
    t_list.add_argument("--json", action="store_true")
    t_list.set_defaults(func=_tap_list)

    p_hub = sub.add_parser("hub", help="search/install skills from configured taps")
    hub_sub = p_hub.add_subparsers(dest="hub_action", required=True)
    h_search = hub_sub.add_parser("search", help="search taps")
    h_search.add_argument("query", nargs="?", default="")
    h_search.add_argument("--tap", default=None)
    h_search.add_argument("--limit", type=int, default=50)
    h_search.add_argument("--refresh", action="store_true")
    h_search.add_argument("--json", action="store_true")
    h_search.set_defaults(func=_hub_search)
    h_install = hub_sub.add_parser("install", help="install a skill from a tap (<tap>/<skill>)")
    h_install.add_argument("identifier")
    h_install.add_argument("--tap", default=None)
    h_install.add_argument(
        "--force",
        action="store_true",
        help="replace an existing skill, or install despite a caution scan verdict "
        "(a dangerous verdict is never overridable)",
    )
    h_install.add_argument("--refresh", action="store_true")
    h_install.add_argument("--json", action="store_true")
    h_install.set_defaults(func=_hub_install)

    p_consolidate = sub.add_parser(
        "consolidate", help="read-only keeper suggestions for near-duplicate skills"
    )
    p_consolidate.add_argument("--json", action="store_true")
    p_consolidate.add_argument("--include-ignored", action="store_true")
    p_consolidate.add_argument(
        "--llm", action="store_true", help="one paid model call for semantic review (read-only)"
    )
    p_consolidate.set_defaults(func=_consolidate)

    p_ignore_dups = sub.add_parser(
        "ignore-duplicates", help="record a reviewed duplicate cluster as intentionally kept"
    )
    p_ignore_dups.add_argument("names", nargs="+")
    p_ignore_dups.add_argument("--note", default="")
    p_ignore_dups.add_argument("--json", action="store_true")
    p_ignore_dups.set_defaults(func=_ignore_duplicates)

    p_unignore_dups = sub.add_parser(
        "unignore-duplicates", help="remove a duplicate-cluster ignore record"
    )
    p_unignore_dups.add_argument("names", nargs="+")
    p_unignore_dups.add_argument("--json", action="store_true")
    p_unignore_dups.set_defaults(func=_unignore_duplicates)

    p_outdated = sub.add_parser(
        "outdated", help="check remote/git skills for upstream changes (use update to repair)"
    )
    p_outdated.add_argument("name", nargs="?", default=None)
    p_outdated.add_argument("--json", action="store_true")
    p_outdated.set_defaults(func=_outdated)

    p_verify_backup = sub.add_parser(
        "verify-backup", help="validate a skills backup archive (read-only)"
    )
    p_verify_backup.add_argument("archive")
    p_verify_backup.add_argument("--json", action="store_true")
    p_verify_backup.set_defaults(func=_verify_backup)

    p_restore_backup = sub.add_parser(
        "restore-backup", help="restore skills from a backup (dry-run unless --apply)"
    )
    p_restore_backup.add_argument("archive")
    p_restore_backup.add_argument("--apply", action="store_true")
    p_restore_backup.add_argument("--metadata", action="store_true")
    p_restore_backup.add_argument("--json", action="store_true")
    p_restore_backup.set_defaults(func=_restore_backup)

    p_backup = sub.add_parser("backup", help="archive skills library + metadata into a 0600 tar.gz")
    p_backup.add_argument("--output", help="backup directory (default: <home>/skill_backups)")
    p_backup.add_argument("--json", action="store_true")
    p_backup.set_defaults(func=_backup)

    p_backups = sub.add_parser("backups", help="list skills-library backup archives")
    p_backups.add_argument("--dir", help="backup directory (default: <home>/skill_backups)")
    p_backups.add_argument("--json", action="store_true")
    p_backups.set_defaults(func=_backups)

    p_report = sub.add_parser("report", help="read-only skills library report (markdown/json)")
    p_report.add_argument("--dir", help="backup directory (default: <home>/skill_backups)")
    p_report.add_argument("--output", help="write markdown report to FILE (0600)")
    p_report.add_argument("--json", action="store_true")
    p_report.set_defaults(func=_report)

    p_publish = sub.add_parser("publish", help="publish a skill into a local dir or git tap")
    p_publish.add_argument("skill_dir")
    p_publish.add_argument("--tap", required=True)
    p_publish.add_argument("--force", action="store_true")
    p_publish.add_argument(
        "--push", action="store_true", help="git tap only: commit and push with ambient credentials"
    )
    p_publish.add_argument("--json", action="store_true")
    p_publish.set_defaults(func=_publish)

    p_uninstall = sub.add_parser(
        "uninstall", help="archive an installed skill under .archive/ (recoverable)"
    )
    p_uninstall.add_argument("name")
    p_uninstall.add_argument("--json", action="store_true")
    p_uninstall.set_defaults(func=_uninstall)

    p_restore = sub.add_parser("restore", help="restore an archived skill")
    p_restore.add_argument("name")
    p_restore.add_argument("--archive", default=None, help="specific archive directory name")
    p_restore.add_argument("--json", action="store_true")
    p_restore.set_defaults(func=_restore)

    p_update = sub.add_parser(
        "update", help="reinstall an installed skill from its manifest-recorded source"
    )
    p_update.add_argument("name", nargs="?")
    p_update.add_argument("--all", action="store_true")
    p_update.add_argument("--json", action="store_true")
    p_update.set_defaults(func=_update)

    p_check = sub.add_parser(
        "check", help="library health report (modified/unmanaged/invalid/missing source/revoked)"
    )
    p_check.add_argument("name", nargs="?", default=None)
    p_check.add_argument("--json", action="store_true")
    p_check.set_defaults(func=_check)

    p_duplicates = sub.add_parser(
        "duplicates", help="report near-duplicate clusters and same-topic clusters (read-only)"
    )
    p_duplicates.add_argument("--name-threshold", type=float, default=0.72)
    p_duplicates.add_argument("--desc-threshold", type=float, default=0.55)
    p_duplicates.add_argument("--include-ignored", action="store_true")
    p_duplicates.add_argument("--json", action="store_true")
    p_duplicates.set_defaults(func=_duplicates)

    args = parser.parse_args(argv)
    return int(args.func(args))
