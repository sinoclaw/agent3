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
