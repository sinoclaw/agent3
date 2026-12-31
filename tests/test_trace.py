"""Per-call trace: span recording, middleware, eval wiring and the `agent3 trace --calls` view."""

from __future__ import annotations

import json
from pathlib import Path

from langchain_core.messages import AIMessage

from agent3.cli import main as cli_main
from agent3.core import tracing
from agent3.infra import trace


def _row(kind: str, name: str, ms: float, **extra) -> dict:
    return {"ts": 1.0, "kind": kind, "name": name, "duration_ms": ms, **extra}


# -- span store ---------------------------------------------------------------
def test_record_and_read_spans_roundtrip(tmp_path: Path) -> None:
    tok = trace.set_dir(tmp_path)
    try:
        trace.record_span(
            "llm", "deepseek-flash", prompt_tokens=10, completion_tokens=2, cost_cny=0.0001
        )
        trace.record_span("tool", "read_file", duration_ms=7, status="ok")
    finally:
        trace.reset(tok)
    spans = trace.read_spans(tmp_path)
    assert [s["kind"] for s in spans] == ["llm", "tool"]
    assert spans[0]["name"] == "deepseek-flash" and spans[0]["prompt_tokens"] == 10
    assert trace.read_spans(tmp_path / "nope") == []


def test_record_span_is_a_noop_without_a_binding(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.setattr(trace, "current_dir", lambda: None)
    trace.record_span("llm", "m")  # must not raise
    assert list(tmp_path.iterdir()) == []


def test_record_span_scrubs_secrets(tmp_path: Path) -> None:
    tok = trace.set_dir(tmp_path)
    try:
        trace.record_span(
            "tool", "execute", error="curl -H 'Authorization: Bearer sk-abcdef1234567890abcdef'"
        )
    finally:
        trace.reset(tok)
    raw = (tmp_path / trace.TRACE_FILE).read_text(encoding="utf-8")
    assert "sk-abcdef1234567890abcdef" not in raw


def test_digest_args_hides_raw_arguments() -> None:
    a = trace.digest_args({"path": "secret.txt", "token": "abc"})
    b = trace.digest_args({"token": "abc", "path": "secret.txt"})
    assert a == b and len(a) == 12
    assert "secret" not in a


def test_span_context_manager_records_duration_and_error(tmp_path: Path) -> None:
    tok = trace.set_dir(tmp_path)
    try:
        with trace.span("llm", "m", purpose="compact") as sp:
            sp.fields["prompt_tokens"] = 3
        try:
            with trace.span("tool", "grep"):
                raise RuntimeError("boom")
        except RuntimeError:
            pass
    finally:
        trace.reset(tok)
    spans = trace.read_spans(tmp_path)
    assert spans[0]["purpose"] == "compact" and spans[0]["status"] == "ok"
    assert "duration_ms" in spans[0]
    assert spans[1]["status"] == "error" and "RuntimeError: boom" in spans[1]["error"]


def test_summarize_rolls_up_calls_latency_cost_and_tools() -> None:
    spans = [
        _row("llm", "m1", 100, prompt_tokens=10, completion_tokens=2, cost_cny=0.001, status="ok"),
        _row("llm", "m1", 300, prompt_tokens=20, completion_tokens=4, cost_cny=0.002, status="ok"),
        _row(
            "llm", "m2", 50, prompt_tokens=5, completion_tokens=1, cost_cny=0.0005, status="error"
        ),
        _row("tool", "read_file", 20, status="ok"),
        _row("tool", "read_file", 30, status="ok"),
        _row("tool", "execute", 500, status="error"),
        _row("turn", "m1", 900, status="ok"),
    ]
    s = trace.summarize(spans)
    assert s["llm_calls"] == 3 and s["tool_calls"] == 3 and s["errors"] == 2
    assert s["prompt_tokens"] == 35 and s["completion_tokens"] == 7
    assert s["cost_cny"] == 0.0035
    assert s["llm_ms_p50"] == 100 and s["llm_ms_p95"] == 300
    assert s["tools"]["read_file"] == {"calls": 2, "errors": 0, "total_ms": 50.0}
    assert s["tools"]["execute"]["errors"] == 1
    assert s["models"]["m1"]["calls"] == 2 and s["models"]["m1"]["cost_cny"] == 0.003
    assert s["cache_read_tokens"] == 0 and s["models"]["m1"]["cache_read_tokens"] == 0
    assert s["slowest"][0] == {"kind": "turn", "name": "m1", "duration_ms": 900.0, "status": "ok"}


def test_summarize_groups_llm_calls_by_purpose_and_counts_compaction() -> None:
    spans = [
        _row("llm", "m1", 800, prompt_tokens=100, completion_tokens=20, cost_cny=0.01, status="ok"),
        _row(
            "llm",
            "m1",
            9_000,
            prompt_tokens=30_000,
            completion_tokens=3_000,
            cost_cny=0.05,
            status="ok",
            purpose="compact",
        ),
        _row(
            "compact",
            "compact",
            9_000,
            chars_before=180_000,
            chars_after=12_000,
            dropped_messages=90,
            summary_chars=1_200,
            chunks=2,
            status="ok",
        ),
    ]
    s = trace.summarize(spans)
    assert s["llm_calls"] == 2 and s["compact_calls"] == 1
    assert s["compact_saved_chars"] == 168_000
    assert s["purposes"]["compact"]["calls"] == 1
    assert s["purposes"]["compact"]["cost_cny"] == 0.05
    assert s["purposes"]["chat"]["calls"] == 1
    text = trace.format_text(s, spans, limit=5)
    assert "purpose compact" in text and "purpose chat" in text
    assert "compact dropped= 90" in text and "chars 180000→12000" in text
    assert "[compact]" in text  # the span line names its purpose


def test_format_text_prints_rollup_and_span_lines() -> None:
    spans = [
        _row("llm", "m1", 120, prompt_tokens=5, completion_tokens=1, cost_cny=0.0001, status="ok")
    ]
    text = trace.format_text(trace.summarize(spans), spans, limit=5)
    assert "llm_calls=1" in text and "tool_calls=0" in text
    assert "llm  m1" in text and "¥" in text
    assert "tool " not in text  # no tool table rows when no tool was called


# -- middleware ---------------------------------------------------------------
class _Resp:
    def __init__(self, messages):
        self.result = messages


class _Req:
    def __init__(self, model=None, tool_call=None):
        self.model = model
        self.tool_call = tool_call


def test_model_and_tool_middleware_record_spans(tmp_path: Path) -> None:
    tok = trace.set_dir(tmp_path)
    try:
        mw = tracing.make_trace_middleware("deepseek-flash")
        msg = AIMessage(
            content="hi",
            usage_metadata={"input_tokens": 100, "output_tokens": 20, "total_tokens": 120},
            tool_calls=[{"name": "read_file", "args": {"path": "x"}, "id": "1"}],
        )
        out = mw.wrap_model_call(_Req(), lambda req: _Resp([msg]))
        assert out.result == [msg]

        class _ToolMsg:
            content = "file body"

        res = mw.wrap_tool_call(
            _Req(tool_call={"name": "read_file", "args": {"path": "x"}}),
            lambda req: _ToolMsg(),
        )
        assert res.content == "file body"
    finally:
        trace.reset(tok)

    spans = trace.read_spans(tmp_path)
    llm, tool = spans
    assert llm["kind"] == "llm" and llm["name"] == "deepseek-flash"
    assert llm["prompt_tokens"] == 100 and llm["completion_tokens"] == 20
    assert llm["cache_read_tokens"] == 0
    assert llm["cost_cny"] > 0 and llm["tools_requested"] == ["read_file"]
    assert tool["kind"] == "tool" and tool["name"] == "read_file"
    assert tool["result_chars"] == len("file body") and tool["args_sha"] == trace.digest_args(
        {"path": "x"}
    )


def test_middleware_records_error_spans_and_reraises(tmp_path: Path) -> None:
    tok = trace.set_dir(tmp_path)
    try:
        mw = tracing.make_trace_middleware("m")
        for call, kwargs in (
            (mw.wrap_model_call, {"request": _Req(), "handler": None}),
            (
                mw.wrap_tool_call,
                {"request": _Req(tool_call={"name": "execute", "args": {}}), "handler": None},
            ),
        ):
            try:

                def _boom(_req):
                    raise ValueError("nope")

                call(kwargs["request"], _boom)
            except ValueError:
                pass
    finally:
        trace.reset(tok)
    spans = trace.read_spans(tmp_path)
    assert [s["status"] for s in spans] == ["error", "error"]
    assert spans[1]["name"] == "execute" and "ValueError: nope" in spans[1]["error"]


def test_model_name_of_reads_common_attributes() -> None:
    class _M:
        model_name = "deepseek-flash"

    class _Bound:
        bound = _M()

    assert tracing.model_name_of(_M()) == "deepseek-flash"
    assert tracing.model_name_of(_Bound()) == "deepseek-flash"
    assert tracing.model_name_of(object()) == ""


# -- turn engine --------------------------------------------------------------
def test_turn_engine_writes_turn_span(monkeypatch, tmp_path: Path) -> None:
    from agent3.core import turn_engine as te

    class _Agent:
        def invoke(self, payload, cfg=None):
            return {"messages": [*list(payload["messages"]), AIMessage(content="done")]}

    class _Sub:
        def __init__(self) -> None:
            self.last_budget = None
            self.last_guard = None

        def build(self, ws, memory_context=None, extra_tools=None):
            return _Agent()

    monkeypatch.delenv("AGENT3_FALLBACK_MODEL", raising=False)
    monkeypatch.setenv("AGENT3_HERMES_CONFIG", str(tmp_path / "none.yaml"))
    engine = te.TurnEngine(
        model="m1", output_dir=tmp_path / "runs", substrate_factory=lambda key: _Sub()
    )
    assert engine.run_turn("s:trace", "hello") == "done"
    spans = trace.read_spans(engine.session_dir("s:trace"))
    assert [s["kind"] for s in spans] == ["turn"]
    assert spans[0]["name"] == "m1" and spans[0]["status"] == "ok" and spans[0]["turn"] == 1


# -- eval adapter -------------------------------------------------------------
def test_eval_rollout_records_spans_and_meta_counts(monkeypatch, tmp_path: Path) -> None:
    from agent3.bench.evals import Agent3EvalAdapter

    tasks = tmp_path / "tasks"
    t1 = tasks / "t1"
    (t1 / "files").mkdir(parents=True)
    (t1 / "task.json").write_text(json.dumps({"prompt": "p"}), encoding="utf-8")
    (t1 / "check.py").write_text('print(\'{"n_passed": 1, "n_criteria": 1}\')\n', encoding="utf-8")

    ad = Agent3EvalAdapter(tmp_path / "root", tasks)

    def _run(ws, prompt, timeout=300, **kw):
        trace.record_span("llm", "m", prompt_tokens=5, completion_tokens=1, cost_cny=0.0001)
        trace.record_span("tool", "read_file", duration_ms=3)
        return [AIMessage(content="ok")]

    monkeypatch.setattr(ad.substrate, "run_agent", _run)
    run_dir = ad.execute("t1", None, "r1")
    assert (run_dir / trace.TRACE_FILE).is_file()
    meta = json.loads((run_dir / "meta.json").read_text(encoding="utf-8"))
    assert meta["llm_calls"] == 1 and meta["tool_call_spans"] == 1
    assert meta["llm_ms"] >= 0 and meta["tool_ms"] == 3


# -- CLI ----------------------------------------------------------------------
def test_trace_cli_calls_view(tmp_path: Path, capsys) -> None:
    sess = tmp_path / "sessions" / "abc123"
    sess.mkdir(parents=True)
    (sess / "session.json").write_text(json.dumps({"session": "qq:u1"}), encoding="utf-8")
    tok = trace.set_dir(sess)
    try:
        trace.record_span(
            "llm",
            "deepseek-flash",
            prompt_tokens=11,
            completion_tokens=3,
            cost_cny=0.001,
            duration_ms=120,
        )
        trace.record_span(
            "tool", "read_file", duration_ms=8, status="error", error="FileNotFoundError: x"
        )
    finally:
        trace.reset(tok)

    assert cli_main(["trace", "--output", str(tmp_path), "--calls"]) == 0
    out = capsys.readouterr().out
    assert "llm_calls=1" in out and "tool_calls=1" in out
    assert "read_file" in out and "ERROR=FileNotFoundError" in out

    assert cli_main(["trace", "--output", str(tmp_path), "--spans", "2"]) == 0
    assert "deepseek-flash" in capsys.readouterr().out

    assert cli_main(["trace", "--output", str(tmp_path), "--calls", "--json"]) == 0
    data = json.loads(capsys.readouterr().out)
    assert data["trace"]["llm_calls"] == 1 and data["trace"]["prompt_tokens"] == 11

    # a session with no trace yet: friendly message, not a crash
    assert cli_main(["trace", "--output", str(tmp_path / "empty"), "--calls"]) == 0
    assert "no trace spans" in capsys.readouterr().out


def test_middleware_records_cache_read_tokens_and_bills_them_cheaper(tmp_path: Path) -> None:
    tok = trace.set_dir(tmp_path)
    try:
        mw = tracing.make_trace_middleware("deepseek-flash")
        msg = AIMessage(
            content="hi",
            usage_metadata={
                "input_tokens": 1_000,
                "output_tokens": 0,
                "total_tokens": 1_000,
                "input_token_details": {"cache_read": 900},
            },
        )
        mw.wrap_model_call(_Req(), lambda req: _Resp([msg]))
    finally:
        trace.reset(tok)

    span = trace.read_spans(tmp_path)[0]
    assert span["cache_read_tokens"] == 900
    # 100 miss @ ¥1/M + 900 hit @ ¥0.1/M = ¥0.00019
    assert span["cost_cny"] == 0.0002
    assert trace.summarize([span])["cache_read_tokens"] == 900
