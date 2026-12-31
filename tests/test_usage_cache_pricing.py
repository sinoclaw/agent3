"""The live session ledger (``/usage``, ledger rows, obs events) bills cache hits cheaper."""

from __future__ import annotations

import json
import time
from pathlib import Path

from langchain_core.messages import AIMessage, HumanMessage

from agent3.channels import chatops
from agent3.core.llm import cost_cny
from agent3.core.turn_engine import TurnEngine
from agent3.infra import ledger


class _NoReview:
    prompt_tokens = 0
    completion_tokens = 0
    cache_read_tokens = 0


def _ai(pt: int, ct: int, cr: int) -> AIMessage:
    return AIMessage(
        content="ok",
        usage_metadata={
            "input_tokens": pt,
            "output_tokens": ct,
            "total_tokens": pt + ct,
            "input_token_details": {"cache_read": cr},
        },
    )


def test_session_usage_prices_cache_hits(tmp_path: Path) -> None:
    eng = TurnEngine(model="deepseek-flash", output_dir=tmp_path / "runs")
    key = "s:1"
    eng._usage[key] = {
        "prompt_tokens": 100_000,
        "completion_tokens": 1_000,
        "cache_read_tokens": 90_000,
    }
    u = eng.session_usage(key)
    assert u["cache_read_tokens"] == 90_000
    assert u["cost_cny"] == cost_cny("deepseek-flash", 100_000, 1_000, 90_000)
    list_cost = cost_cny("deepseek-flash", 100_000, 1_000)
    assert u["cost_cny"] < list_cost / 2  # a 90% hit share is a big discount


def test_account_usage_carries_cache_read_from_messages(tmp_path: Path) -> None:
    eng = TurnEngine(model="deepseek-flash", output_dir=tmp_path / "runs")
    key = "s:1"
    history = [HumanMessage(content="hi"), _ai(1000, 20, 800)]
    turn_usage, total = eng._account_usage(key, history, 0, _NoReview())
    assert turn_usage["cache_read_tokens"] == 800
    assert total["cache_read_tokens"] == 800 and total["prompt_tokens"] == 1000
    # a second turn accumulates instead of overwriting
    _, total2 = eng._account_usage(key, [*history, _ai(500, 5, 500)], 2, _NoReview())
    assert total2["cache_read_tokens"] == 1300 and total2["prompt_tokens"] == 1500


def test_ledger_row_and_summary_carry_cache_read(tmp_path: Path) -> None:
    entry = ledger.build_manifest(
        session="s:1",
        turn=1,
        model="deepseek-flash",
        workspace=tmp_path,
        prompt="hi",
        usage={
            "prompt_tokens": 1000,
            "completion_tokens": 20,
            "cache_read_tokens": 900,
            "total_tokens": 1020,
        },
        cost_cny=cost_cny("deepseek-flash", 1000, 20, 900),
    )
    assert entry["cache_read_tokens"] == 900
    assert entry["cost_cny"] == cost_cny("deepseek-flash", 1000, 20, 900)
    summary = ledger.summarize([entry])
    assert summary["total"]["cache_read_tokens"] == 900
    assert summary["sessions"]["s:1"]["cache_read_tokens"] == 900


def test_usage_reply_shows_cache_hit_share(tmp_path: Path) -> None:
    eng = TurnEngine(model="deepseek-flash", output_dir=tmp_path / "runs")
    key = "s:1"
    eng._usage[key] = {
        "prompt_tokens": 1000,
        "completion_tokens": 20,
        "cache_read_tokens": 900,
    }
    eng._turns[key] = 1
    reply = chatops.run_chat_op(chatops.ChatOp("usage"), eng, key)
    assert "输入缓存命中 900（90%）" in reply and "1/10" in reply


def test_runtime_footer_shows_hit_share_only_when_present() -> None:
    kw = {
        "model": "m",
        "elapsed_s": 1.2,
        "prompt_tokens": 1000,
        "completion_tokens": 20,
        "cost_cny": 0.01,
    }
    assert "hit 90%" in chatops.format_runtime_footer(cache_read_tokens=900, **kw)
    assert "hit" not in chatops.format_runtime_footer(**kw)


def test_usage_command_flags_legacy_rows_without_cache_data(tmp_path: Path, capsys) -> None:
    from agent3.cli import ops

    now = time.time()
    legacy = {
        "ts": now - 2 * 86400,
        "session": "s:old",
        "model": "deepseek-flash",
        "prompt_tokens": 10_000,
        "completion_tokens": 10,
        "cost_cny": 0.01,
    }
    priced = {
        "ts": now - 30,
        "session": "s:new",
        "model": "deepseek-flash",
        "prompt_tokens": 10_000,
        "completion_tokens": 10,
        "cache_read_tokens": 9_000,
        "cost_cny": cost_cny("deepseek-flash", 10_000, 10, 9_000),
    }
    (tmp_path / "ledger.jsonl").write_text(
        "\n".join(json.dumps(r) for r in (legacy, priced)) + "\n",
        encoding="utf-8",
    )
    assert ops.cmd_usage(["--output", str(tmp_path), "--days", "0"]) == 0
    out = capsys.readouterr().out
    assert "cache-hit 90% of 1 rows" in out
    assert "1 older rows predate cache_read_tokens" in out
    assert "hit n/a" in out and "hit 90%" in out


def test_usage_day_hit_ignores_legacy_rows_on_the_same_day(tmp_path: Path, capsys) -> None:
    from agent3.cli import ops

    now = time.time()
    legacy = {
        "ts": now - 60,
        "session": "s:old",
        "model": "deepseek-flash",
        "prompt_tokens": 1_000_000,
        "completion_tokens": 10,
        "cost_cny": 0.01,
    }
    priced = {
        "ts": now,
        "session": "s:new",
        "model": "deepseek-flash",
        "prompt_tokens": 10_000,
        "completion_tokens": 10,
        "cache_read_tokens": 9_000,
        "cost_cny": cost_cny("deepseek-flash", 10_000, 10, 9_000),
    }
    (tmp_path / "ledger.jsonl").write_text(
        "\n".join(json.dumps(r) for r in (legacy, priced)) + "\n",
        encoding="utf-8",
    )
    assert ops.cmd_usage(["--output", str(tmp_path), "--days", "0"]) == 0
    out = capsys.readouterr().out
    # the day line must not be diluted by the 1M list-price legacy row
    assert "hit 90%" in out
    assert "hit 0%" not in out


def _noon(offset_days: int) -> float:
    lt = time.localtime()
    return time.mktime((lt.tm_year, lt.tm_mon, lt.tm_mday + offset_days, 12, 0, 0, 0, 0, -1))


def _write_reprice_fixture(root: Path) -> tuple[Path, Path]:
    rows = [
        {  # legacy row: no cache_read_tokens, billed at list price
            "ts": _noon(-1),
            "session": "s:old",
            "model": "deepseek-flash",
            "prompt_tokens": 100_000,
            "completion_tokens": 1_000,
            "cost_cny": 10.0,
        },
        {
            "ts": _noon(0),
            "session": "s:new",
            "model": "deepseek-flash",
            "prompt_tokens": 100_000,
            "completion_tokens": 1_000,
            "cache_read_tokens": 90_000,
            "cost_cny": cost_cny("deepseek-flash", 100_000, 1_000, 90_000),
        },
    ]
    ledger = root / "ledger.jsonl"
    ledger.write_text("\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8")
    sdir = root / "sessions" / "s1"
    sdir.mkdir(parents=True)
    trace = sdir / "trace.jsonl"
    span = {
        "ts": _noon(0),
        "kind": "llm",
        "name": "deepseek-flash",
        "prompt_tokens": 100_000,
        "completion_tokens": 1_000,
        "cache_read_tokens": 90_000,
        "cost_cny": 0.01,
    }
    trace.write_text(json.dumps(span) + "\n", encoding="utf-8")
    return ledger, trace


def test_usage_reprice_scales_legacy_rows_by_measured_hit_ratio(tmp_path: Path, capsys) -> None:
    from agent3.cli import ops

    _write_reprice_fixture(tmp_path)
    assert ops.cmd_usage(["--output", str(tmp_path), "--days", "0", "--reprice"]) == 0
    out = capsys.readouterr().out
    factor = cost_cny("deepseek-flash", 100_000, 1_000, 90_000) / cost_cny(
        "deepseek-flash", 100_000, 1_000, 0
    )
    assert "reprice (legacy rows scaled by the cache-hit ratio measured in traces)" in out
    # yesterday has no trace data of its own: borrows today's factor and says which day it came from
    assert "factor from " in out and "@ hit 90%" in out
    assert f"est ¥{10.0 * factor:.4f}" in out
    # only the legacy part is scaled — the row that already reported its hit count is unchanged
    priced = cost_cny("deepseek-flash", 100_000, 1_000, 90_000)
    assert f"est ¥{priced:.4f}" in out


def test_usage_reprice_json_carries_measured_days(tmp_path: Path, capsys) -> None:
    from agent3.cli import ops

    _write_reprice_fixture(tmp_path)
    assert ops.cmd_usage(["--output", str(tmp_path), "--days", "0", "--reprice", "--json"]) == 0
    data = json.loads(capsys.readouterr().out)
    rep = data["reprice"]
    assert len(rep["measured"]) == 1
    day = rep["measured"][next(iter(rep["measured"]))]
    assert day["calls"] == 1 and day["cache_read_tokens"] == 90_000
    assert day["hit"] < day["list"]
    assert [d["day"] for d in rep["days"]] == sorted([d["day"] for d in rep["days"]])
    assert rep["days"][-1]["measured"] is True
    assert rep["days"][-1]["hit_share"] == 0.9


def test_usage_reprice_without_hit_traces_says_so(tmp_path: Path, capsys) -> None:
    from agent3.cli import ops

    (tmp_path / "ledger.jsonl").write_text(
        json.dumps(
            {
                "ts": _noon(-1),
                "session": "s:old",
                "model": "deepseek-flash",
                "prompt_tokens": 1_000,
                "completion_tokens": 10,
                "cost_cny": 0.01,
            }
        )
        + "\n",
        encoding="utf-8",
    )
    assert ops.cmd_usage(["--output", str(tmp_path), "--days", "0", "--reprice"]) == 0
    out = capsys.readouterr().out
    assert "no trace row reported cache_read_tokens yet" in out


def test_usage_without_reprice_flag_prints_no_estimate(tmp_path: Path, capsys) -> None:
    from agent3.cli import ops

    _write_reprice_fixture(tmp_path)
    assert ops.cmd_usage(["--output", str(tmp_path), "--days", "0"]) == 0
    assert "reprice" not in capsys.readouterr().out
