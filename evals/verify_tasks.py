"""Verify eval tasks: schema, grader rejects an empty workspace, accepts reference.

Usage: python3 evals/verify_tasks.py [task_id ...]
Each task has ``task.json``, ``files/``, ``check.py`` and ``reference/`` (golden answer
files copied into a fresh workspace to prove the grader can pass).  No model calls.
"""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent
TASKS = ROOT / "tasks"


def _score(task_dir: Path, ws: Path) -> dict:
    p = subprocess.run(
        [sys.executable, str(task_dir / "check.py"), str(ws)],
        capture_output=True,
        text=True,
        timeout=90,
    )
    if p.returncode != 0:
        raise AssertionError(f"check.py exit {p.returncode}: {p.stderr[-300:] or p.stdout[-300:]}")
    lines = [ln.strip() for ln in p.stdout.splitlines() if ln.strip().startswith("{")]
    if not lines:
        raise AssertionError(f"check.py printed no JSON: {p.stdout[-300:]!r}")
    score = json.loads(lines[-1])
    for key in ("n_passed", "n_criteria", "all_pass"):
        if key not in score:
            raise AssertionError(f"score missing {key}: {score}")
    if not isinstance(score["n_passed"], int) or not isinstance(score["n_criteria"], int):
        raise AssertionError(f"score ints invalid: {score}")
    if score["n_criteria"] < 1 or not (0 <= score["n_passed"] <= score["n_criteria"]):
        raise AssertionError(f"score range invalid: {score}")
    if bool(score["all_pass"]) != (score["n_passed"] == score["n_criteria"]):
        raise AssertionError(f"all_pass inconsistent: {score}")
    return score


def _ws(task_dir: Path, *, reference: bool) -> Path:
    ws = Path(tempfile.mkdtemp(prefix="evalws-"))
    files = task_dir / "files"
    if files.is_dir():
        shutil.copytree(files, ws, dirs_exist_ok=True)
    if reference:
        ref = task_dir / "reference"
        if not ref.is_dir():
            raise AssertionError("missing reference/ dir")
        shutil.copytree(ref, ws, dirs_exist_ok=True)
    return ws


def verify_task(task_dir: Path) -> tuple[dict, dict]:
    meta = json.loads((task_dir / "task.json").read_text(encoding="utf-8"))
    if not str(meta.get("prompt") or "").strip() or not str(meta.get("domain") or "").strip():
        raise AssertionError("task.json needs prompt and domain")
    if not (task_dir / "check.py").is_file():
        raise AssertionError("missing check.py")
    empty = _ws(task_dir, reference=False)
    ref = _ws(task_dir, reference=True)
    try:
        s0 = _score(task_dir, empty)
        s1 = _score(task_dir, ref)
    finally:
        shutil.rmtree(empty, ignore_errors=True)
        shutil.rmtree(ref, ignore_errors=True)
    if s0["all_pass"]:
        raise AssertionError(f"empty workspace already passes: {s0}")
    if not s1["all_pass"]:
        raise AssertionError(f"reference solution does not pass: {s1}")
    return s0, s1


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    ids = argv or sorted(p.name for p in TASKS.iterdir() if (p / "task.json").is_file())
    failed = 0
    for tid in ids:
        td = TASKS / tid
        try:
            s0, s1 = verify_task(td)
            print(f"OK   {tid:32s} empty={s0['n_passed']}/{s0['n_criteria']} ref={s1['n_passed']}/{s1['n_criteria']}")
        except Exception as exc:  # noqa: BLE001
            failed += 1
            print(f"FAIL {tid:32s} {exc}")
    print(f"tasks={len(ids)} failed={failed}")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
