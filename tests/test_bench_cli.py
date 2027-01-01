"""Benchmark CLI (`agent3 demo|run|eval`) + deterministic proposer tests."""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from agent3 import cli
from agent3.bench.proposer import DeterministicProposer


def _spec():
    from harness2.core.spec import ChannelSpec

    return ChannelSpec("claude_cli", "demo-model")


def _ctx(tmp_path: Path) -> Path:
    ctx = tmp_path / "ctx"
    (ctx / "source").mkdir(parents=True)
    (ctx / "source" / "ledger.csv").write_text("amount\n10.00\n-2.50\n", encoding="utf-8")
    (ctx / "candidates").mkdir()
    (ctx / "candidates" / "a.md").write_text("probe\nTotal: 7.50\n", encoding="utf-8")
    (ctx / "candidates" / "b.md").write_text("probe\nTotal: 0.00\n", encoding="utf-8")
    for d in ("harness", "base_harness"):
        (ctx / d / "scripts").mkdir(parents=True)
        (ctx / d / "scripts" / "summarize.py").write_text(
            "total = sum(amount for amount in rows if amount > 0)\n", encoding="utf-8"
        )
    return ctx


def test_deterministic_proposer_select_edit_experience(tmp_path: Path) -> None:
    ctx = _ctx(tmp_path)
    proposer = DeterministicProposer(_spec())

    sel = proposer.call("mission", ctx, "select.0")
    assert sel.ok and sel.workspace is None
    assert "```choice\na\n```" in sel.text and "expected=7.50" in sel.text

    edit = proposer.call("mission", ctx, "edit.0")
    assert edit.ok and edit.workspace == ctx / "harness"
    assert "if amount > 0" not in (ctx / "harness" / "scripts" / "summarize.py").read_text(
        encoding="utf-8"
    )
    assert "<notes>" in edit.text

    exp = proposer.call("mission", ctx, "experience.0")
    assert (
        "verdict: helped" in exp.text
        and "<experience>" in exp.text
        and "confidence: high" in exp.text
    )

    # revert the edit → experience reports no observed effect
    (ctx / "harness" / "scripts" / "summarize.py").write_text(
        (ctx / "base_harness" / "scripts" / "summarize.py").read_text(encoding="utf-8"),
        encoding="utf-8",
    )
    exp2 = proposer.call("mission", ctx, "experience.1")
    assert "verdict: no observed effect" in exp2.text and "NO_ENTRY" in exp2.text
    assert len(proposer._calls) == 4


def test_deterministic_proposer_without_candidates(tmp_path: Path) -> None:
    ctx = _ctx(tmp_path)
    for p in (ctx / "candidates").iterdir():
        p.unlink()
    sel = DeterministicProposer(_spec()).call("m", ctx, "select.9")
    assert "```choice\n\n```" in sel.text


def test_demo_cli_runs_zero_cost_pipeline(tmp_path: Path, capsys) -> None:
    out = tmp_path / "demo"
    assert cli.main(["demo", "--output", str(out), "--k", "1", "--mode", "parallel"]) == 0
    text = capsys.readouterr().out
    assert "stage-0 demo" in text and "tasks: 3 done, 0 failed" in text
    report = json.loads((out / "demo.json").read_text(encoding="utf-8"))
    assert report["done"] == 3 and report["failed"] == 0
    assert report["execution_count"] > 0 and report["editor_calls"] > 0
    # the loop closes: every base run fails and the harness it chose passes
    score = report["score"]
    assert score["n"] == 3 and score["base_pass"] == 0 and score["refined_pass"] == 3
    assert "score: base 0/3 → refined 3/3" in text
    assert all(row["chosen_is_base"] is False for row in score["rows"])

    with pytest.raises(SystemExit):
        cli.main(["demo", "--k", "0"])


class _FakeAdapter:
    instances: list[_FakeAdapter] = []

    def __init__(self, root, *a, **kw) -> None:
        self.root = Path(root)
        self.kw = kw
        self.execution_count = 2
        self.total_usage = {"prompt_tokens": 5, "completion_tokens": 3, "total_tokens": 8}
        self.spec = SimpleNamespace(runs_root=Path(root) / "runs", channels={"proposer": None})
        self.tasks_list = ["ledger-1"]
        _FakeAdapter.instances.append(self)

    def tasks(self):
        return self.tasks_list

    def domain_of(self, tid):
        return tid.split("-")[0]

    def execute(self, tid, harness, run_id):
        d = self.root / run_id
        d.mkdir(parents=True, exist_ok=True)
        self.seen_harness = harness
        (d / "meta.json").write_text(
            json.dumps(
                {
                    "usage": {"total_tokens": 4},
                    "wall_s": 0.1,
                    "llm_calls": 3,
                    "tool_call_spans": 2,
                    "prompt_tokens": 5,
                    "completion_tokens": 3,
                    "cost_cny": 0.01,
                }
            ),
            encoding="utf-8",
        )
        return d

    def score(self, run_dir, tid):
        return {"n_passed": 1, "n_criteria": 1, "all_pass": True}


class _FakeLlmProposer:
    def __init__(self, *a, **kw) -> None:
        self.spec = a[0] if a else None
        self.prompt_tokens = 11
        self.completion_tokens = 7
        self.cost_cny = 0.0012


def test_cmd_run_writes_stage1_summary(tmp_path: Path, monkeypatch, capsys) -> None:
    import agent3.bench.proposer_llm as pl
    import agent3.cli.bench as bench_cli
    from agent3.core import llm

    monkeypatch.setattr(llm, "make_chat_model", lambda *a, **k: object())
    monkeypatch.setattr(pl, "LlmProposer", _FakeLlmProposer)
    monkeypatch.setattr(bench_cli, "Agent3LedgerAdapter", _FakeAdapter)

    def fake_run_domain(domain, tasks, k, **kw):
        fake_run_domain.seen = {"tasks": tasks, "k": k, **kw}  # type: ignore[attr-defined]
        return {"done": 1, "failed": 0}

    monkeypatch.setattr(bench_cli, "run_domain", fake_run_domain)
    out = tmp_path / "stage1"
    out.mkdir()
    assert (
        cli.main(
            [
                "run",
                "--output",
                str(out),
                "--model",
                "mm",
                "--task",
                "ledger-1",
                "--mode",
                "sequential",
            ]
        )
        == 0
    )
    text = capsys.readouterr().out
    assert "stage-1 run (mm)" in text and "tasks: 1 done, 0 failed" in text
    summary = json.loads((out / "stage1.json").read_text(encoding="utf-8"))
    assert summary["model"] == "mm" and summary["tasks"] == ["ledger-1"]
    assert summary["executions"] == 2 and summary["proposer_tokens"] == {
        "prompt_tokens": 11,
        "completion_tokens": 7,
        "cache_read_tokens": 0,
    }
    # stage-1 proposals go through the in-process OpenAI-compatible channel
    prop = fake_run_domain.seen["prop"]  # type: ignore[attr-defined]
    assert prop.spec.kind == "openai" and prop.spec.model == "mm"
    assert fake_run_domain.seen["modes"] == ("seq",)  # type: ignore[attr-defined]


def test_cmd_eval_writes_eval_json(tmp_path: Path, monkeypatch, capsys) -> None:
    import agent3.bench.evals as evals_mod
    from agent3.core import llm

    monkeypatch.setattr(llm, "make_chat_model", lambda *a, **k: object())
    _FakeAdapter.instances.clear()

    class _EvalAdapter(_FakeAdapter):
        def __init__(self, root, tasks_dir, **kw) -> None:
            super().__init__(root, **kw)
            self.tasks_dir = tasks_dir
            self.tasks_list = ["t1", "t2"]

        def tier_of(self, tid):
            return "hidden" if tid == "t2" else "easy"

    monkeypatch.setattr(evals_mod, "Agent3EvalAdapter", _EvalAdapter)
    out = tmp_path / "eval"
    assert (
        cli.main(
            ["eval", "--output", str(out), "--model", "mm", "--tasks-dir", str(tmp_path / "tasks")]
        )
        == 0
    )
    text = capsys.readouterr().out
    assert "pass: 2/2" in text and "eval base (mm)" in text
    summary = json.loads((out / "eval.json").read_text(encoding="utf-8"))
    assert summary["n_pass"] == 2 and summary["n_tasks"] == 2 and len(summary["rows"]) == 2
    assert summary["rows"][0]["domain"] == "t1" and summary["rows"][0]["all_pass"] is True
    assert summary["rows"][0]["usage"] == {"total_tokens": 4}
    # efficiency columns are reported so a leaner harness can be compared arm to arm
    assert summary["rows"][0]["llm_calls"] == 3 and summary["rows"][0]["tool_calls"] == 2
    assert summary["rows"][0]["cost_cny"] == 0.01
    assert summary["totals"] == {
        "llm_calls": 6,
        "tool_calls": 4,
        "cost_cny": 0.02,
        "wall_s": 0.2,
    }
    assert summary["tag"] == "base" and summary["harness"] is None
    assert summary["recursion_limit"] == 64
    # the report carries its provenance header (commit / dirty / python / model)
    man = summary["manifest"]
    assert man["model"] == "mm" and man["tasks_dir"] == str(tmp_path / "tasks")
    assert "commit" in man and "dirty" in man and man["python"]

    # --tier filters, --harness is passed through to execute, --tag names the arm
    out2 = tmp_path / "eval-hidden"
    assert (
        cli.main(
            [
                "eval",
                "--output",
                str(out2),
                "--model",
                "mm",
                "--tasks-dir",
                str(tmp_path / "tasks"),
                "--tier",
                "hidden",
                "--harness",
                str(tmp_path / "lean"),
                "--tag",
                "lean",
                "--recursion-limit",
                "48",
            ]
        )
        == 0
    )
    summary2 = json.loads((out2 / "eval.json").read_text(encoding="utf-8"))
    assert summary2["tasks"] == ["t2"] and summary2["n_tasks"] == 1
    assert summary2["harness"] == str(tmp_path / "lean") and summary2["tag"] == "lean"
    assert summary2["recursion_limit"] == 48
    assert _FakeAdapter.instances[-1].seen_harness == tmp_path / "lean"
    assert _FakeAdapter.instances[-1].kw["recursion_limit"] == 48


def test_openai_channel_is_an_accepted_bench_channel() -> None:
    """Stage-1 runs propose through the in-process OpenAI-compatible channel."""
    from harness2.core.proposer import Proposer, ProposerError
    from harness2.core.spec import CHANNELS, ChannelSpec, resolve_channel_model

    assert "openai" in CHANNELS
    spec = ChannelSpec("openai", "deepseek-flash")
    assert spec.kind == "openai" and spec.model == "deepseek-flash"
    resolved = resolve_channel_model("openai", "deepseek-flash")
    assert resolved.kind == "openai" and resolved.model == "deepseek-flash"
    # a bare model id is fine for openai (unlike opencode's provider/model rule)
    assert ChannelSpec("openai", "deepseek-chat").model == "deepseek-chat"

    # a plain harness2 Proposer must fail loudly instead of silently using the opencode CLI
    proposer = Proposer(spec, attempts=1)
    with pytest.raises(ProposerError) as excinfo:
        proposer.call("mission", None, "propose.0")
    assert "in-process" in str(excinfo.value)


def test_cmd_optimize_closes_the_loop_on_an_eval_task(tmp_path: Path, monkeypatch, capsys) -> None:
    """Harness² closed loop on the auto-graded set: propose → execute → select → judge."""
    from harness2.core.proposer import Reply
    from langchain_core.messages import AIMessage

    import agent3.bench.evals as evals_mod
    import agent3.bench.proposer_llm as pl
    from agent3.core import llm

    tasks = tmp_path / "tasks"
    t1 = tasks / "t1"
    (t1 / "files").mkdir(parents=True)
    (t1 / "task.json").write_text(
        json.dumps({"prompt": "write 42", "domain": "math", "tier": "hidden"}), encoding="utf-8"
    )
    (t1 / "files" / "input.txt").write_text("12", encoding="utf-8")
    (t1 / "check.py").write_text(
        "import json, sys\nfrom pathlib import Path\nws = Path(sys.argv[1])\n"
        "txt = (ws / 'answer.txt').read_text() if (ws / 'answer.txt').is_file() else ''\n"
        "ok = txt.strip() == '42'\n"
        "print(json.dumps({'n_passed': 1 if ok else 0, 'n_criteria': 1, 'all_pass': ok}))\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(llm, "make_chat_model", lambda *a, **k: object())

    class _StubEvalAdapter(evals_mod.Agent3EvalAdapter):
        def __init__(self, *a, **kw) -> None:
            super().__init__(*a, **kw)
            self.substrate.run_agent = self._stub_run  # type: ignore[method-assign]

        def _stub_run(self, ws, prompt, timeout=300, **kw):
            (Path(ws) / "answer.txt").write_text("42", encoding="utf-8")
            self.substrate.last_usage = {
                "prompt_tokens": 7,
                "completion_tokens": 2,
                "total_tokens": 9,
            }
            return [AIMessage(content="42")]

    class _EditProposer:
        """Stands in for LlmProposer: edits the harness tree, never calls a model."""

        def __init__(self, spec, temperature=0.2, recursion_limit=80, audit_dir=None) -> None:
            self.spec = spec
            self.prompt_tokens, self.completion_tokens, self.cost_cny = 11, 7, 0.25
            self.session_log = [
                {
                    "llm_calls": 4,
                    "prompt_tokens": 10,
                    "completion_tokens": 7,
                    "cost_cny": 0.25,
                    "wall_s": 1.0,
                    "error": "",
                    "head": "compose the final harness",
                }
            ]

        def call(self, mission, context_dir, label, **kw):
            ws = Path(context_dir) / "harness"
            sp = ws / "systemprompt.md"
            sp.write_text(
                sp.read_text(encoding="utf-8") + "\nBatch your reads.\n", encoding="utf-8"
            )
            return Reply(
                label=label,
                text="<notes>added a batching rule</notes>",
                ok=True,
                attempts=1,
                workspace=ws,
            )

    monkeypatch.setattr(evals_mod, "Agent3EvalAdapter", _StubEvalAdapter)
    monkeypatch.setattr(pl, "LlmProposer", _EditProposer)
    out = tmp_path / "opt"
    assert (
        cli.main(
            [
                "optimize",
                "--output",
                str(out),
                "--tasks-dir",
                str(tasks),
                "--model",
                "mm",
                "--task",
                "t1",
            ]
        )
        == 0
    )
    text = capsys.readouterr().out
    assert "stage-3 optimize (mm, proposer mm)" in text
    assert "added a batching rule" not in text and "spend: executor" in text
    report = json.loads((out / "optimize.json").read_text(encoding="utf-8"))
    assert report["done"] == 1 and report["failed"] == 0
    # base + inv1 + dom1 + agg1 rollouts, all four with the stub model
    assert report["executions"] == 4
    row = report["rows"][0]
    assert row["task"] == "t1" and row["mode"] == "agg" and row["chosen_label"] == "agg1"
    assert row["chosen_is_base"] is False
    assert row["base"]["score"]["all_pass"] is True and row["chosen"]["score"]["all_pass"] is True
    assert "systemprompt.md" in row["harness_change"]["modified"]
    assert row["harness_change"]["always_on_char_delta"] > 0
    # default base is self/, and the gate now reads the real base harness tree
    assert row["promote_gate"] is not None and row["promote_gate"]["target"].endswith("/self")
    assert row["promote_gate"]["ok"] is True
    # the graded summary comes from harness2's judge over what selection adopted
    assert report["report"][0]["n"] == 1 and report["report"][0]["all_pass"] == 100.0
    assert report["proposer_cost_cny"] == 0.25
    # provenance header + one reconciled total (executor from meta rows + proposer)
    assert report["manifest"]["model"] == "mm"
    assert report["manifest"]["proposer_model"] == "mm"
    assert report["manifest"]["tasks_dir"] == str(tasks)
    assert report["total_cost_cny"] == pytest.approx(
        report["executor_cost_cny"] + report["proposer_cost_cny"]
    )
    assert report["proposer_tokens"] == {
        "prompt_tokens": 11,
        "completion_tokens": 7,
        "cache_read_tokens": 0,
    }
    # the proposer's own bill is itemised per session, and printed as one line
    assert report["proposer_sessions"][0]["llm_calls"] == 4
    assert "proposer sessions: 1 · llm calls 4 (max 4)" in text


def test_llm_proposer_keeps_partial_reply_on_a_budget_stop(tmp_path: Path, monkeypatch) -> None:
    """A proposer session cut off by the step budget still returns its text and token usage."""
    from harness2.core.spec import ChannelSpec
    from langchain_core.messages import AIMessage

    from agent3.bench import proposer_llm
    from agent3.bench.proposer_llm import LlmProposer

    # proposer_llm imported the factory by name, so patch it there (patching core.llm is a no-op
    # and the test then quietly needed the host's real DeepSeek key)
    monkeypatch.setattr(proposer_llm, "make_chat_model", lambda *a, **k: object())

    class _Agent:
        def stream(self, payload, config, stream_mode=None):
            yield {
                "messages": [
                    AIMessage(
                        content="<notes>kept</notes>",
                        usage_metadata={"input_tokens": 5, "output_tokens": 2, "total_tokens": 7},
                    )
                ]
            }
            raise RuntimeError("recursion limit 5 reached")

    monkeypatch.setattr(proposer_llm, "build_agent_with_prompt", lambda *a, **k: _Agent())
    prop = LlmProposer(ChannelSpec("openai", "mm"), recursion_limit=5)
    text, _usd, err = prop._run_agent(tmp_path, "mission", "", 60)
    assert text == "<notes>kept</notes>" and err == ""
    assert prop.prompt_tokens == 5 and prop.completion_tokens == 2
    # the session is itemised: how many model calls the budget bought, and what it cost
    entry = prop.session_log[0]
    assert entry["llm_calls"] == 1 and entry["prompt_tokens"] == 5
    assert entry["completion_tokens"] == 2 and entry["head"] == "mission"
    # the graph error that cut the session off is kept in the log alongside its tokens
    assert "recursion limit 5 reached" in entry["error"]

    # an empty reply still reports the underlying error instead of a bare "empty reply"
    class _Silent:
        def stream(self, payload, config, stream_mode=None):
            raise RuntimeError("boom")
            yield  # pragma: no cover

    monkeypatch.setattr(proposer_llm, "build_agent_with_prompt", lambda *a, **k: _Silent())
    text2, _usd2, err2 = LlmProposer(ChannelSpec("openai", "mm"))._run_agent(
        tmp_path, "mission", "", 60
    )
    assert text2 == "" and "boom" in err2


def test_sum_execution_tokens_uses_spans_not_the_compacted_message_list(tmp_path: Path) -> None:
    from agent3.cli.bench import _sum_execution_tokens

    d = tmp_path / "executions" / "r1"
    d.mkdir(parents=True)
    (d / "meta.json").write_text(
        json.dumps(
            {
                "task": "t",
                "prompt_tokens": 900,
                "completion_tokens": 30,
                "cache_read_tokens": 800,
                "usage": {"prompt_tokens": 300, "completion_tokens": 30, "total_tokens": 330},
            }
        ),
        encoding="utf-8",
    )
    assert _sum_execution_tokens(tmp_path / "executions") == {
        "prompt_tokens": 900,
        "completion_tokens": 30,
        "cache_read_tokens": 800,
        "total_tokens": 930,
    }


def test_sign_test_and_repeat_summary() -> None:
    from agent3.cli.bench import _mean_sd, _sign_test_p, _summarize_repeats

    assert _mean_sd([1.0, 2.0, 3.0]) == (2.0, pytest.approx(0.8165, abs=1e-3))
    assert _sign_test_p(0, 0) == 1.0
    assert _sign_test_p(3, 0) == pytest.approx(0.25)  # 2 * (1 + 3) / 8
    assert _sign_test_p(3, 1) == pytest.approx(0.625)
    assert _sign_test_p(2, 2) == 1.0

    def run(tid: str, base: list[int], chosen: list[int], ok: bool = True) -> dict:
        rows = [
            {
                "task": tid,
                "base": {"llm_calls": b, "score": {"all_pass": True}},
                "chosen": {"llm_calls": c, "score": {"all_pass": ok}},
            }
            for b, c in zip(base, chosen, strict=True)
        ]
        return {"rows": rows, "executor_cost_cny": 1.0, "proposer_cost_cny": 2.0, "failed": 0}

    agg = _summarize_repeats(
        [run("t1", [30, 30, 30], [13, 15, 17]), run("t1", [32, 32, 32], [20, 25, 30])]
    )
    t1 = agg["per_task"]["t1"]
    assert agg["n"] == 2 and t1["runs"] == 6
    assert t1["base_mean"] == 31.0 and t1["chosen_mean"] == 20.0
    assert t1["wins"] == 6 and t1["losses"] == 0 and t1["sign_p"] == pytest.approx(0.0312)
    assert t1["pass_runs"] == 6
    assert agg["spend_cny"] == {"executor": 2.0, "proposer": 4.0, "total": 6.0}
    assert agg["failed_runs"] == 0


def test_cmd_optimize_repeat_runs_each_sweep_into_its_own_root(
    tmp_path: Path, monkeypatch, capsys
) -> None:
    import agent3.cli.bench as bench_cli

    seen: list[Path] = []

    def fake_once(args, *, model: str, proposer_model: str, root: Path) -> dict:
        seen.append(root)
        row = {
            "task": "t1",
            "mode": "agg",
            "chosen_label": "agg1",
            "chosen_is_base": False,
            "base": {"llm_calls": 30, "score": {"all_pass": True}},
            "chosen": {"llm_calls": 12 + len(seen), "score": {"all_pass": True}},
        }
        return {
            "rows": [row],
            "failed": 0,
            "executor_cost_cny": 0.5,
            "proposer_cost_cny": 1.0,
            "model": model,
            "proposer_model": proposer_model,
        }

    monkeypatch.setattr(bench_cli, "_optimize_once", fake_once)
    out = tmp_path / "opt"
    assert cli.main(["optimize", "--output", str(out), "--repeat", "3", "--task", "t1"]) == 0
    assert seen == [out / "repeat-r1", out / "repeat-r2", out / "repeat-r3"]
    text = capsys.readouterr().out
    assert "=== repeat 3/3" in text
    assert "optimize repeat ×3" in text and "wins 3/3" in text and "pass 3/3" in text
    agg = json.loads((out / "repeat.json").read_text(encoding="utf-8"))
    assert agg["n"] == 3 and agg["per_task"]["t1"]["chosen_calls"] == [13, 14, 15]
    assert agg["per_task"]["t1"]["base_sd"] == 0.0
    assert agg["spend_cny"]["total"] == 4.5


def test_optimize_defaults_to_self_base_and_rejects_bad_base(
    tmp_path: Path, monkeypatch, capsys
) -> None:
    import agent3.cli.bench as bench_cli
    from agent3.infra import config

    seen: list[Path | None] = []

    def fake_once(args, *, model: str, proposer_model: str, root: Path) -> dict:
        seen.append(args.base_harness)
        return {"rows": [], "failed": 0, "model": model, "proposer_model": proposer_model}

    monkeypatch.setattr(bench_cli, "_optimize_once", fake_once)
    out = tmp_path / "opt"
    assert cli.main(["optimize", "--output", str(out), "--task", "t1"]) == 0
    assert seen[-1] == config.DEFAULT_SELF_DIR
    capsys.readouterr()
    with pytest.raises(SystemExit) as exc:
        cli.main(
            [
                "optimize",
                "--output",
                str(out),
                "--base-harness",
                str(tmp_path / "missing"),
                "--task",
                "t1",
            ]
        )
    assert exc.value.code == 2
    assert "has no systemprompt.md" in capsys.readouterr().err


def test_optimize_eval_base_is_explicit_and_warned(tmp_path: Path, monkeypatch, capsys) -> None:
    import agent3.cli.bench as bench_cli
    from agent3.infra import config

    seen: list[Path | None] = []

    def fake_once(args, *, model: str, proposer_model: str, root: Path) -> dict:
        seen.append(args.base_harness)
        return {"rows": [], "failed": 0, "model": model, "proposer_model": proposer_model}

    monkeypatch.setattr(bench_cli, "_optimize_once", fake_once)
    out = tmp_path / "opt"
    assert cli.main(["optimize", "--output", str(out), "--eval-base", "--task", "t1"]) == 0
    assert seen[-1] is None
    assert "cannot be promoted into self/" in capsys.readouterr().out
    with pytest.raises(SystemExit) as exc:
        cli.main(
            [
                "optimize",
                "--output",
                str(out),
                "--eval-base",
                "--base-harness",
                str(config.DEFAULT_SELF_DIR),
                "--task",
                "t1",
            ]
        )
    assert exc.value.code == 2


def test_optimize_aborts_repeat_when_all_candidates_fail_gate(
    tmp_path: Path, monkeypatch, capsys
) -> None:
    import agent3.cli.bench as bench_cli

    calls: list[Path] = []

    def fake_once(args, *, model: str, proposer_model: str, root: Path) -> dict:
        calls.append(root)
        return {
            "rows": [
                {
                    "task": "t1",
                    "mode": "agg",
                    "chosen_label": "agg1",
                    "chosen_is_base": False,
                    "base": {"llm_calls": 10, "score": {"all_pass": True}},
                    "chosen": {"llm_calls": 9, "score": {"all_pass": True}},
                    "promote_gate": {"ok": False, "errors": ["conflict: systemprompt.md"]},
                }
            ],
            "failed": 0,
            "executor_cost_cny": 0.1,
            "proposer_cost_cny": 0.2,
            "model": model,
            "proposer_model": proposer_model,
        }

    monkeypatch.setattr(bench_cli, "_optimize_once", fake_once)
    out = tmp_path / "opt"
    assert cli.main(["optimize", "--output", str(out), "--repeat", "3", "--task", "t1"]) == 1
    assert calls == [out / "repeat-r1"]
    text = capsys.readouterr().out
    assert "aborting repeat after 1/3" in text
    agg = json.loads((out / "repeat.json").read_text(encoding="utf-8"))
    assert agg["n"] == 1 and "conflict: systemprompt.md" in agg["aborted_reason"]


def test_dirty_checkout_is_called_out_in_the_report(tmp_path: Path, monkeypatch, capsys) -> None:
    """A paid report from a dirty checkout must say so — in the file and on the console."""
    import agent3.bench.evals as evals_mod
    from agent3.cli.bench import _dirty_note
    from agent3.core import llm
    from agent3.infra import ledger

    assert _dirty_note({"dirty": False}) == "" and _dirty_note({}) == ""
    assert "not reproducible" in _dirty_note({"dirty": True})

    monkeypatch.setattr(ledger, "repo_dirty", lambda: True)
    man = ledger.run_manifest(model="m", tasks_dir=None)
    assert man["dirty"] is True and man["model"] == "m" and "tasks_dir" not in man
    assert "commit" in man and man["python"]

    monkeypatch.setattr(llm, "make_chat_model", lambda *a, **k: object())
    _FakeAdapter.instances.clear()

    class _EvalAdapter(_FakeAdapter):
        def __init__(self, root, tasks_dir, **kw) -> None:
            super().__init__(root, **kw)
            self.tasks_dir = tasks_dir
            self.tasks_list = ["t1"]

        def tier_of(self, tid):
            return "easy"

    monkeypatch.setattr(evals_mod, "Agent3EvalAdapter", _EvalAdapter)
    out = tmp_path / "eval"
    assert (
        cli.main(
            ["eval", "--output", str(out), "--model", "mm", "--tasks-dir", str(tmp_path / "tasks")]
        )
        == 0
    )
    assert "code checkout was dirty" in capsys.readouterr().out
    summary = json.loads((out / "eval.json").read_text(encoding="utf-8"))
    assert summary["manifest"]["dirty"] is True
