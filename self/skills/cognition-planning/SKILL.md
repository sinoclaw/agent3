---
name: cognition-planning
description: Use deterministic planners (cognition_plan_tasks / cognition_graph_search) for ordered multi-step work and explicit graphs.
---
# Deterministic planning with cognition

The `cognition_*` tools are pure computation (no network, no files, no model cost, same input → same output).

## When to use `cognition_plan_tasks`

Use it **before** starting any multi-step job whose order or prerequisites matter: migrations, deployments,
multi-file refactors, checklists with dependencies, "do X then Y then Z" plans.

Input: `tasks = [{"id": "A", "deps": []}, {"id": "B", "deps": ["A"]}, ...]` — ids are short strings, `deps` lists ids.
Output: `{"found": true, "cost": 4, "plan": ["A", "B", "C", "D"]}` or
`{"found": false, "reason": "no plan (dependency cycle or unsatisfiable)", ...}`.

- If `found=false` with a cycle: ask/report the conflicting dependency instead of guessing an order.
- Do **not** use it for one-step actions or trivially linear lists (the plan is obvious — just do it).
- After getting `plan`, write it to `todo_write` so it survives a context squeeze; execute in that order.

## When to use `cognition_graph_search`

Only when you have an explicit weighted graph to optimise over (routes, options with costs):
`edges=[[u, v, cost?], ...]`, `start`, `goal`, `strategy` = `ucs` (default) | `astar` (needs `heuristic`) | `bfs` | `dfs`.
It returns `{found, cost, plan:[nodes]}`.

## What it is not

- Not a planner for arbitrary real-world state spaces: you must supply the tasks/deps or edges yourself.
- Not a substitute for reading code/logs: the plan is only as good as the list you give it.
