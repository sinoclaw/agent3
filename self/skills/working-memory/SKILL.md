---
name: working-memory
description: Use world_* (per-session typed working state) for the current task; use memory_* (Hindsight) for durable facts.
---
# Working state vs long-term memory

Two different stores — do not mix them up:

| | `world_*` tools (this skill) | `memory_recall` / `memory_save` (Hindsight) |
|---|---|---|
| holds | this session's derived working state: task entities, constraints, decisions, options, relations | durable facts about the user, past work, preferences, lessons |
| lifetime | session (the session workspace file `.agent3/world.json`) — safe to discard | long-term, cross-session (vector search + rerank) |
| lost if dropped | nothing durable | — never drop |

## How to use `world_*`

- `world_upsert(name, kind, attrs)` — create/replace an entity: `name` is its id, `kind` is a tag
  (e.g. `task`, `constraint`, `option`, `file`), `attrs` is a JSON object (kept ≤ 2000 chars).
- `world_relate(source, predicate, target)` — directed edge between two existing entities; `predicate`
  must be an identifier-like word (`depends_on`, `blocks`, `owns`, `chosen_over`, …).
- `world_read(kind="", name="", predicate="")` — filtered dump of entities + relations.
- `world_clear()` — wipe the session working state (Hindsight untouched).

A compact one-block rendering of the current state is also injected into your system prompt under
`## Session working state (world graph)` (capped at ~400 chars; set `AGENT3_WORLD_CONTEXT=0` to disable).
So you can see what is already recorded without calling a tool — call `world_read` only when you need the
full details (attrs/relations filtered), and `world_upsert`/`world_relate` to change it.

Use it when a multi-step task develops structured state that is easy to contradict later:
constraints from the user, chosen options vs rejected ones, task dependencies (pair it with
`cognition_plan_tasks`), entities and how they relate. Write the state down **after** you learn it,
read it back before acting on an old decision.

## Rules

- **Never** store user preferences or long-term facts here — those go to `memory_save`.
- If you wonder whether something about the user/history is already known: `memory_recall`, not `world_read`.
- Keep it small: only facts you will actually reuse in this session.
- Never write secrets/tokens into `world_upsert` attrs.
- Call `world_upsert` / `world_relate` normally (even several in one step — they are serialized and safe).
  Do **not** hand-edit `.agent3/world.json` with file tools and do not re-verify a successful tool result by
  reading the source code; trust the `{"ok": true, ...}` reply.
