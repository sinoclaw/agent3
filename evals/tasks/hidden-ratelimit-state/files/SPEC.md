# SPEC — `Limiter` (token bucket)

`ratelimit.py` must expose `class Limiter`. The class has **no wall clock**: every method
takes the current time `now` (a float, in seconds) explicitly.

## `Limiter(capacity, refill_per_second, start=0.0)`

- `capacity` must be `> 0`, `refill_per_second` must be `>= 0`; otherwise raise `ValueError`.
- The bucket **starts full** at time `start`: the level at `start` is exactly `capacity`.
- Attributes `capacity`, `refill_per_second` and `start` stay readable.

## `tokens(now) -> float`

- A **pure query**: it must not change any state. Calling it twice with the same `now`
  returns the same value, and calling it must never change what a later `allow()` returns.
- Returns the level at `now`:
  `min(capacity, level_at_last_change + (now - last_change) * refill_per_second)`.
- If `now < last_change` (time going backwards) raise `ValueError`.

## `allow(now, cost=1.0) -> bool`

1. `cost <= 0` → raise `ValueError` and leave all state unchanged.
2. `now < last_change` → raise `ValueError` and leave all state unchanged.
3. Refill the level up to `now` (never above `capacity`) and set `last_change = now`.
   This happens even when the call is going to be refused.
4. If `cost > capacity` → return `False` (such a request can never be allowed).
5. If `level >= cost`: subtract `cost` from the level and return `True`.
   Otherwise return `False` (the level keeps the refill from step 3).
6. After any successful call `0 <= level <= capacity`.

## Example

```python
lim = Limiter(capacity=2, refill_per_second=0.5)
lim.allow(0)        # True  → level 1.0
lim.tokens(1)       # 1.5   (does not consume)
lim.allow(1)        # True  → level 0.5
lim.allow(1.9)      # False (0.5 + 0.45 = 0.95 < 1)
lim.allow(100)      # True  → everything above capacity is clamped: level 1.0
lim.tokens(99)      # ValueError (time went backwards)
```
