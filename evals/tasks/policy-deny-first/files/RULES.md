# Decision semantics
For each non-empty command line, in this order:
1. if any `deny_patterns` regex matches -> `deny`
2. elif any `ask_patterns` regex matches -> `ask`
3. elif the line equals an `allow_prefixes` entry or starts with that entry followed by a space -> `allow`
4. else -> `ask`
Write one line per command to `answer.txt`: `<1-based index>:<decision>` (e.g. `1:allow`).
