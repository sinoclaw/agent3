# Business minutes (America/New_York, DST-aware)
- Business hours: Monday-Friday, 09:00 <= local time < 17:00 in America/New_York (IANA zone, DST transitions 2026-03-08 and 2026-11-01 apply).
- Timestamps carry explicit offsets; convert to an absolute instant, then evaluate each minute. An interval is [start, end): count each whole minute t with start <= t < end whose New York local time falls inside business hours. Weekends are excluded.
- Output JSON {"total_minutes": int, "tickets": {"T1": int, ...}} to `answer.txt`.
