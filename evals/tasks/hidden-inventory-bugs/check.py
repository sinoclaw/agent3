"""Hidden grader for hidden-inventory-bugs.

The graded assertions live here, never in the rollout workspace (the workspace only
carries SPEC.md, the module and a passing visible test file).
"""

import json
import subprocess
import sys
from pathlib import Path

ws = Path(sys.argv[1]).resolve()

CHILD = r'''
import importlib.util
import json
import sys
from decimal import Decimal

ws = sys.argv[1]
try:
    spec = importlib.util.spec_from_file_location("_inv_under_test", ws + "/inventory.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules["_inv_under_test"] = mod
    spec.loader.exec_module(mod)
except BaseException as exc:
    print(json.dumps({"fatal": type(exc).__name__ + ": " + str(exc)}))
    raise SystemExit(0)

try:
    apply_movements = mod.apply_movements
    stock_value = mod.stock_value
    expiring_by = mod.expiring_by
    InsufficientStock = mod.InsufficientStock
except BaseException as exc:
    print(json.dumps({"fatal": "missing public name: " + str(exc)}))
    raise SystemExit(0)


def c1_idempotent():
    m = {"id": "m1", "sku": "A", "qty": 5, "date": "2027-02-01", "expiry": None}
    lots, applied = apply_movements([], [m], applied_ids={"m1"})
    assert lots == [], "already-applied id was applied again: %r" % (lots,)
    assert "m1" in applied
    lots2, _ = apply_movements([], [m, dict(m)], applied_ids=())
    assert [lot["qty"] for lot in lots2] == [5], "duplicate id in one batch applied twice: %r" % (lots2,)


def c2_fefo_tiebreak():
    lots = [
        {"id": "L2", "sku": "A", "qty": 2, "expiry": "2027-03-01"},
        {"id": "L1", "sku": "A", "qty": 2, "expiry": "2027-03-01"},
    ]
    out, _ = apply_movements(
        lots, [{"id": "x", "sku": "A", "qty": -1, "date": "2027-02-01", "expiry": None}]
    )
    by = {lot["id"]: lot["qty"] for lot in out}
    assert by == {"L1": 1, "L2": 2}, "tie-break must consume lowest lot id first: %r" % (by,)


def c3_empty_lot_dropped():
    lots = [
        {"id": "L1", "sku": "A", "qty": 2, "expiry": "2027-03-01"},
        {"id": "L2", "sku": "A", "qty": 2, "expiry": "2027-04-01"},
    ]
    out, _ = apply_movements(
        lots, [{"id": "x", "sku": "A", "qty": -2, "date": "2027-02-01", "expiry": None}]
    )
    assert [lot["id"] for lot in out] == ["L2"], "zero-qty lot kept: %r" % (out,)


def c4_insufficient_stock():
    lots = [{"id": "L1", "sku": "A", "qty": 2, "expiry": "2027-03-01"}]
    snapshot = json.dumps(lots, sort_keys=True)
    try:
        apply_movements(
            lots, [{"id": "x", "sku": "A", "qty": -5, "date": "2027-02-01", "expiry": None}]
        )
    except InsufficientStock:
        pass
    except BaseException as exc:
        raise AssertionError("expected InsufficientStock, got %s" % type(exc).__name__) from exc
    else:
        raise AssertionError("over-issue did not raise InsufficientStock")
    assert json.dumps(lots, sort_keys=True) == snapshot, "input lots mutated on failure"


def c5_half_up_value():
    lots = [
        {"id": "a", "sku": "A", "qty": 1, "expiry": None},
        {"id": "b", "sku": "A", "qty": 1, "expiry": None},
    ]
    value = stock_value(lots, {"A": "0.125"})
    assert isinstance(value, Decimal), "expected Decimal, got %s" % type(value).__name__
    assert value == Decimal("0.25"), "rounding must happen once on the total: %r" % (value,)
    single = stock_value([{"id": "a", "sku": "A", "qty": 1, "expiry": None}], {"A": "1.005"})
    assert single == Decimal("1.01"), "half-up expected, got %r" % (single,)


def c6_expiry_boundary():
    lots = [{"id": "L1", "sku": "A", "qty": 3, "expiry": "2027-02-01"}]
    out, _ = apply_movements(
        lots, [{"id": "x", "sku": "A", "qty": -3, "date": "2027-02-01", "expiry": None}]
    )
    assert out == [], "lot expiring on the movement date is still usable: %r" % (out,)
    expired = [{"id": "L1", "sku": "A", "qty": 3, "expiry": "2027-01-31"}]
    try:
        apply_movements(
            expired, [{"id": "y", "sku": "A", "qty": -1, "date": "2027-02-01", "expiry": None}]
        )
    except InsufficientStock:
        return
    except BaseException as exc:
        raise AssertionError("expected InsufficientStock, got %s" % type(exc).__name__) from exc
    raise AssertionError("expired lot was consumed")


def c7_expiring_by():
    lots = [
        {"id": "L2", "sku": "A", "qty": 1, "expiry": "2027-02-01"},
        {"id": "L1", "sku": "A", "qty": 1, "expiry": "2027-02-01"},
        {"id": "L0", "sku": "A", "qty": 1, "expiry": None},
        {"id": "L3", "sku": "A", "qty": 1, "expiry": "2027-01-01"},
    ]
    got = expiring_by(lots, "2027-02-01")
    assert got == ["L3", "L1", "L2"], "expiring_by wrong: %r" % (got,)


def c8_no_input_mutation():
    lots = [{"id": "L1", "sku": "A", "qty": 5, "expiry": "2027-03-01"}]
    before = json.dumps(lots, sort_keys=True)
    ids = {"old"}
    out, applied = apply_movements(
        lots,
        [{"id": "n1", "sku": "A", "qty": -2, "date": "2027-02-01", "expiry": None}],
        applied_ids=ids,
    )
    assert json.dumps(lots, sort_keys=True) == before, "input lots mutated"
    assert ids == {"old"}, "applied_ids argument mutated"
    assert applied == {"old", "n1"}, "applied set wrong: %r" % (applied,)
    assert [(lot["id"], lot["qty"]) for lot in out] == [("L1", 3)]


CHECKS = [
    ("idempotent", c1_idempotent),
    ("fefo_tiebreak", c2_fefo_tiebreak),
    ("empty_lot_dropped", c3_empty_lot_dropped),
    ("insufficient_stock", c4_insufficient_stock),
    ("half_up_value", c5_half_up_value),
    ("expiry_boundary", c6_expiry_boundary),
    ("expiring_by", c7_expiring_by),
    ("no_input_mutation", c8_no_input_mutation),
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
    names = [
        "idempotent",
        "fefo_tiebreak",
        "empty_lot_dropped",
        "insufficient_stock",
        "half_up_value",
        "expiry_boundary",
        "expiring_by",
        "no_input_mutation",
    ]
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
    passed = sum(1 for name in names if results.get(name) is True)
    score = {
        "n_passed": passed,
        "n_criteria": len(names),
        "all_pass": passed == len(names),
        "detail": payload.get("fatal") or {n: results.get(n, False) for n in names},
    }
    print(json.dumps(score, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
