# SPEC — `parse_duration`

`duration.py` must expose `parse_duration(text: str) -> int`, returning the total number of
whole seconds described by `text`.

## Grammar

- A duration is **one or more components** `<number><unit>`.
- `<number>` is a non-negative decimal literal: ASCII digits with an optional single `.`
  that must have at least one digit on **both** sides (`"1"`, `"1.5"`, `"0.25"`). No sign,
  no exponent, no underscores, no thousands separators.
- `<unit>` is one of `w`, `d`, `h`, `m`, `s`, `ms` — case-insensitive (`"2H"` is hours).
  There must be **no space** between a number and its unit.
- Components may appear in **any order** and may be separated by any number of ASCII
  spaces; leading and trailing spaces are ignored.
- A component whose number is **fractional** (contains `.`) may only be the **last**
  component of the string. A fractional component followed by another component is an
  error (`"1.5h30m"` is invalid, `"1h1.5m"` is valid).
- The same unit may be repeated; all components are summed (`"1h1h"` is 7200).
- Multipliers in seconds: `w`=604800, `d`=86400, `h`=3600, `m`=60, `s`=1, `ms`=0.001.
- The sum must be an **exact whole number of seconds** and must be >= 0; otherwise
  `ValueError`. (`"2s500ms"` is an error; `"4s1000ms"` is 5; `"1s500ms500ms"` is 2.)
- The returned value is an `int` (never `float`, `Decimal` or `bool`).

## Errors

Anything that does not match the grammar above must raise `ValueError`. In particular:
an empty or blank string, `"90"` (no unit), `"h"` (no number), `"-5s"`, `"+5s"`, `"1x"`,
`"1 h"` (space between number and unit), `"1.2.3s"`, `".5h"`, `"1.h"`, `"1h,30m"`,
`"1e3s"`, `"1.5h30m"`. Never let a `TypeError`, `IndexError`, `KeyError` or `AttributeError`
escape for any string input.

## Example

```python
parse_duration("1h30m")      # 5400
parse_duration(" 2D ")       # 172800
parse_duration("1h 0.5m")    # 3630
parse_duration("0s")         # 0
parse_duration("1.5h30m")    # ValueError
```
