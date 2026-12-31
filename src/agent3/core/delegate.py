"""``delegate_task`` — batch/parallel subagent delegation with output_schema validation.

Complements deepagents' built-in single ``task`` subagent tool (Hermes-style):

* legacy single form: ``goal`` (+ ``context`` / ``role`` / ``output_schema``)
* batch form: ``tasks=[{goal, context?, role?, output_schema?}, ...]`` — up to 5
  tasks, run in parallel (ThreadPoolExecutor, default concurrency 3, env
  ``AGENT3_DELEGATE_MAX_CONCURRENT``);
* each child runs with its own fresh context (only the task goal/context is sent)
  but shares the workspace/security policy via the runner supplied by the substrate;
* when ``output_schema`` (JSON Schema dict) is given, the child is told to answer
  with JSON only; the tool extracts the JSON, validates it with ``jsonschema`` and
  marks the task failed on invalid/invalid-parse output.

Nesting is capped by ``AGENT3_DELEGATE_MAX_DEPTH`` (default 2) in the substrate.
"""

from __future__ import annotations

import json
import os
import re
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from typing import Any

from pydantic import BaseModel, Field


class DelegateTaskSpec(BaseModel):
    goal: str = Field(description="What the subagent must accomplish (self-contained).")
    context: str = Field(default="", description="Background/files/constraints the child needs.")
    role: str = Field(default="", description="Optional role/persona hint for the child.")
    output_schema: Any = Field(
        default=None, description="JSON Schema the child's final answer must validate against."
    )


MAX_TASKS = 5
MAX_RESULT_CHARS = 4000


def _max_concurrent() -> int:
    try:
        n = int(os.environ.get("AGENT3_DELEGATE_MAX_CONCURRENT", "3"))
    except ValueError:
        n = 3
    return max(1, min(n, 4))


def _max_threads() -> int:
    try:
        n = int(os.environ.get("AGENT3_DELEGATE_MAX_CONCURRENT", "3"))
    except ValueError:
        n = 3
    return max(1, min(n, 4))


def extract_json(text: str) -> Any:
    """Pull a JSON value out of a model answer (fences / surrounding prose tolerated)."""
    raw = str(text or "").strip()
    if not raw:
        raise ValueError("empty answer")
    fence = re.search(r"```(?:json)?\s*(.*?)```", raw, re.S)
    candidates = [fence.group(1).strip()] if fence else []
    candidates.append(raw)
    # try whole candidate first, then first { / [
    for cand in candidates:
        try:
            return json.loads(cand)
        except ValueError:
            pass
        for opener, closer in (("{", "}"), ("[", "]")):
            start = cand.find(opener)
            end = cand.rfind(closer)
            if start != -1 and end > start:
                try:
                    return json.loads(cand[start : end + 1])
                except ValueError:
                    continue
    raise ValueError("no valid JSON found in answer")


_JSON_TYPES = {
    "object": dict,
    "array": list,
    "string": str,
    "integer": int,
    "number": (int, float),
    "boolean": bool,
    "null": type(None),
}


def _simple_schema_errors(data: Any, schema: Any, path: str = "$") -> list[str]:
    """Dependency-free JSON Schema subset validator (type/required/properties/items/enum)."""
    if not isinstance(schema, dict):
        return []
    errs: list[str] = []
    expected = schema.get("type")
    if isinstance(expected, str) and expected in _JSON_TYPES:
        py_type = _JSON_TYPES[expected]
        ok = isinstance(data, py_type) and not (
            expected in ("integer", "number") and isinstance(data, bool)
        )
        if not ok:
            return [f"{path}: expected {expected}, got {type(data).__name__}"]
    if "enum" in schema and data not in (schema.get("enum") or []):
        errs.append(f"{path}: {data!r} not in enum {schema.get('enum')}")
    if isinstance(data, dict):
        errs.extend(
            f"{path}: missing required key {key!r}"
            for key in (schema.get("required") or [])
            if key not in data
        )
        props = schema.get("properties") or {}
        for key, sub in props.items():
            if key in data:
                errs.extend(_simple_schema_errors(data[key], sub, f"{path}.{key}"))
    if isinstance(data, list) and isinstance(schema.get("items"), dict):
        for i, item in enumerate(data):
            errs.extend(_simple_schema_errors(item, schema["items"], f"{path}[{i}]"))
    for bound, op in (("minimum", ">="), ("maximum", "<=")):
        if (
            bound in schema
            and isinstance(data, (int, float))
            and not isinstance(data, bool)
            and ((op == ">=" and data < schema[bound]) or (op == "<=" and data > schema[bound]))
        ):
            errs.append(f"{path}: {data} violates {bound} {schema[bound]}")
    return errs


def validate_output(text: str, schema: dict[str, Any] | None) -> tuple[bool, Any, str]:
    """Validate answer against JSON Schema; returns (ok, parsed_or_None, error)."""
    if not schema:
        return True, None, ""
    try:
        data = extract_json(text)
    except ValueError as exc:
        return False, None, f"output is not valid JSON: {exc}"
    import importlib

    try:
        jsonschema = importlib.import_module("jsonschema")
    except ImportError:
        errs = _simple_schema_errors(data, schema)
        if errs:
            return False, data, "; ".join(errs[:3])
        return True, data, ""
    try:
        jsonschema.validate(data, schema)
    except Exception as exc:
        return False, data, str(exc).splitlines()[0][:300]
    return True, data, ""


def _truncate(text: str, limit: int = MAX_RESULT_CHARS) -> str:
    text = str(text or "")
    return text if len(text) <= limit else text[:limit] + f"\n… (truncated, {len(text)} chars)"


def run_delegate_tasks(
    runner: Callable[..., dict[str, Any]],
    tasks: list[dict[str, Any]],
    *,
    max_concurrent: int | None = None,
) -> list[dict[str, Any]]:
    """Run task dicts through ``runner`` in parallel, preserving input order."""
    concurrency = min(max_concurrent or _max_concurrent(), len(tasks) or 1)
    started = time.time()
    if concurrency <= 1:
        results = [runner(**spec) for spec in tasks]
    else:
        with ThreadPoolExecutor(max_workers=concurrency) as pool:
            futures = [pool.submit(runner, **spec) for spec in tasks]
            results = []
            for fut in futures:
                try:
                    results.append(fut.result())
                except Exception as exc:
                    results.append({"text": "", "error": f"{type(exc).__name__}: {exc}"})
    for r in results:
        r.setdefault("elapsed_s", round(time.time() - started, 2))
    return results


def make_delegate_tool(
    runner: Callable[..., dict[str, Any]], *, depth: int = 0, max_depth: int = 2
) -> Any:
    """LangChain tool ``delegate_task`` bound to the substrate's child runner."""
    if depth >= max_depth:
        return None
    from langchain_core.tools import tool

    @tool
    def delegate_task(
        tasks: list[DelegateTaskSpec] | None = None,
        goal: str = "",
        context: str = "",
        role: str = "",
        output_schema: Any = None,
        max_concurrent: int | None = None,
    ) -> str:
        """Delegate coding/research work to isolated subagents. Pass either `tasks` (batch, up to 5, run in parallel) or a single `goal`. Each task may give `output_schema` (JSON Schema) to require a validated JSON answer. Subagents share the workspace but not your conversation."""
        specs: list[dict[str, Any]] = []
        if tasks:
            specs.extend(
                {
                    "goal": str(getattr(t, "goal", "") or ""),
                    "context": str(getattr(t, "context", "") or ""),
                    "role": str(getattr(t, "role", "") or ""),
                    "output_schema": getattr(t, "output_schema", None),
                }
                for t in tasks
            )
        elif goal.strip():
            specs.append(
                {
                    "goal": goal.strip(),
                    "context": context or "",
                    "role": role or "",
                    "output_schema": output_schema,
                }
            )
        if not specs:
            return "delegate_task: provide `goal` or a non-empty `tasks` list"
        if len(specs) > MAX_TASKS:
            return f"delegate_task: too many tasks ({len(specs)} > {MAX_TASKS})"
        for i, spec in enumerate(specs, 1):
            if not str(spec.get("goal") or "").strip():
                return f"delegate_task: task {i} has an empty goal"
            if spec.get("output_schema") is not None and not isinstance(
                spec["output_schema"], dict
            ):
                return f"delegate_task: task {i} output_schema must be a JSON Schema object"
        results = run_delegate_tasks(runner, specs, max_concurrent=max_concurrent)
        blocks: list[str] = []
        ok_count = 0
        for i, (spec, res) in enumerate(zip(specs, results, strict=False), 1):
            err = str(res.get("error") or "")
            text = str(res.get("text") or "")
            schema = spec.get("output_schema")
            if not err:
                ok_json, parsed, verr = validate_output(text, schema)
                if not ok_json:
                    err = f"output_schema validation failed: {verr}"
                elif schema is not None:
                    text = json.dumps(parsed, ensure_ascii=False)
            if err:
                blocks.append(
                    f"## task {i} (failed) {spec['goal'][:80]}\nerror: {err}\n{_truncate(text, 1000)}"
                )
            else:
                ok_count += 1
                blocks.append(f"## task {i} (ok) {spec['goal'][:80]}\n{_truncate(text)}")
        header = (
            f"delegate_task: {ok_count}/{len(specs)} task(s) succeeded "
            f"(concurrency {_max_threads()}, {results[0].get('elapsed_s', 0) if results else 0}s)"
        )
        return header + "\n\n" + "\n\n".join(blocks)

    return delegate_task
