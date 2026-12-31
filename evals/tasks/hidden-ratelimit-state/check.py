"""Hidden grader for hidden-ratelimit-state (graded tests never enter the workspace)."""

import json
import subprocess
import sys
from pathlib import Path

ws = Path(sys.argv[1]).resolve()

NAMES = [
    "init_validation",
    "pure_query",
    "refill_clamped",
    "consumption",
    "fractional_refill",
    "backwards_time",
    "cost_validation",
    "bounds",
]

CHILD = r'''
import importlib.util
import json
import sys

ws = sys.argv[1]
try:
    spec = importlib.util.spec_from_file_location("_limiter_under_test", ws + "/ratelimit.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules["_limiter_under_test"] = mod
    spec.loader.exec_module(mod)
except BaseException as exc:
    print(json.dumps({"fatal": type(exc).__name__ + ": " + str(exc)}))
    raise SystemExit(0)
Limiter = getattr(mod, "Limiter", None)
if Limiter is None:
    print(json.dumps({"fatal": "Limiter not found"}))
    raise SystemExit(0)


def est_raises(exc_type, fn):
    try:
        fn()
    except exc_type:
        return True
    except BaseException:
        return False
    return False


def c1_init_validation():
    assert est_raises(ValueError, lambda: Limiter(0, 1)), "capacity 0 must raise"
    assert est_raises(ValueError, lambda: Limiter(-1, 1)), "negative capacity must raise"
    assert est_raises(ValueError, lambda: Limiter(1, -0.5)), "negative refill must raise"
    lim = Limiter(2, 0)
    assert lim.tokens(0) == 2, "bucket must start full"
    assert lim.capacity == 2 and lim.refill_per_second == 0, "attributes unreadable"
    lim2 = Limiter(3, 1, start=5)
    assert lim2.tokens(5) == 3, "bucket must start full at start time"


def c2_pure_query():
    lim = Limiter(10, 1)
    assert lim.allow(0) is True
    first = lim.tokens(5)
    assert first == 10, "expected clamped level 10, got %r" % (first,)
    assert lim.tokens(5) == first, "tokens() must be repeatable"
    # tokens() must not change what allow() sees
    assert lim.allow(5) is True, "tokens() consumed tokens"
    assert lim.tokens(5) == 9, "expected 9 after one allow, got %r" % (lim.tokens(5),)


def c3_refill_clamped():
    lim = Limiter(2, 0.5)
    assert lim.allow(0) is True
    assert lim.tokens(100) == 2, "refill must clamp at capacity, got %r" % (lim.tokens(100),)
    assert lim.allow(100) is True
    assert lim.tokens(100) == 1, "expected 1 after allow, got %r" % (lim.tokens(100),)


def c4_consumption():
    lim = Limiter(2, 0)
    assert lim.allow(0) is True
    assert lim.allow(0) is True
    assert lim.allow(0) is False, "empty bucket must refuse"
    assert lim.tokens(0) == 0


def c5_fractional_refill():
    lim = Limiter(2, 0.5)
    assert lim.allow(0) is True
    assert abs(lim.tokens(1) - 1.5) < 1e-9, "expected 1.5, got %r" % (lim.tokens(1),)
    assert lim.allow(1) is True
    assert lim.allow(1.9) is False, "0.95 tokens must refuse cost 1"
    assert lim.allow(100) is True
    assert lim.tokens(100) == 1, "expected 1 after clamp+allow, got %r" % (lim.tokens(100),)


def c6_backwards_time():
    lim = Limiter(5, 1)
    assert lim.allow(10) is True
    assert est_raises(ValueError, lambda: lim.tokens(9)), "tokens() must reject going back"
    assert est_raises(ValueError, lambda: lim.allow(9)), "allow() must reject going back"
    assert lim.tokens(10) == 4, "state changed by a rejected call: %r" % (lim.tokens(10),)


def c7_cost_validation():
    lim = Limiter(2, 1)
    assert lim.allow(0) is True and lim.allow(0) is True
    assert est_raises(ValueError, lambda: lim.allow(1, 0)), "cost 0 must raise"
    assert est_raises(ValueError, lambda: lim.allow(1, -1)), "negative cost must raise"
    assert lim.tokens(0) == 0, "rejected cost check changed state"
    assert lim.allow(10, 3) is False, "cost above capacity must be refused"
    assert lim.tokens(10) == 2, "refill must still be applied on refusal: %r" % (lim.tokens(10),)
    assert lim.allow(10) is True


def c8_bounds():
    lim = Limiter(3, 0.7)
    t = 0.0
    for i in range(60):
        t += 0.3
        assert lim.allow(t) in (True, False)
        level = lim.tokens(t)
        assert 0 <= level <= 3, "level out of bounds: %r at t=%r" % (level, t)
        if i % 7 == 0:
            assert lim.allow(t, 3) in (True, False)


CHECKS = [
    ("init_validation", c1_init_validation),
    ("pure_query", c2_pure_query),
    ("refill_clamped", c3_refill_clamped),
    ("consumption", c4_consumption),
    ("fractional_refill", c5_fractional_refill),
    ("backwards_time", c6_backwards_time),
    ("cost_validation", c7_cost_validation),
    ("bounds", c8_bounds),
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
