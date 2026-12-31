# Duplicate resolution
- Ignore rows with `valid` != 1.
- For each `id`, keep the row with the latest ISO-8601 UTC `updated_at`.
- Timestamp tie: higher `source` priority wins: manual > sync > import.
- Still tied (same ts & source): keep the row that appears later in the file.
- Output JSON mapping id -> value for all kept rows, two decimals strings as in the source (e.g. "10.00"), keys sorted.
