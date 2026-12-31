# Access log window
- Lines: `<iso8601 timestamp> <method> <path> <status> <client_ip>`. Timestamps carry mixed offsets — convert to UTC.
- Window is start inclusive, end exclusive: [2026-03-01T00:00:00Z, 2026-03-01T01:00:00Z).
- Compute for lines inside the window: requests (count), count_5xx (status 500-599), unique_clients, top_path (highest count; ties broken by lexicographically smallest path), top_path_count.
- Write a single JSON object with exactly those keys to `answer.txt`.
