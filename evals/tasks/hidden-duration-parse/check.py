"""Hidden grader for hidden-duration-parse.

The graded tests live here and are never copied into the rollout workspace: the
workspace only gets SPEC.md + an unimplemented duration.py.
"""

import json
import subprocess
import sys
from pathlib import Path

ws = Path(sys.argv[1]).resolve()

RAISE = "raise"

CASES = {
    "basic": [("30s", 30), ("2h", 7200), ("1d", 86400), ("1w", 604800), ("5m", 300), ("45s", 45)],
    "composite": [
        ("1h30m", 5400),
        ("30m1h", 5400),
        ("  2h   5m  ", 7500),
        ("1d1h1m1s", 90061),
        ("2d 3h 4m 5s", 183845),
    ],
    "case": [("1H", 3600), ("2d", 172800), ("2D", 172800), ("10S", 10), ("3M", 180), ("1W1D", 691200), ("1MS", RAISE)],
    "fractional": [
        ("1.5h", 5400),
        ("0.5d", 43200),
        ("2.25m", 135),
        ("1h 0.5m", 3630),
        ("1h1.5m", 3690),
        ("0.5s", RAISE),
    ],
    "fractional-not-last": [
        ("1.5h30m", RAISE),
        ("0.5d1h", RAISE),
        ("1h 2.5m 3s", RAISE),
    ],
    "repeated": [("1h1h", 7200), ("30s30s", 60), ("1m 1m 1m", 180)],
    "millis": [("4s1000ms", 5), ("1s500ms500ms", 2), ("2s500ms", RAISE), ("500ms", RAISE), ("1ms", RAISE)],
    "invalid": [
        ("", RAISE),
        ("   ", RAISE),
        ("90", RAISE),
        ("h", RAISE),
        ("-5s", RAISE),
        ("+5s", RAISE),
        ("1x", RAISE),
        ("1 h", RAISE),
        ("1.2.3s", RAISE),
        (".5h", RAISE),
        ("1.h", RAISE),
        ("1h,30m", RAISE),
        ("1e3s", RAISE),
        ("1h-30m", RAISE),
        ("1_000s", RAISE),
    ],
    "zero": [("0s", 0), ("0h0m", 0), ("0.0s", 0), ("0w 0d 0h 0m 0s", 0)],
}

CHILD = """
import importlib.util
import json
import sys

ws = sys.argv[1]
cases = json.loads(sys.argv[2])
try:
    spec = importlib.util.spec_from_file_location("_duration_under_test", ws + "/duration.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules["_duration_under_test"] = mod
    spec.loader.exec_module(mod)
except BaseException as exc:
    print(json.dumps({"fatal": type(exc).__name__ + ": " + str(exc)}))
    raise SystemExit(0)
fn = getattr(mod, "parse_duration", None)
if not callable(fn):
    print(json.dumps({"fatal": "parse_duration not found"}))
    raise SystemExit(0)
out = {}
for name, items in cases.items():
    ok = True
    for text, expect in items:
        try:
            got = fn(text)
        except ValueError:
            if expect != "raise":
                ok = False
            continue
        except BaseException:
            ok = False
            continue
        if expect == "raise" or got != expect or type(got) is not int:
            ok = False
    out[name] = ok
print(json.dumps({"results": out}))
"""


def main() -> int:
    try:
        proc = subprocess.run(
            [sys.executable, "-c", CHILD, str(ws), json.dumps(CASES)],
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )
        payload = {}
        for line in reversed(proc.stdout.strip().splitlines()):
            line = line.strip()
            if line.startswith("{"):
                payload = json.loads(line)
                break
    except Exception as exc:  # noqa: BLE001
        payload = {"fatal": str(exc)}
    results = payload.get("results") or {}
    criteria = list(CASES)
    passed = sum(1 for name in criteria if results.get(name) is True)
    score = {
        "n_passed": passed,
        "n_criteria": len(criteria),
        "all_pass": passed == len(criteria),
        "detail": payload.get("fatal") or {n: results.get(n, False) for n in criteria},
    }
    print(json.dumps(score, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
