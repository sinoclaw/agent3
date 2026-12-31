"""Compaction profiles: env precedence, threshold behaviour, doctor and /compact output."""

from __future__ import annotations

from pathlib import Path

import pytest
from langchain_core.messages import AIMessage, HumanMessage

from agent3.channels import chatops
from agent3.core import compaction


@pytest.fixture(autouse=True)
def _clean_compact_env(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in (
        "AGENT3_COMPACT_PROFILE",
        "AGENT3_COMPACT_CHARS",
        "AGENT3_COMPACT_KEEP",
        "AGENT3_COMPACT_TAIL_CHARS",
        "AGENT3_COMPACT_SUMMARY_CHARS",
        "AGENT3_COMPACT_CHUNK",
    ):
        monkeypatch.delenv(name, raising=False)


def test_profile_defaults_and_env_overrides(monkeypatch) -> None:
    st = compaction.settings()
    assert st.profile == "balanced"
    assert (st.after_chars, st.keep, st.tail_chars, st.summary_chars, st.chunk_chars) == (
        150_000,
        8,
        60_000,
        2_000,
        120_000,
    )
    assert "profile=balanced" in st.describe() and "150000" in st.describe()
    assert compaction.profile_problem() is None

    monkeypatch.setenv("AGENT3_COMPACT_PROFILE", "AGGRESSIVE")
    st2 = compaction.settings()
    assert st2.profile == "aggressive"
    assert (st2.after_chars, st2.keep, st2.tail_chars, st2.summary_chars, st2.chunk_chars) == (
        80_000,
        4,
        30_000,
        1_500,
        60_000,
    )
    # explicit env var beats the profile for that field only
    monkeypatch.setenv("AGENT3_COMPACT_KEEP", "6")
    st3 = compaction.settings()
    assert st3.keep == 6 and st3.after_chars == 80_000 and st3.profile == "aggressive"
    assert compaction.keep_messages() == 6

    monkeypatch.setenv("AGENT3_COMPACT_PROFILE", "conservative")
    st4 = compaction.settings()
    assert (st4.after_chars, st4.keep, st4.tail_chars) == (300_000, 6, 120_000)

    # unknown profile falls back to balanced but reports the problem (no silent degradation)
    monkeypatch.delenv("AGENT3_COMPACT_KEEP", raising=False)
    monkeypatch.setenv("AGENT3_COMPACT_PROFILE", "turbo")
    assert compaction.profile_name() == "balanced"
    assert (
        "unknown" in (compaction.profile_problem() or "")
        and "turbo" in compaction.profile_problem()
    )
    assert compaction.settings().after_chars == 150_000


def test_should_compact_respects_profile_and_disable(monkeypatch) -> None:
    history: list = []
    for i in range(18):
        history.append(HumanMessage(content=f"q{i} " + "x" * 5000))
        history.append(AIMessage(content="a" + "y" * 1000))
    chars = compaction.history_chars(history)
    assert 80_000 < chars < 150_000
    assert compaction.should_compact(history) is False
    monkeypatch.setenv("AGENT3_COMPACT_PROFILE", "aggressive")
    assert compaction.should_compact(history) is True
    monkeypatch.setenv("AGENT3_COMPACT_CHARS", "0")
    assert compaction.should_compact(history) is False
    monkeypatch.setenv("AGENT3_COMPACT_PROFILE", "conservative")
    monkeypatch.delenv("AGENT3_COMPACT_CHARS")
    assert compaction.should_compact(history) is False


def test_doctor_compaction_check(monkeypatch) -> None:
    from agent3.cli import doctor as D

    assert D.check_compaction().status == D.OK
    monkeypatch.setenv("AGENT3_COMPACT_PROFILE", "conservative")
    chk = D.check_compaction()
    assert chk.status == D.OK and "profile=conservative" in chk.detail and "300000" in chk.detail
    monkeypatch.setenv("AGENT3_COMPACT_PROFILE", "bogus")
    warn = D.check_compaction()
    assert warn.status == D.WARN and "unknown" in warn.detail and "balanced" in warn.detail
    monkeypatch.delenv("AGENT3_COMPACT_PROFILE")
    names = [c.name for c in D.run_checks(Path("/tmp/no-such-dir"), live=False)]
    assert "compaction" in names


def test_manual_compact_reports_profile(tmp_path: Path, monkeypatch) -> None:
    from agent3.core.turn_engine import TurnEngine

    monkeypatch.setenv("AGENT3_COMPACT_PROFILE", "aggressive")
    eng = TurnEngine(model="m", output_dir=tmp_path / "runs")
    key = "s:1"
    msgs: list = []
    for i in range(20):
        msgs.append(HumanMessage(content=f"q{i} " + "x" * 50))
        msgs.append(AIMessage(content=f"a{i}"))
    eng.histories[key] = list(msgs)
    monkeypatch.setattr(
        compaction, "summarise_text", lambda text, model, size=None, info=None: "SUMMARY"
    )
    monkeypatch.setattr(eng, "_bare_model", lambda model_name=None: object())
    res = eng.compact_session(key)
    assert res["compacted"] is True and res["profile"] == "aggressive"
    eng.histories[key] = list(msgs)
    reply = chatops.run_chat_op(chatops.ChatOp("compact"), eng, key)
    assert "已压缩历史" in reply and "策略 aggressive" in reply
