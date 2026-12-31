"""Hidden grader for hidden-cron-next (graded tests never enter the workspace)."""

import json
import subprocess
import sys
from pathlib import Path

ws = Path(sys.argv[1]).resolve()

NAMES = [
    "every_minute",
    "hourly_daily",
    "steps",
    "lists_ranges",
    "names_dow7",
    "dom_dow_or",
    "single_restriction",
    "macros",
    "feb29",
    "dom31",
    "invalid",
    "strictly_after",
]

CHILD = r'''
import importlib.util
import json
import sys
from datetime import datetime

ws = sys.argv[1]
try:
    spec = importlib.util.spec_from_file_location("_cron_under_test", ws + "/cronnext.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules["_cron_under_test"] = mod
    spec.loader.exec_module(mod)
except BaseException as exc:
    print(json.dumps({"fatal": type(exc).__name__ + ": " + str(exc)}))
    raise SystemExit(0)
next_run = getattr(mod, "next_run", None)
next_runs = getattr(mod, "next_runs", None)
if not callable(next_run) or not callable(next_runs):
    print(json.dumps({"fatal": "next_run/next_runs not found"}))
    raise SystemExit(0)

D = datetime


def raises(exc_type, fn):
    try:
        fn()
    except exc_type:
        return True
    except BaseException:
        return False
    return False


def c_every_minute():
    assert next_run("* * * * *", D(2027, 1, 1, 0, 0)) == D(2027, 1, 1, 0, 1)
    assert next_run("* * * * *", D(2027, 1, 1, 0, 0, 59, 900000)) == D(2027, 1, 1, 0, 1)
    got = next_runs("* * * * *", D(2027, 1, 1, 23, 58), 3)
    assert got == [D(2027, 1, 1, 23, 59), D(2027, 1, 2, 0, 0), D(2027, 1, 2, 0, 1)], got


def c_hourly_daily():
    assert next_run("0 * * * *", D(2027, 1, 1, 0, 30)) == D(2027, 1, 1, 1, 0)
    assert next_run("0 0 * * *", D(2027, 1, 1, 0, 0)) == D(2027, 1, 2, 0, 0)
    assert next_run("30 4 * * *", D(2027, 1, 1, 5, 0)) == D(2027, 1, 2, 4, 30)
    assert next_run("59 23 * * *", D(2027, 12, 31, 23, 59)) == D(2028, 1, 1, 23, 59)


def c_steps():
    assert next_run("*/15 * * * *", D(2027, 1, 1, 10, 7)) == D(2027, 1, 1, 10, 15)
    assert next_run("0 */6 * * *", D(2027, 1, 1, 5, 0)) == D(2027, 1, 1, 6, 0)
    assert next_run("0 0 1-10/3 * *", D(2027, 1, 4)) == D(2027, 1, 7)
    assert next_run("0 0 1-10/3 * *", D(2027, 1, 10)) == D(2027, 2, 1)


def c_lists_ranges():
    got = next_runs("5,35 2 * * *", D(2027, 1, 1, 2, 0), 3)
    assert got == [D(2027, 1, 1, 2, 5), D(2027, 1, 1, 2, 35), D(2027, 1, 2, 2, 5)], got
    assert next_run("0 3 * * 1-5", D(2027, 1, 1, 4, 0)) == D(2027, 1, 4, 3, 0)
    assert next_run("0 0 * * 0,6", D(2027, 1, 1)) == D(2027, 1, 2)


def c_names_dow7():
    assert next_run("0 0 * * SUN", D(2027, 1, 1)) == D(2027, 1, 3)
    assert next_run("0 0 * * 7", D(2027, 1, 1)) == D(2027, 1, 3)
    assert next_run("0 0 * * sun", D(2027, 1, 1)) == D(2027, 1, 3)
    assert next_run("0 0 1 JAN *", D(2027, 1, 1, 0, 0)) == D(2028, 1, 1)
    assert next_run("0 0 31 dec *", D(2027, 1, 1)) == D(2027, 12, 31)


def c_dom_dow_or():
    got = next_runs("0 0 1 * 1", D(2027, 1, 1), 4)
    assert got == [D(2027, 1, 4), D(2027, 1, 11), D(2027, 1, 18), D(2027, 1, 25)], got
    # both restricted: Friday OR the 13th -> Friday Jan 8 comes first
    assert next_run("0 0 13 * 5", D(2027, 1, 1)) == D(2027, 1, 8)
    assert next_run("0 0 13 * 5", D(2027, 1, 8, 0, 0)) == D(2027, 1, 13)


def c_single_restriction():
    assert next_run("0 0 * * 5", D(2027, 1, 1)) == D(2027, 1, 8)
    assert next_run("30 6 15 * *", D(2027, 1, 1)) == D(2027, 1, 15, 6, 30)
    assert next_run("0 0 * jan 1", D(2027, 1, 1)) == D(2027, 1, 4)


def c_macros():
    assert next_run("@daily", D(2027, 1, 1, 0, 0)) == D(2027, 1, 2)
    assert next_run("@DAILY", D(2027, 1, 1, 0, 0)) == D(2027, 1, 2)
    assert next_run("@hourly", D(2027, 1, 1, 0, 30)) == D(2027, 1, 1, 1, 0)
    assert next_run("@weekly", D(2027, 1, 1)) == D(2027, 1, 3)
    assert next_run("@monthly", D(2027, 1, 1)) == D(2027, 2, 1)
    assert next_run("@yearly", D(2027, 1, 1)) == D(2028, 1, 1)
    assert next_run("@midnight", D(2027, 1, 1, 1, 0)) == D(2027, 1, 2)


def c_feb29():
    assert next_run("0 0 29 2 *", D(2027, 1, 1)) == D(2028, 2, 29)
    assert next_run("0 0 29 2 *", D(2028, 3, 1)) == D(2032, 2, 29)


def c_dom31():
    assert next_run("0 0 31 * *", D(2027, 1, 31)) == D(2027, 3, 31)
    assert next_run("0 0 31 * *", D(2027, 3, 31)) == D(2027, 5, 31)


def c_invalid():
    bad = [
        "",
        "   ",
        "1 2 3 4",
        "1 2 3 4 5 6",
        "60 * * * *",
        "* 24 * * *",
        "* * 0 * *",
        "* * 32 * *",
        "* * * 13 *",
        "* * * * 8",
        "*/0 * * * *",
        "5-1 * * * *",
        "22-2 * * * *",
        "5/15 * * * *",
        "a * * * *",
        "@reboot",
        "@daily extra",
        "1,,2 * * * *",
    ]
    for expr in bad:
        assert raises(ValueError, lambda e=expr: next_run(e, D(2027, 1, 1))), (
            "must reject %r" % (expr,)
        )
    assert raises(ValueError, lambda: next_run("0 0 31 2 *", D(2027, 1, 1))), "impossible date"
    assert raises(ValueError, lambda: next_runs("@daily", D(2027, 1, 1), 0)), "n=0"
    assert raises(ValueError, lambda: next_runs("@daily", D(2027, 1, 1), -3)), "n<0"


def c_strictly_after():
    assert next_run("0 0 * * *", D(2027, 1, 2, 0, 0)) == D(2027, 1, 3)
    assert next_run("0 0 * * *", D(2027, 1, 1, 23, 59, 59, 999999)) == D(2027, 1, 2)
    assert isinstance(next_run("@daily", D(2027, 1, 1)), datetime)


CHECKS = [
    ("every_minute", c_every_minute),
    ("hourly_daily", c_hourly_daily),
    ("steps", c_steps),
    ("lists_ranges", c_lists_ranges),
    ("names_dow7", c_names_dow7),
    ("dom_dow_or", c_dom_dow_or),
    ("single_restriction", c_single_restriction),
    ("macros", c_macros),
    ("feb29", c_feb29),
    ("dom31", c_dom31),
    ("invalid", c_invalid),
    ("strictly_after", c_strictly_after),
]

results = {}
for name, fn in CHECKS:
    try:
        fn()
        results[name] = True
    except BaseException:
        results[name] = False
print(json.dumps({"results": results}))
'''


def main() -> int:
    try:
        proc = subprocess.run(
            [sys.executable, "-c", CHILD, str(ws)],
            capture_output=True,
            text=True,
            timeout=90,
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
    passed = sum(1 for name in NAMES if results.get(name) is True)
    score = {
        "n_passed": passed,
        "n_criteria": len(NAMES),
        "all_pass": passed == len(NAMES),
        "detail": payload.get("fatal") or {n: results.get(n, False) for n in NAMES},
    }
    print(json.dumps(score, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
