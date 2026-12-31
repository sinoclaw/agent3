# Daily buckets (Asia/Shanghai)
- Timestamps carry mixed offsets/Z; convert each to Asia/Shanghai (UTC+8) and group by local calendar date (YYYY-MM-DD).
- Each bucket: {"count": number of events, "errors": number with status == "error"}.
- Output JSON mapping sorted date -> bucket to `answer.txt`.
