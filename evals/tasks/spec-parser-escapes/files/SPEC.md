# parse_record(text)
Parse one record line into a dict of string values.
- Empty/whitespace-only text returns `{}`.
- Fields are separated by `;` that are NOT inside double quotes.
- Each field is `key=value` split on the first `=`; key is stripped; empty key, missing `=`, or empty unquoted value is `ValueError("malformed field")`.
- Duplicate key (after stripping) -> `ValueError("duplicate key: <key>")`.
- If the stripped value starts with `"`: it must end with an unescaped `"`, otherwise `ValueError("unterminated quote")`. Quoted values decode `\"` -> `"`, `\\` -> `\`, `\;` -> `;`; other backslash sequences are kept literally.
- Unquoted values are stripped as-is (may contain `=` and internal spaces).
