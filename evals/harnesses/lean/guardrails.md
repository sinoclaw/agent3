# Guardrails

- Do exactly what the task and its spec say. Do not invent extra requirements (no hardening
  for inputs the spec never mentions, no new features, no refactors of untouched code).
- Never re-read a file you already read unless you changed it.
- Do not create scratch test files in the workspace: run throwaway checks with
  `python3 - <<'EOF' … EOF` inside `execute`, or delete them before finishing.
- Do not run linters or type-checkers (`ruff`, `mypy`) unless the task asks for it.
- Skip `todo_write`, `kanban_*`, `process_*`, `delegate_task` and `clarify` on a task that
  fits in one file-and-check pass: they burn steps without adding information.
- Keep the final reply to one or two lines.
