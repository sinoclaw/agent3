---
name: staged-workflow
description: Use workflow_* for multi-stage procedures where skipping a stage would be wrong; transitions are enforced deterministically.
---
# Deterministic staged workflows

`workflow_*` tools run a small state machine (`cognition.DecisionProcess`) stored in
`.agent3/workflow.json` for this session. It is **session working state**, not long-term memory.

## When to use it

Use it for a procedure with **stages that must not be skipped** (deploy: precheck → backup → apply →
verify → done; migrations; a multi-step review). It gives you:

- an explicit stage list + allowed next stages (`workflow_define`)
- deterministic rejection of illegal jumps (`workflow_advance` returns an error + `allowed next`,
  and keeps the state unchanged)
- a `done` flag and a short history you can audit

The current stage is also shown in your system prompt under `## Session working state (world graph)`
as `workflow '<name>': stage '<id>' (next: ...)`.

## Usage

1. `workflow_define(name, stages=[{"id": "precheck", "desc": "..."}, {"id": "apply"}, {"id": "verify"}])`
   Omit `next` for a linear flow; or give `next: ["apply"]` / `next: ["verify", "rollback"]` to branch.
2. Do the work of the current stage.
3. `workflow_advance(to="apply", note="what was done")` — only declared next stages are accepted.
   If you get an error, follow its `allowed next` list instead of skipping.
4. `workflow_status()` to re-read the stage, next options, and history.
5. Defining a new workflow replaces the old one; only one active workflow per session.

## When NOT to use it

- One-step work or an obviously linear checklist (use `todo_write`).
- Open-ended exploration where the stages are unknown up front.
- Never use it to store durable user facts/preferences (use `memory_save` / Hindsight).
