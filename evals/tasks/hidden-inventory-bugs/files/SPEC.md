# SPEC — batch inventory

`inventory.py` keeps stock as a list of **lots**:

```python
{"id": str, "sku": str, "qty": int, "expiry": "YYYY-MM-DD" | None}
```

`expiry=None` means the lot never expires.

## `apply_movements(lots, movements, applied_ids=()) -> (lots, applied_ids)`

Applies `movements` **in order** and returns the new lot list together with the set of applied
movement ids. `lots` and `applied_ids` passed in must not be mutated.

A movement is `{"id": str, "sku": str, "qty": int, "date": "YYYY-MM-DD", "expiry": str | None}`.

1. **Idempotency** — a movement whose `id` is already in `applied_ids` must be skipped
   completely (no receipt, no issue, no error). Every applied movement's `id` is added to the
   returned set.
2. `qty > 0` — a receipt: append a new lot with `id = movement id`, that sku, that qty and the
   movement's `expiry`.
3. `qty < 0` — an issue of `-qty` units, consumed from the sku's lots in **FEFO** order:
   earliest `expiry` first, ties broken by lot `id` **ascending**, and lots with
   `expiry=None` come **last**.
4. **Expiry boundary** — a lot is expired, and therefore not consumable, only when its expiry
   is *before* the movement's `date`. A lot whose `expiry` equals `date` is still usable.
   Expired lots stay in the list untouched.
5. **Never over-consume** — if the consumable quantity is less than the issue size, raise
   `InsufficientStock` and leave the lot list unchanged. Consume as much as possible from a
   lot before moving to the next one (partial consumption is allowed).
6. **Empty lots are dropped** — after an issue, any lot whose qty reached 0 is removed.
7. `qty == 0` — raise `ValueError`.

## `stock_value(lots, prices) -> Decimal`

`prices` maps sku → unit price (`str` or `Decimal`). Return the total value
`sum(qty * price)` as a `Decimal` **quantized to 2 decimals, rounded half-up**
(`0.125` → `0.13`). Rounding happens **once**, on the final total — not per lot.

## `expiring_by(lots, day) -> list[str]`

Ids of the lots whose `expiry` is **on or before** `day` (lots with `expiry=None` never
expire and are never returned), sorted by `(expiry, id)`.
