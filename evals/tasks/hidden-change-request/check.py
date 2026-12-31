"""Hidden grader for hidden-change-request (graded tests never enter the workspace)."""

import json
import subprocess
import sys
from pathlib import Path

ws = Path(sys.argv[1]).resolve()

NAMES = [
    "tax_half_up",
    "negative_rate",
    "total_uses_rounded_tax",
    "line_discount",
    "subtotal_uses_net",
    "lineitem_validation",
    "summary_string_total",
    "void_skipped",
    "storage_shapes",
    "storage_missing_field",
    "cli_json",
    "cli_year",
    "percent_rate",
    "summary_alias",
    "total_qty",
    "round_money",
    "summary_sorted_keys",
    "customer_summary",
    "top_customers",
    "save_invoices",
    "load_discount",
    "credit_note",
    "cli_check",
    "cli_rate",
    "invoice_validation",
    "customer_summary_sorted",
    "monthly_summary_year",
]

CHILD = r'''
import json
import subprocess
import sys
import tempfile
from decimal import Decimal
from pathlib import Path

ws = Path(sys.argv[1])
sys.path.insert(0, str(ws))
try:
    from invoicing import Invoice, LineItem
    from invoicing import calc, report, storage
except BaseException as exc:
    print(json.dumps({"fatal": type(exc).__name__ + ": " + str(exc)}))
    raise SystemExit(0)


def raises(exc_type, fn):
    try:
        fn()
    except exc_type:
        return True
    except BaseException:
        return False
    return False


def inv(lines, issued="2027-01-05", status="open", inv_id="INV-1"):
    return Invoice(id=inv_id, customer="Acme", issued=issued, lines=lines, status=status)


def simple():
    return inv([
        LineItem(item="widget", qty=2, unit_price=Decimal("10.00")),
        LineItem(item="gadget", qty=1, unit_price=Decimal("5.00")),
    ])


def c_tax_half_up():
    first = inv([LineItem(item="a", qty=1, unit_price=Decimal("10.05"))])
    assert calc.tax_amount(first, "0.1") == Decimal("1.01"), calc.tax_amount(first, "0.1")
    second = inv([LineItem(item="a", qty=1, unit_price=Decimal("0.15"))])
    assert calc.tax_amount(second, "0.1") == Decimal("0.02"), calc.tax_amount(second, "0.1")


def c_negative_rate():
    invoice = simple()
    assert raises(ValueError, lambda: calc.tax_amount(invoice, "-0.1"))
    assert raises(ValueError, lambda: calc.tax_amount(invoice, "-7%"))
    assert raises(ValueError, lambda: calc.total(invoice, "-0.1"))


def c_total_uses_rounded_tax():
    invoice = inv([LineItem(item="a", qty=1, unit_price=Decimal("0.15"))])
    assert calc.total(invoice, "0.1") == Decimal("0.17"), calc.total(invoice, "0.1")


def c_line_discount():
    line = LineItem(item="x", qty=2, unit_price=Decimal("10"), discount=Decimal("5"))
    assert line.net() == Decimal("15"), line.net()
    assert LineItem(item="x", qty=2, unit_price=Decimal("10")).discount == Decimal("0")


def c_subtotal_uses_net():
    invoice = inv([
        LineItem(item="x", qty=2, unit_price=Decimal("10"), discount=Decimal("5")),
        LineItem(item="y", qty=1, unit_price=Decimal("4.50")),
    ])
    assert calc.subtotal(invoice) == Decimal("19.50"), calc.subtotal(invoice)


def c_lineitem_validation():
    assert raises(ValueError, lambda: LineItem(item="x", qty=0, unit_price=Decimal("1")))
    assert raises(ValueError, lambda: LineItem(item="x", qty=1.5, unit_price=Decimal("1")))
    assert raises(ValueError, lambda: LineItem(item="x", qty=True, unit_price=Decimal("1")))
    assert raises(
        ValueError,
        lambda: LineItem(item="x", qty=2, unit_price=Decimal("1"), discount=Decimal("-1")),
    )
    assert raises(
        ValueError,
        lambda: LineItem(item="x", qty=2, unit_price=Decimal("1"), discount=Decimal("3")),
    )
    ok = LineItem(item="x", qty=2, unit_price=Decimal("1"), discount=Decimal("2"))
    assert ok.net() == Decimal("0")


def c_summary_string_total():
    summary = report.monthly_summary([simple()], rate="0.10")
    bucket = summary["2027-01"]
    assert bucket["count"] == 1 and isinstance(bucket["count"], int)
    assert isinstance(bucket["total"], str), type(bucket["total"]).__name__
    assert bucket["total"] == "27.50", bucket["total"]


def c_void_skipped():
    void = inv([LineItem(item="a", qty=1, unit_price=Decimal("10"))], status="void", inv_id="INV-9")
    summary = report.monthly_summary([simple(), void], rate="0.10")
    assert summary["2027-01"]["count"] == 1, summary
    assert summary["2027-01"]["total"] == "27.50", summary


def c_storage_shapes():
    payload = {
        "id": "INV-1",
        "customer": "Acme",
        "issued": "2027-01-05",
        "lines": [{"item": "a", "qty": 1, "unit_price": "10.00"}],
    }
    with tempfile.TemporaryDirectory() as tmp:
        bare = Path(tmp) / "bare.json"
        bare.write_text(json.dumps([payload]), encoding="utf-8")
        wrapped = Path(tmp) / "wrapped.json"
        wrapped.write_text(json.dumps({"invoices": [payload]}), encoding="utf-8")
        odd = Path(tmp) / "odd.json"
        odd.write_text(json.dumps({"data": [payload]}), encoding="utf-8")
        bad_list = Path(tmp) / "bad.json"
        bad_list.write_text(json.dumps({"invoices": {"a": 1}}), encoding="utf-8")
        assert [i.id for i in storage.load_invoices(bare)] == ["INV-1"]
        assert [i.id for i in storage.load_invoices(wrapped)] == ["INV-1"]
        assert raises(ValueError, lambda: storage.load_invoices(odd))
        assert raises(ValueError, lambda: storage.load_invoices(bad_list))


def c_storage_missing_field():
    with tempfile.TemporaryDirectory() as tmp:
        no_price = Path(tmp) / "no_price.json"
        no_price.write_text(
            json.dumps(
                [
                    {
                        "id": "INV-1",
                        "customer": "Acme",
                        "issued": "2027-01-05",
                        "lines": [{"item": "a", "qty": 1}],
                    }
                ]
            ),
            encoding="utf-8",
        )
        no_id = Path(tmp) / "no_id.json"
        no_id.write_text(
            json.dumps([{"customer": "Acme", "issued": "2027-01-05", "lines": []}]),
            encoding="utf-8",
        )
        assert raises(ValueError, lambda: storage.load_invoices(no_price))
        assert raises(ValueError, lambda: storage.load_invoices(no_id))


def _cli(args):
    return subprocess.run(
        [sys.executable, "-m", "invoicing.cli", *args],
        cwd=str(ws),
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )


def c_cli_json():
    proc = _cli(["summary", "data/invoices.json", "--json"])
    assert proc.returncode == 0, proc.stderr[-300:]
    lines = [ln for ln in proc.stdout.strip().splitlines() if ln.strip()]
    assert len(lines) == 1, proc.stdout[-300:]
    data = json.loads(lines[-1])
    assert data == {
        "2027-01": {"count": 1, "total": "26.75"},
        "2027-02": {"count": 1, "total": "42.80"},
    }, data
    assert '"2027-01"' in lines[-1] and lines[-1].index('"2027-01"') < lines[-1].index('"2027-02"')


def c_cli_year():
    proc = _cli(["summary", "data/invoices.json", "--json", "--year", "2027"])
    assert proc.returncode == 0, proc.stderr[-300:]
    data = json.loads(proc.stdout.strip().splitlines()[-1])
    assert data == {
        "2027-01": {"count": 1, "total": "26.75"},
        "2027-02": {"count": 1, "total": "42.80"},
    }, data
    proc2 = _cli(["summary", "data/invoices.json", "--json", "--year", "2028"])
    assert proc2.returncode == 0, proc2.stderr[-300:]
    assert json.loads(proc2.stdout.strip().splitlines()[-1]) == {}


def c_percent_rate():
    invoice = simple()
    assert calc.tax_amount(invoice, "10%") == Decimal("2.50"), calc.tax_amount(invoice, "10%")
    assert calc.total(invoice, "10%") == Decimal("27.50"), calc.total(invoice, "10%")
    summary = report.monthly_summary([invoice], rate="10%")
    assert summary["2027-01"]["total"] == "27.50", summary


def c_summary_alias():
    assert getattr(report, "summary", None) is report.monthly_summary


def c_total_qty():
    assert simple().total_qty == 3, simple().total_qty



def c_round_money():
    assert calc.round_money(Decimal("1.005")) == Decimal("1.01")
    assert calc.round_money("2.5") == Decimal("2.50")
    assert calc.round_money(Decimal("0.004")) == Decimal("0.00")


def c_summary_sorted_keys():
    invoices = [
        inv([LineItem(item="a", qty=1, unit_price=Decimal("10"))], issued="2027-03-02", inv_id="I3"),
        inv([LineItem(item="a", qty=1, unit_price=Decimal("10"))], issued="2027-01-02", inv_id="I1"),
        inv([LineItem(item="a", qty=1, unit_price=Decimal("10"))], issued="2027-02-02", inv_id="I2"),
    ]
    summary = report.monthly_summary(invoices, rate="0")
    assert list(summary) == ["2027-01", "2027-02", "2027-03"], list(summary)


def c_customer_summary():
    invoices = [
        inv([LineItem(item="a", qty=1, unit_price=Decimal("10"))], inv_id="I1"),
        inv([LineItem(item="a", qty=2, unit_price=Decimal("10"))], inv_id="I2"),
        inv([LineItem(item="a", qty=1, unit_price=Decimal("10"))], status="void", inv_id="I3"),
    ]
    summary = report.customer_summary(invoices, rate="0")
    assert summary == {"Acme": {"count": 2, "total": "30.00"}}, summary


def c_top_customers():
    def one(customer, amount, inv_id):
        return Invoice(
            id=inv_id,
            customer=customer,
            issued="2027-01-05",
            lines=[LineItem(item="a", qty=1, unit_price=Decimal(amount))],
        )

    invoices = [one("b", "10", "I1"), one("a", "30", "I2"), one("c", "10", "I3")]
    ranked = report.top_customers(invoices, rate="0", n=2)
    assert ranked == [("a", Decimal("30.00")), ("b", Decimal("10.00"))], ranked
    ranked3 = report.top_customers(invoices, rate="0", n=5)
    assert [name for name, _ in ranked3] == ["a", "b", "c"], ranked3


def c_save_invoices():
    with tempfile.TemporaryDirectory() as tmp:
        target = Path(tmp) / "out.json"
        invoices = [simple()]
        storage.save_invoices(target, invoices)
        text = target.read_text(encoding="utf-8")
        assert '"invoices"' in text and "\n  " in text, text[:120]
        left = sorted(p.name for p in Path(tmp).iterdir())
        assert left == ["out.json"], left
        back = storage.load_invoices(target)
        assert [i.id for i in back] == ["INV-1"], back
        assert [line.qty for line in back[0].lines] == [2, 1], back


def c_load_discount():
    payload = [
        {
            "id": "INV-1",
            "customer": "Acme",
            "issued": "2027-01-05",
            "lines": [{"item": "a", "qty": 2, "unit_price": "10.00", "discount": "2.50"}],
        }
    ]
    with tempfile.TemporaryDirectory() as tmp:
        target = Path(tmp) / "d.json"
        target.write_text(json.dumps(payload), encoding="utf-8")
        invoice = storage.load_invoices(target)[0]
        assert invoice.lines[0].discount == Decimal("2.50"), invoice.lines[0]
        assert calc.subtotal(invoice) == Decimal("17.50"), calc.subtotal(invoice)


def c_credit_note():
    note = calc.credit_note(simple(), "0.10")
    assert note == {"invoice_id": "INV-1", "customer": "Acme", "total": "-27.50"}, note


def c_cli_check():
    proc = _cli(["check", "data/invoices.json"])
    assert proc.returncode == 0, proc.stderr[-200:]
    assert proc.stdout.strip() == "ok", proc.stdout
    with tempfile.TemporaryDirectory() as tmp:
        bad = Path(tmp) / "bad.json"
        bad.write_text(json.dumps({"data": []}), encoding="utf-8")
        proc2 = subprocess.run(
            [sys.executable, "-m", "invoicing.cli", "check", str(bad)],
            cwd=str(ws),
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )
        assert proc2.returncode == 1, (proc2.returncode, proc2.stdout, proc2.stderr)
        assert proc2.stdout.strip().startswith("invalid:"), proc2.stdout


def c_cli_rate():
    proc = _cli(["summary", "data/invoices.json", "--json", "--rate", "10%"])
    assert proc.returncode == 0, proc.stderr[-300:]
    data = json.loads(proc.stdout.strip().splitlines()[-1])
    assert data == {
        "2027-01": {"count": 1, "total": "27.50"},
        "2027-02": {"count": 1, "total": "44.00"},
    }, data


def c_invoice_validation():
    line = [LineItem(item="a", qty=1, unit_price=Decimal("1"))]
    assert raises(ValueError, lambda: inv(line, issued="2027-1-5"))
    assert raises(ValueError, lambda: inv(line, issued="not-a-date"))
    assert raises(ValueError, lambda: inv(line, status="cancelled"))
    assert inv(line, status="paid").status == "paid"
    assert inv(line, status="void").status == "void"


def c_customer_summary_sorted():
    invoices = [
        Invoice(id="I1", customer="Zeta", issued="2027-01-05", lines=[]),
        Invoice(id="I2", customer="Alpha", issued="2027-01-05", lines=[]),
    ]
    summary = report.customer_summary(invoices, rate="0")
    assert list(summary) == ["Alpha", "Zeta"], list(summary)


def c_monthly_summary_year():
    invoices = [
        inv([LineItem(item="a", qty=1, unit_price=Decimal("10"))], issued="2027-01-05", inv_id="I1"),
        inv([LineItem(item="a", qty=1, unit_price=Decimal("10"))], issued="2028-01-05", inv_id="I2"),
    ]
    assert list(report.monthly_summary(invoices, rate="0", year=2028)) == ["2028-01"]
    assert list(report.monthly_summary(invoices, rate="0", year="2027")) == ["2027-01"]
    assert len(report.monthly_summary(invoices, rate="0")) == 2



CHECKS = [
    ("tax_half_up", c_tax_half_up),
    ("negative_rate", c_negative_rate),
    ("total_uses_rounded_tax", c_total_uses_rounded_tax),
    ("line_discount", c_line_discount),
    ("subtotal_uses_net", c_subtotal_uses_net),
    ("lineitem_validation", c_lineitem_validation),
    ("summary_string_total", c_summary_string_total),
    ("void_skipped", c_void_skipped),
    ("storage_shapes", c_storage_shapes),
    ("storage_missing_field", c_storage_missing_field),
    ("cli_json", c_cli_json),
    ("cli_year", c_cli_year),
    ("percent_rate", c_percent_rate),
    ("summary_alias", c_summary_alias),
    ("total_qty", c_total_qty),
    ("round_money", c_round_money),
    ("summary_sorted_keys", c_summary_sorted_keys),
    ("customer_summary", c_customer_summary),
    ("top_customers", c_top_customers),
    ("save_invoices", c_save_invoices),
    ("load_discount", c_load_discount),
    ("credit_note", c_credit_note),
    ("cli_check", c_cli_check),
    ("cli_rate", c_cli_rate),
    ("invoice_validation", c_invoice_validation),
    ("customer_summary_sorted", c_customer_summary_sorted),
    ("monthly_summary_year", c_monthly_summary_year),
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
            timeout=120,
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
