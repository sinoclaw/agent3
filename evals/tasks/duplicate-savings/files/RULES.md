# Dedup savings
- Consider only entries with `type == "file"` and `size > 0` (ignore dirs, symlinks, zero-byte files).
- Group by `sha256`; a duplicate group has >= 2 entries; keeping one copy saves `size * (count - 1)` per group.
- Output JSON {"savings_bytes": int, "duplicate_groups": int, "largest_group": int (max count, 0 if none)} to `answer.txt`.
