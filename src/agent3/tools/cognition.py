"""Deterministic cognition tools (``polycog-cognition``) for agent³.

The model is good at deciding *what* to do but weak at guaranteeing order under
constraints — and it pays tokens to guess.  These tools hand two narrow,
verifiable problems to the symbolic layer (`cognition.SearchPlanner`, A*/UCS/BFS/DFS):

* ``cognition_plan_tasks``  — dependency-ordered task plan (uniform-cost over done-sets),
  returns ``{found: true, cost, plan: [ids]}`` or ``{found: false, reason, errors}`` on cycles.
* ``cognition_graph_search`` — shortest/any path in an explicit weighted graph.

Both are pure computation: no network, no files, no LLM calls, deterministic.
If the optional ``cognition`` package is not installed the tool group is skipped
with a warning — the agent keeps working with its normal tool set.
"""

from __future__ import annotations

import json
import logging
from typing import Any

log = logging.getLogger("agent3.cognition")

DEFAULT_MAX_STEPS = 2000


def _as_tasks(tasks: Any) -> list[dict[str, Any]]:
    if isinstance(tasks, str):
        tasks = json.loads(tasks)
    if not isinstance(tasks, list):
        raise ValueError("tasks must be a list of {id, deps} objects")
    return tasks


def plan_tasks(tasks: Any, max_steps: int = DEFAULT_MAX_STEPS) -> dict[str, Any]:
    """Dependency-ordered plan for ``tasks=[{id, deps:[ids]}]`` using cognition.SearchPlanner."""
    from cognition import PriorityQueue, SearchPlanner

    raw = _as_tasks(tasks)
    ids: list[str] = []
    deps: dict[str, set[str]] = {}
    for t in raw:
        if not isinstance(t, dict) or "id" not in t:
            raise ValueError("each task needs an 'id'")
        tid = str(t["id"])
        if tid in deps:
            raise ValueError(f"duplicate task id: {tid}")
        ids.append(tid)
        raw_deps = t.get("deps") or []
        if isinstance(raw_deps, str):
            raw_deps = [raw_deps]
        deps[tid] = {str(d) for d in raw_deps}
    for tid, ds in deps.items():
        missing = ds - set(deps)
        if missing:
            raise ValueError(f"task {tid} depends on unknown task(s): {sorted(missing)}")
        if tid in ds:
            raise ValueError(f"task {tid} depends on itself")
    all_done = frozenset(ids)
    init = frozenset()

    def successors(state: frozenset[str]):
        for tid in ids:
            if tid in state:
                continue
            if deps[tid] <= state:
                yield (state | {tid}, tid, 1)

    planner = SearchPlanner(init, lambda s: s == all_done, successors, lambda: PriorityQueue()).run(
        max_steps=max_steps
    )
    if planner.still_searching:
        return {"found": False, "reason": f"step budget exhausted ({max_steps})", "plan": []}
    if not planner.plan_found:
        return {
            "found": False,
            "reason": "no plan (dependency cycle or unsatisfiable)",
            "plan": [],
            "tasks": ids,
        }
    return {"found": True, "cost": planner.plan_cost, "plan": list(planner.plan)}


def graph_search(
    edges: Any,
    start: Any,
    goal: Any,
    strategy: str = "ucs",
    heuristic: dict[str, float] | None = None,
    max_steps: int = DEFAULT_MAX_STEPS,
) -> dict[str, Any]:
    """Shortest/any path over an explicit weighted graph ``edges=[[u,v,cost?], ...]``."""
    from cognition import PriorityQueue, Queue, SearchPlanner, Stack

    if isinstance(edges, str):
        edges = json.loads(edges)
    if not isinstance(edges, list):
        raise ValueError("edges must be a list of [from, to, cost?]")
    adj: dict[Any, list[tuple[Any, float]]] = {}
    for e in edges:
        if not isinstance(e, (list, tuple)) or len(e) < 2:
            raise ValueError("each edge must be [from, to, cost?]")
        u, v = e[0], e[1]
        cost = float(e[2]) if len(e) > 2 else 1.0
        adj.setdefault(u, []).append((v, cost))
    if start not in adj and start != goal:
        raise ValueError(f"unknown start node: {start!r}")
    strategy = str(strategy or "ucs").lower()
    if strategy == "astar" and not heuristic:
        raise ValueError("strategy=astar requires a heuristic map")

    def successors(state: Any):
        for v, cost in adj.get(state, []):
            yield (v, v, cost)

    def frontier():
        if strategy == "bfs":
            return Queue()
        if strategy == "dfs":
            return Stack()
        if strategy == "astar":
            h = {str(k): float(v) for k, v in (heuristic or {}).items()}
            return PriorityQueue(lambda s: h.get(str(s), 0.0))
        if strategy != "ucs":
            raise ValueError(f"unknown strategy: {strategy!r} (ucs|astar|bfs|dfs)")
        return PriorityQueue()

    planner = SearchPlanner(start, lambda s: s == goal, successors, frontier).run(max_steps=max_steps)
    if planner.still_searching:
        return {"found": False, "reason": f"step budget exhausted ({max_steps})", "plan": []}
    if not planner.plan_found:
        return {"found": False, "reason": "goal unreachable", "plan": []}
    return {"found": True, "cost": planner.plan_cost, "plan": list(planner.plan)}


def make_cognition_tools() -> list[Any]:
    """LangChain tools ``cognition_plan_tasks`` / ``cognition_graph_search`` ([] if not installed)."""
    try:
        import cognition  # noqa: F401
    except Exception as exc:  # noqa: BLE001  (optional dependency — degrade, never break the agent)
        log.warning("cognition tools unavailable: %s", exc)
        return []
    from langchain_core.tools import tool

    @tool
    def cognition_plan_tasks(tasks: list[dict[str, Any]], max_steps: int = DEFAULT_MAX_STEPS) -> str:
        """Deterministically order tasks by dependencies (returns {found, cost, plan:[ids]}).

        Use before multi-step work whose order/constraints matter (deps, prerequisites,
        checklists with ordering).  Returns found=false with a reason when the dependency
        graph contains a cycle or the step budget is exhausted.  Pure computation, no cost.
        """
        try:
            out = plan_tasks(tasks, max_steps=int(max_steps))
        except Exception as exc:  # noqa: BLE001
            out = {"found": False, "error": str(exc)}
        return json.dumps(out, ensure_ascii=False)

    @tool
    def cognition_graph_search(
        edges: list[list[Any]],
        start: str,
        goal: str,
        strategy: str = "ucs",
        heuristic: dict[str, float] | None = None,
        max_steps: int = DEFAULT_MAX_STEPS,
    ) -> str:
        """Shortest/any path in an explicit weighted graph (ucs|astar|bfs|dfs).

        edges=[[from, to, cost?], ...]; heuristic={node: estimated remaining cost} is
        required for astar.  Returns {found, cost, plan:[nodes]} or found=false + reason.
        """
        try:
            out = graph_search(edges, start, goal, strategy, heuristic, max_steps=int(max_steps))
        except Exception as exc:  # noqa: BLE001
            out = {"found": False, "error": str(exc)}
        return json.dumps(out, ensure_ascii=False)

    return [cognition_plan_tasks, cognition_graph_search]
