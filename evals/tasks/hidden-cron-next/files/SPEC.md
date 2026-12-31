# SPEC — cron `next_run`

`cronnext.py` must expose:

```python
def next_run(expr: str, after: datetime) -> datetime
def next_runs(expr: str, after: datetime, n: int) -> list[datetime]
```

## Expression

`expr` is either a 5-field cron expression `minute hour day-of-month month day-of-week`
(whitespace separated, surrounding whitespace ignored) or one of the macros
(case-insensitive):

| macro | meaning |
|---|---|
| `@yearly`, `@annually` | `0 0 1 1 *` |
| `@monthly` | `0 0 1 * *` |
| `@weekly` | `0 0 * * 0` |
| `@daily`, `@midnight` | `0 0 * * *` |
| `@hourly` | `0 * * * *` |

Anything else that starts with `@` (e.g. `@reboot`) is invalid.

### Field syntax

A field is a comma-separated list of items; each item is one of:

- `*` — every value of the field;
- `*/n` — every `n`-th value starting at the field minimum;
- `a` — a single value;
- `a-b` — the inclusive range `a <= b` (**wrap-around ranges such as `22-2` are invalid**);
- `a-b/n` — every `n`-th value inside that range (`a`, `a+n`, …).

`a/n` (a step without `*` or a range) is **invalid**, as is `n < 1`.
Values must stay in the field bounds: minute 0–59, hour 0–23, day-of-month 1–31, month 1–12,
day-of-week 0–7. Month and day-of-week accept `JAN`–`DEC` / `SUN`–`SAT` (case-insensitive)
in place of numbers. Day-of-week `0` and `7` both mean Sunday; weekdays are
Sunday=0, Monday=1, … Saturday=6.

Anything that does not match the above (wrong field count, out-of-range value, unknown name,
empty field, unknown macro, empty expression) raises `ValueError`.

### Which days match

- Both `day-of-month` and `day-of-week` are exactly `*` → every day.
- Only one of them is exactly `*` → the day must match the other field.
- **Both fields are restricted** (i.e. neither is exactly `*`, and `*/2` or `1-31` count as
  restricted) → the day matches when **either** field matches (Vixie-cron semantics).

## Search

- `next_run(expr, after)` returns the earliest matching `datetime` **strictly later than**
  `after` (seconds and microseconds of `after` do not matter except that the result is always
  greater than `after`: `next_run("0 0 * * *", datetime(2027, 1, 1, 0, 0))` is
  `datetime(2027, 1, 2, 0, 0)`).
- All datetimes are naive (no time zones); the result is naive too.
- If no matching time exists within **5 years** after `after`, raise `ValueError`
  (for example `"0 0 31 2 *"`).
- `next_runs(expr, after, n)` returns the first `n` matches in ascending order; `n < 1`
  raises `ValueError`.
