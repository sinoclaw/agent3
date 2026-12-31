"""``agent3 profile`` — isolated agent³ homes (skills / cron / tokens / sessions)."""

from __future__ import annotations

import argparse
import os
import re
from pathlib import Path

from ..infra import config

_NAME_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,31}$")


def _validate(name: str) -> str:
    name = str(name or "").strip()
    if not _NAME_RE.match(name):
        raise ValueError("profile name must match [a-z0-9][a-z0-9_-]{0,31}")
    return name


def create_profile(name: str) -> int:
    name = _validate(name)
    home = config.profiles_root() / name
    if home.exists():
        print(f"profile '{name}' already exists: {home}")
        return 1
    home.mkdir(parents=True, mode=0o700)
    try:
        os.chmod(home, 0o700)
    except OSError:
        pass
    (home / "profile.yaml").write_text(f"name: {name}\n", encoding="utf-8")
    try:
        os.chmod(home / "profile.yaml", 0o600)
    except OSError:
        pass
    print(f"created profile '{name}': {home}")
    print("use it: agent3 profile use " + name + "  (or set AGENT3_PROFILE=" + name + ")")
    return 0


def use_profile(name: str) -> int:
    name = _validate(name)
    home = config.profiles_root() / name
    if not home.is_dir():
        print(f"unknown profile '{name}' (create it first: agent3 profile create {name})")
        return 1
    base = config.base_agent3_home()
    base.mkdir(parents=True, exist_ok=True)
    active = base / "active_profile"
    active.write_text(name + "\n", encoding="utf-8")
    try:
        os.chmod(active, 0o600)
    except OSError:
        pass
    print(f"active profile -> {name} ({home})")
    print("running processes keep their current home; restart them to switch.")
    return 0


def list_profiles() -> list[tuple[str, Path]]:
    root = config.profiles_root()
    if not root.is_dir():
        return []
    return [(p.name, p) for p in sorted(root.iterdir()) if p.is_dir()]


def cmd_profile(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog=f"{config.env('AGENT3_SLUG', 'agent3')} profile",
        description="Isolated agent3 homes under ~/.agent3/profiles/<name>.",
    )
    sub = parser.add_subparsers(dest="action")
    sub.add_parser("list", help="list profiles")
    sub.add_parser("current", help="show the active profile and effective home")
    sub.add_parser("show", help="show paths for the active profile")
    p_create = sub.add_parser("create", help="create a profile directory")
    p_create.add_argument("name")
    p_use = sub.add_parser("use", help="set the active profile for new processes")
    p_use.add_argument("name")
    args = parser.parse_args(argv)
    action = args.action or "current"
    try:
        if action == "list":
            profiles = list_profiles()
            if not profiles:
                print("(no profiles yet — agent3 profile create <name>)")
                return 0
            active = config.current_profile()
            for name, path in profiles:
                print(f"{'*' if name == active else ' '} {name}\t{path}")
            return 0
        if action == "create":
            return create_profile(args.name)
        if action == "use":
            return use_profile(args.name)
        if action in ("current", "show"):
            name = config.current_profile()
            print(f"profile: {name or '(default)'}")
            print(f"home: {config.agent3_home()}")
            print(f"base: {config.base_agent3_home()}")
            if action == "show":
                home = config.agent3_home()
                for label, path in (
                    ("skills", config.user_skills_dir()),
                    ("cron", config.cron_file()),
                    ("config", home / "config.yaml"),
                ):
                    print(f"{label}: {path}")
            return 0
    except ValueError as exc:
        print(f"profile: {exc}")
        return 2
    return 0
