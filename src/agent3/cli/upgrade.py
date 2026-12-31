"""``agent3 upgrade`` — check/apply fast-forward updates from the git remote.

Safe by design: apply refuses a dirty worktree, only fast-forwards the current
branch to its upstream, never force-pushes, never touches the running process
(the operator restarts the gateway afterwards via /restart).
"""

from __future__ import annotations

import argparse
import subprocess
from pathlib import Path
from typing import Any

from ..infra.config import REPO_ROOT


class UpgradeError(RuntimeError):
    pass


def _git(repo: Path, *args: str, timeout: float = 30.0) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", "-C", str(repo), *args],
        capture_output=True,
        text=True,
        timeout=timeout,
        check=False,
    )


def _run(repo: Path, *args: str, timeout: float = 30.0) -> str:
    proc = _git(repo, *args, timeout=timeout)
    if proc.returncode != 0:
        msg = (proc.stderr or proc.stdout or "").strip().splitlines()
        raise UpgradeError(f"git {' '.join(args)} failed: {msg[-1] if msg else proc.returncode}")
    return (proc.stdout or "").strip()


def _branch(repo: Path) -> str:
    branch = _run(repo, "rev-parse", "--abbrev-ref", "HEAD")
    if branch == "HEAD":
        raise UpgradeError("detached HEAD — checkout a branch before upgrading")
    return branch


def check_upgrade(repo: str | Path = REPO_ROOT, *, fetch: bool = True) -> dict[str, Any]:
    repo = Path(repo)
    branch = _branch(repo)
    if fetch:
        _run(repo, "fetch", "--quiet", "origin", timeout=45.0)
    upstream = f"origin/{branch}"
    try:
        remote_sha = _run(repo, "rev-parse", upstream)
    except UpgradeError as exc:
        raise UpgradeError(f"upstream {upstream} not found (set an origin remote)") from exc
    local_sha = _run(repo, "rev-parse", "HEAD")
    counts = _run(repo, "rev-list", "--left-right", "--count", f"HEAD...{upstream}")
    ahead_s, behind_s = (counts.split() + ["0", "0"])[:2]
    commits = []
    if int(behind_s) > 0:
        raw = _run(repo, "log", "--oneline", "--no-decorate", f"HEAD..{upstream}", "-n", "20")
        commits = [ln for ln in raw.splitlines() if ln.strip()]
    return {
        "repo": str(repo),
        "branch": branch,
        "local_sha": local_sha,
        "remote_sha": remote_sha,
        "ahead": int(ahead_s),
        "behind": int(behind_s),
        "commits": commits,
        "dirty": bool(_run(repo, "status", "--porcelain")),
    }


def apply_upgrade(repo: str | Path = REPO_ROOT, *, fetch: bool = True) -> dict[str, Any]:
    repo = Path(repo)
    info = check_upgrade(repo, fetch=fetch)
    if info["dirty"]:
        raise UpgradeError("worktree has uncommitted changes — commit/stash them first")
    if info["ahead"] > 0:
        raise UpgradeError(f"local branch is ahead of {info['branch']} upstream by {info['ahead']}")
    if info["behind"] == 0:
        info["changed"] = False
        return info
    old = info["local_sha"]
    _run(repo, "merge", "--ff-only", f"origin/{info['branch']}")
    new = _run(repo, "rev-parse", "HEAD")
    info.update({"changed": True, "old_sha": old, "new_sha": new})
    return info


def cmd_upgrade(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="agent3 upgrade",
        description="Check or fast-forward-update agent3 from its git origin.",
    )
    parser.add_argument("action", nargs="?", choices=("check", "apply"), default="check")
    parser.add_argument("--repo", type=Path, default=REPO_ROOT)
    parser.add_argument("--no-fetch", action="store_true", help="use the last fetched refs")
    args = parser.parse_args(argv)
    try:
        info = (
            apply_upgrade(args.repo, fetch=not args.no_fetch)
            if args.action == "apply"
            else check_upgrade(args.repo, fetch=not args.no_fetch)
        )
    except UpgradeError as exc:
        print(f"upgrade: {exc}")
        return 1
    except subprocess.TimeoutExpired:
        print("upgrade: git timed out (network?)")
        return 1
    if info["behind"] == 0 and info.get("changed") is not False:
        print(f"up to date on {info['branch']} ({info['local_sha'][:7]}).")
    elif info.get("changed"):
        print(
            f"updated {info['branch']}: {info['old_sha'][:7]} -> {info['new_sha'][:7]} "
            f"({info['behind']} commit(s)). Restart the gateway to load it."
        )
    elif info["behind"] == 0:
        print(f"already up to date on {info['branch']} ({info['local_sha'][:7]}).")
    else:
        print(
            f"{info['branch']}: {info['behind']} commit(s) behind origin "
            f"(ahead {info['ahead']}, local {info['local_sha'][:7]})."
        )
        for ln in info["commits"]:
            print("  " + ln)
        if args.action == "check":
            print("run: agent3 upgrade apply")
    return 0
