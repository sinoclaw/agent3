"""Hindsight sessions adapter tests (client faked — no network)."""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

from agent3.infra import hindsight_sessions as hs


class _FakeSessions:
    def __init__(self) -> None:
        self.appended: list[tuple[str, str, list]] = []
        self.turns: list = []
        self.hits: list = []
        self.deleted: list[tuple[str, str]] = []
        self.fail = False

    async def append_session(self, *, bank_id, session_id, session_append_request):
        if self.fail:
            raise RuntimeError("boom")
        self.appended.append((bank_id, session_id, session_append_request.messages))
        return SimpleNamespace(thoughts=[])

    async def search_sessions(self, *, bank_id, q, limit):
        if self.fail:
            raise RuntimeError("boom")
        return SimpleNamespace(hits=self.hits)

    async def list_session_turns(self, *, bank_id, session_id, limit):
        if self.fail:
            raise RuntimeError("boom")
        return SimpleNamespace(items=self.turns)

    async def delete_session(self, *, bank_id, session_id):
        if self.fail:
            raise RuntimeError("boom")
        self.deleted.append((bank_id, session_id))


class _FakeClient:
    def __init__(self) -> None:
        self.sessions = _FakeSessions()
        self.banks: list[tuple[str, str]] = []
        self.closed = False

    async def acreate_bank(self, *, bank_id, name):
        self.banks.append((bank_id, name))

    async def aclose(self) -> None:
        self.closed = True

    def close(self) -> None:
        self.closed = True


def _session(tmp_path: Path, key: str = "qq-main:u1") -> Path:
    sd = tmp_path / "sessions" / "abc"
    sd.mkdir(parents=True)
    (sd / "session.json").write_text(json.dumps({"session": key}), encoding="utf-8")
    return sd


def test_session_id_for_uses_session_key_or_dir(tmp_path: Path) -> None:
    sd = _session(tmp_path)
    assert hs.session_id_for(sd) == "qq-main:u1"
    (sd / "session.json").write_text("{bad", encoding="utf-8")
    assert hs.session_id_for(sd) == "abc"


def test_append_search_read_and_delete(tmp_path: Path, monkeypatch) -> None:
    fake = _FakeClient()
    monkeypatch.setattr(hs, "_client", lambda: fake)
    sd = _session(tmp_path)

    assert hs.append_turn(sd, 1, "hello", "hi", ts=123.0, bank_id="bank-x") is True
    bank, sid, messages = fake.sessions.appended[0]
    assert (bank, sid) == ("bank-x", "qq-main:u1")
    assert [m.role for m in messages] == ["user", "assistant"]
    assert messages[0].content.actual_instance == "hello"
    assert fake.banks == [("bank-x", "bank-x")]
    assert fake.closed is True

    fake.sessions.hits = [
        SimpleNamespace(session_id="s1", seq=2, role="assistant", snippet="hi", score=0.5, at=None)
    ]
    rows = hs.search("hello", limit=3, bank_id="bank-x")
    assert rows[0]["session_id"] == "s1" and rows[0]["snippet"] == "hi"

    fake.sessions.turns = [
        SimpleNamespace(
            actual_instance=SimpleNamespace(
                seq=1, id="m1", at=None, content="hello", role="user", tool_calls=[]
            )
        )
    ]
    turns = hs.read_turns("s1", limit=1, bank_id="bank-x")
    assert turns[0]["content"] == "hello" and turns[0]["role"] == "user"

    assert hs.delete_session("s1", bank_id="bank-x") is True
    assert fake.sessions.deleted == [("bank-x", "s1")]


def test_failures_are_best_effort(tmp_path: Path, monkeypatch) -> None:
    fake = _FakeClient()
    fake.sessions.fail = True
    monkeypatch.setattr(hs, "_client", lambda: fake)
    sd = _session(tmp_path)
    assert hs.append_turn(sd, 1, "u", "a", bank_id="b") is False
    assert hs.search("q", bank_id="b") == []
    assert hs.read_turns("s", bank_id="b") == []
    assert hs.delete_session("s", bank_id="b") is False

    class Broken:
        async def append_session(self, **kw):
            raise RuntimeError("boom")

    fake2 = _FakeClient()
    fake2.sessions = Broken()
    fake2.aclose = lambda: None
    monkeypatch.setattr(hs, "_client", lambda: fake2)
    assert hs.append_turn(sd, 1, "", "", bank_id="b") is False


def test_run_works_inside_an_event_loop(monkeypatch) -> None:
    """`_run` must not explode when the caller already runs a loop (async gateway/test)."""
    import asyncio

    fake = _FakeClient()
    monkeypatch.setattr(hs, "_client", lambda: fake)

    async def outer() -> list:
        return hs.search("q", bank_id="b")

    assert asyncio.run(outer()) == []
    assert fake.closed is True


def test_read_turns_ignores_a_blank_session_id() -> None:
    assert hs.read_turns("", bank_id="b") == []
    assert hs.read_turns("   ", bank_id="b") == []


def test_default_bank_and_client_come_from_the_memory_tools(tmp_path: Path, monkeypatch) -> None:
    from agent3.tools import memory

    fake = _FakeClient()
    monkeypatch.setattr(memory, "_client", lambda url=None: fake)
    monkeypatch.setenv("AGENT3_MEMORY_BANK", "bank-env")
    sd = _session(tmp_path, key="qq-main:env")
    assert hs.append_turn(sd, 1, "u", "a") is True
    assert fake.sessions.appended[0][0] == "bank-env"
    assert hs.session_id_for(tmp_path / "missing") == "missing"


def test_client_without_aclose_still_closes(monkeypatch) -> None:
    class CloseOnlySessions(_FakeSessions):
        async def search_sessions(self, *, bank_id, q, limit):
            return SimpleNamespace(hits=[])

    class CloseOnly:
        def __init__(self) -> None:
            self.sessions = CloseOnlySessions()
            self.closed = False

        def close(self) -> None:
            self.closed = True

        async def aclose(self) -> None:
            raise RuntimeError("no async close")

    c = CloseOnly()
    monkeypatch.setattr(hs, "_client", lambda: c)
    assert hs.search("q", bank_id="b") == []
    assert c.closed is True


def test_append_survives_bank_create_and_blank_messages(tmp_path: Path, monkeypatch) -> None:
    """acreate_bank may fail (idempotent ensure) and messages without content are skipped."""
    fake = _FakeClient()

    async def boom(**kw):
        raise RuntimeError("already exists")

    fake.acreate_bank = boom  # type: ignore[method-assign]
    fake.aclose = boom  # type: ignore[method-assign]
    fake.closed = False
    monkeypatch.setattr(hs, "_client", lambda: fake)
    sd = _session(tmp_path)
    assert hs.append_turn(sd, 1, "u", "a", bank_id="b") is True
    assert len(fake.sessions.appended) == 1

    # a turn carrying no content at all appends nothing (no blank session message)
    before = len(fake.sessions.appended)
    assert hs.append_turn(sd, 2, "", "", bank_id="b") is False
    assert len(fake.sessions.appended) == before


def test_submit_turn_runs_in_background_in_order(tmp_path: Path, monkeypatch) -> None:
    """Turns are queued to a FIFO worker: order is kept, callers never wait."""
    import threading

    fake = _FakeClient()
    monkeypatch.setattr(hs, "_client", lambda: fake)
    sd = _session(tmp_path)
    gate = threading.Event()
    seen: list[int] = []
    real = hs.append_turn

    def fake_append(*a, **k):
        seen.append(a[1])
        return real(*a, **k)

    monkeypatch.setattr(hs, "append_turn", fake_append)

    done: list[bool] = []
    assert hs.submit_turn(sd, 1, "u1", "a1", bank_id="b", on_done=done.append) is True
    assert hs.submit_turn(sd, 2, "u2", "a2", bank_id="b", on_done=done.append) is True
    assert hs.submit_turn(sd, 3, "", "", bank_id="b") is False  # empty turn is not queued
    # the first job is blocked on the gate, so nothing may have landed yet
    assert fake.sessions.appended == []
    gate.set()
    assert hs.flush(timeout=5) is True
    assert seen == [1, 2]
    assert [m[2][0].content.actual_instance for m in fake.sessions.appended] == ["u1", "u2"]
    assert done == [True, True]


def test_submit_turn_reports_a_failed_append(tmp_path: Path, monkeypatch) -> None:
    fake = _FakeClient()
    fake.sessions.fail = True
    monkeypatch.setattr(hs, "_client", lambda: fake)
    sd = _session(tmp_path)
    done: list[bool] = []
    assert hs.submit_turn(sd, 1, "u", "a", bank_id="b", on_done=done.append) is True
    assert hs.flush(timeout=5) is True
    assert done == [False]


def test_submit_turn_survives_a_raising_callback(tmp_path: Path, monkeypatch) -> None:
    fake = _FakeClient()
    monkeypatch.setattr(hs, "_client", lambda: fake)
    sd = _session(tmp_path)

    def boom(ok):
        raise RuntimeError("callback boom")

    assert hs.submit_turn(sd, 1, "u", "a", bank_id="b", on_done=boom) is True
    assert hs.flush(timeout=5) is True
    assert len(fake.sessions.appended) == 1


def test_flush_times_out_while_a_job_is_blocked(tmp_path: Path, monkeypatch) -> None:
    """A cold Hindsight daemon must not hang the caller: flush has a deadline."""
    import threading

    sd = _session(tmp_path)
    gate = threading.Event()
    monkeypatch.setattr(hs, "append_turn", lambda *a, **k: gate.wait(5))
    assert hs.submit_turn(sd, 1, "u", "a", bank_id="b") is True
    assert hs.flush(timeout=0.05) is False
    gate.set()
    assert hs.flush(timeout=5) is True
