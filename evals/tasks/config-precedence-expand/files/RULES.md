# Effective config
Precedence per key: environment (`env.txt`, empty values are ignored) > `config.yaml` > `defaults.json`.
- Keys: host, port, debug, retention_days, api_url, timeout (all present in output).
- Type coercion by the default's type: booleans true/1/yes -> true, false/0/no -> false (case-insensitive); integers parsed with int().
- String values support `${VAR}` expansion using the merged key/value namespace (env.txt values win; e.g. API_HOST/API_PORT are only in env.txt). Unresolved `${NAME}` stays literal (no error).
- YAML `port: 8000` is overridden by env PORT=9100; env DEBUG=yes overrides yaml false; empty env TIMEOUT is ignored.
- Write the JSON object to `answer.txt`.
