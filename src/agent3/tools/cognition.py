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
# cognition's decision-process logger is chatty at INFO (dozens of phase lines per search);
# silence it unless something actually goes wrong.
logging.getLogger("cognition").setLevel(logging.WARNING)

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

    planner = SearchPlanner(start, lambda s: s == goal, successors, frontier).run(
        max_steps=max_steps
    )
    if planner.still_searching:
        return {"found": False, "reason": f"step budget exhausted ({max_steps})", "plan": []}
    if not planner.plan_found:
        return {"found": False, "reason": "goal unreachable", "plan": []}
    return {"found": True, "cost": planner.plan_cost, "plan": list(planner.plan)}


_JSON_TYPES: dict[str, type] = {
    "string": str,
    "integer": int,
    "number": float,
    "boolean": bool,
    "array": list,
    "object": dict,
}


def _model_from_schema(name: str, schema: Any) -> type:
    """Build a pydantic model from a (subset of) JSON-schema object description."""

    from pydantic import Field, create_model

    if not isinstance(schema, dict) or schema.get("type") not in (None, "object"):
        raise ValueError("schema must be a JSON-schema object")
    props = schema.get("properties") or {}
    if not isinstance(props, dict) or not props:
        raise ValueError("schema.properties must be a non-empty object")
    required = set(schema.get("required") or [])
    fields: dict[str, tuple[Any, Any]] = {}
    for key, prop in props.items():
        prop = prop if isinstance(prop, dict) else {"type": "string"}
        ptype = prop.get("type") or "string"
        if ptype == "object" and isinstance(prop.get("properties"), dict):
            sub = _model_from_schema(f"{name}_{key}", prop)
            ftype: Any = sub
        elif ptype == "array":
            items = prop.get("items") if isinstance(prop.get("items"), dict) else None
            if (
                items
                and items.get("type") == "object"
                and isinstance(items.get("properties"), dict)
            ):
                ftype = list[_model_from_schema(f"{name}_{key}_item", items)]  # type: ignore[valid-type]
            else:
                ftype = list
        else:
            ftype = _JSON_TYPES.get(ptype, str)
        default = ... if key in required else None
        fields[str(key)] = (
            ftype,
            Field(default=default, description=str(prop.get("description") or "")),
        )
    return create_model(name, **fields)


def _pydantic_ai_model(model: str | None = None) -> Any:
    """Build a pydantic-ai OpenAI-compatible chat model from agent³'s credentials."""
    from pydantic_ai.models.openai import OpenAIChatModel
    from pydantic_ai.providers.openai import OpenAIProvider

    from ..core import llm as core_llm

    creds = core_llm.resolve_credentials()
    provider = OpenAIProvider(base_url=creds.base_url, api_key=creds.api_key)
    return OpenAIChatModel(model or core_llm.default_model(), provider=provider)


def classify(
    text: str,
    labels: list[str],
    task_desc: str = "",
    num_trials: int = 3,
    llm: Any = None,
) -> dict[str, Any]:
    """Pick the best-fitting label for ``text`` via cognition.EnumClassifier (majority over trials)."""
    from enum import Enum

    from cognition import EnumClassifier

    cleaned = [str(x).strip() for x in (labels or []) if str(x).strip()]
    if not cleaned:
        raise ValueError("labels must be a non-empty list of strings")
    if len(set(cleaned)) != len(cleaned):
        raise ValueError("labels must be unique")
    label_enum = Enum("Label", {f"L{i}": value for i, value in enumerate(cleaned)})
    picker = EnumClassifier(label_enum, task_desc or None)
    choice, conf = picker(
        str(text), llm or _pydantic_ai_model(), num_trials=max(1, int(num_trials))
    )
    try:
        confidence = round(float(conf), 3)
    except (TypeError, ValueError):
        confidence = 0.0
    return {"label": choice.value if choice is not None else None, "confidence": confidence}


def extract(text: str, schema: Any, task_desc: str = "", llm: Any = None) -> dict[str, Any]:
    """Extract a JSON-schema-described object from ``text`` via cognition.ModelPopulator."""
    from cognition import ModelPopulator

    if isinstance(schema, str):
        schema = json.loads(schema)
    model_type = _model_from_schema("Extracted", schema)
    populator = ModelPopulator(model_type, task_desc or None)
    out = populator(str(text), llm or _pydantic_ai_model())
    return out.model_dump()


def make_cognition_tools() -> list[Any]:
    """LangChain tools ``cognition_plan_tasks`` / ``cognition_graph_search`` ([] if not installed)."""
    try:
        import cognition  # noqa: F401
    except Exception as exc:  # noqa: BLE001  (optional dependency — degrade, never break the agent)
        log.warning("cognition tools unavailable: %s", exc)
        return []
    from langchain_core.tools import tool

    @tool
    def cognition_plan_tasks(
        tasks: list[dict[str, Any]], max_steps: int = DEFAULT_MAX_STEPS
    ) -> str:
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

    @tool
    def cognition_classify(
        text: str, labels: list[str], task_desc: str = "", num_trials: int = 3
    ) -> str:
        """Classify a short text into one of the given labels (majority vote + confidence).

        Calls a small helper model `num_trials` times and returns {"label": str|null, "confidence": 0..1}.
        Use for intent/routing decisions where a wrong guess is cheap; do NOT use for open-ended answers.
        Costs one model call per trial.
        """
        try:
            out = classify(text, labels, task_desc, num_trials=int(num_trials))
        except Exception as exc:  # noqa: BLE001
            out = {"label": None, "confidence": 0.0, "error": str(exc)}
        return json.dumps(out, ensure_ascii=False)

    @tool
    def cognition_extract(text: str, json_schema: dict[str, Any], task_desc: str = "") -> str:
        """Extract structured fields from text according to a JSON-schema object (validated, typed).

        json_schema example: {"type":"object","properties":{"party_size":{"type":"integer"},
        "time":{"type":"string"}},"required":["party_size","time"]}. Returns the validated JSON object;
        errors when the text cannot be populated. Costs one model call.
        """
        try:
            out = extract(text, json_schema, task_desc)
        except Exception as exc:  # noqa: BLE001
            out = {"error": str(exc)}
        return json.dumps(out, ensure_ascii=False, default=str)

    return [cognition_plan_tasks, cognition_graph_search, cognition_classify, cognition_extract]
