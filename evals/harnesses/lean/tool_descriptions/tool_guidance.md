# Tool guidance

- `read_file`: batch several calls in one message; read the task's files, nothing else.
- `write_file`: new or fully rewritten files. `edit_file`: minimal `old_string` → `new_string`
  for a local change (cheaper than rewriting the file).
- `execute`: shell. Prefer `python3 - <<'EOF' … EOF` for throwaway checks; `ls`/`grep`/`python3 -m`
  all work here.
- `execute_code`: a Python kernel that does not import workspace modules reliably — use
  `execute` for anything that has to touch the files you wrote.
