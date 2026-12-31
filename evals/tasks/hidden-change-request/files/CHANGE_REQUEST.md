# Change request — `invoicing` package

Apply **all twenty-seven** requirements. Existing public names must keep working unless a
requirement says otherwise, and `tests/test_invoicing.py` must still pass.

1. `calc.tax_amount` must round **half-up** to 2 decimals (it currently uses Python's
   banker's rounding).
2. `calc.tax_amount` must raise `ValueError` for a negative rate.
3. `calc.total(invoice, rate)` must be exactly `subtotal + tax_amount` — i.e. it must add the
   **already rounded** tax, not recompute the total from a single multiplication.
4. `models.LineItem` gains an optional `discount` field (`Decimal`, default `0`) and
   `LineItem.net()` returns `qty * unit_price - discount`.
5. `calc.subtotal` must add up `line.net()` for every line.
6. `LineItem` must validate in `__post_init__`: `qty` must be an `int` greater than 0;
   `discount` must be `>= 0`; `discount` must not exceed `qty * unit_price`. Violations raise
   `ValueError` (with the message naming the offending field).
7. `report.monthly_summary` must return `{"count": int, "total": str}` per month, where
   `total` is a string with **exactly two decimals** (e.g. `"0.17"`).
8. `report.monthly_summary` must skip invoices whose `status == "void"`.
9. `storage.load_invoices` must accept a JSON file that is either a bare list of invoices or
   an object `{"invoices": [...]}`; any other shape raises `ValueError`.
10. `storage.load_invoices` must raise `ValueError` (not `KeyError`) when a required field
    (`id`, `customer`, `issued`, or a line's `item` / `qty` / `unit_price`) is missing.
11. `python -m invoicing.cli summary <path> --json` must print the summary as JSON with sorted
    keys and exit 0; without `--json` the existing text output stays unchanged.
12. `python -m invoicing.cli summary <path> --year 2027` must only include invoices issued in
    that year (works together with `--json`).
13. A rate may be given as a percentage string such as `"7%"`, meaning `0.07`; this must work
    in `tax_amount`, `total` and `monthly_summary`.
14. `report.summary` must be an alias for `report.monthly_summary`.
15. `models.Invoice` gains a read-only property `total_qty` = sum of the qty of its lines.
16. Add `calc.round_money(value) -> Decimal` (2 decimals, half-up) and use it for every
    money result in `calc` and `report`.
17. `report.monthly_summary` must return its months in ascending key order.
18. Add `report.customer_summary(invoices, rate="0.07")` -> `{customer: {"count": int, "total": str}}`
    using the same formatting rules and void skipping as `monthly_summary`.
19. Add `report.top_customers(invoices, rate="0.07", n=3)` -> list of `(customer, Decimal total)`
    sorted by total descending, ties broken by customer name ascending, at most `n` entries.
20. Add `storage.save_invoices(path, invoices)`: write `{"invoices": [...]}` JSON with 2-space
    indent **atomically** (temp file in the same directory + `os.replace`). The output must load
    back through `load_invoices` with the same ids and line quantities.
21. `storage.load_invoices` must pass through an optional line `discount` (default `0`).
22. Add `calc.credit_note(invoice, rate)` -> `{"invoice_id": str, "customer": str, "total": str}`
    where `total` is the negative of `total(invoice, rate)` formatted with two decimals.
23. New CLI subcommand `check <path>`: print `ok` and exit 0 when the file loads cleanly; print
    `invalid: <message>` and exit 1 when loading raises `ValueError`.
24. `cli summary` accepts `--rate <rate>` (e.g. `--rate 10%`) to override the default rate.
25. `Invoice` must validate that `issued` is an ISO `YYYY-MM-DD` date and that `status` is one of
    `open`, `paid`, `void`; otherwise raise `ValueError`.
26. `report.customer_summary` (requirement 18) must be ordered by customer name ascending.
27. `report.monthly_summary(invoices, rate="0.07", year=None)` must accept an optional `year`
    (`2027` or `"2027"`); when given, only invoices issued in that year are included.
