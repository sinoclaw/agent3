"""infra edge coverage: config, http, obs, ledger, store."""

from __future__ import annotations

import json
import time
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest

from agent3.infra import config, http, ledger, obs, store

# ---- config -------------------------------------------------------------------


def test_config_paths_timeout_and_yaml_edges(tmp_path: Path, monkeypatch) -> None:
    assert config.a2a_token_file().name == "a2a_token"
    assert config.a2a_peers_file().name == "a2a_peers.json"
    assert config.a2a_token_file().parent == config.agent3_home()

    monkeypatch.setenv("AGENT3_APPROVAL_TIMEOUT", "abc")
    assert config.approval_timeout() == 300.0
    monkeypatch.setenv("AGENT3_APPROVAL_TIMEOUT", "-5")
    assert config.approval_timeout() == 300.0
    monkeypatch.setenv("AGENT3_APPROVAL_TIMEOUT", "12.5")
    assert config.approval_timeout() == 12.5

    assert config.load_yaml(tmp_path / "missing.yaml") == {}
    bad = tmp_path / "bad.yaml"
    bad.write_text("a: [1,", encoding="utf-8")
    assert config.load_yaml(bad) == {}
    lst = tmp_path / "list.yaml"
    lst.write_text("- 1\n- 2\n", encoding="utf-8")
    assert config.load_yaml(lst) == {}
    good = tmp_path / "good.yaml"
    good.write_text("channels: []\n", encoding="utf-8")
    assert config.load_yaml(good) == {"channels": []}


def test_hermes_dotenv_branches(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.delenv("MY_TEST_VAR", raising=False)
    monkeypatch.setenv("AGENT3_HERMES_ENV", str(tmp_path / "missing.env"))
    assert config.hermes_dotenv("MY_TEST_VAR") == ""

    env_file = tmp_path / ".env"
    env_file.write_text(
        "# comment\nexport A=1\nB = 2 \nNOEQUALS\nMY_TEST_VAR=hello\n", encoding="utf-8"
    )
    monkeypatch.setenv("AGENT3_HERMES_ENV", str(env_file))
    assert config.hermes_dotenv("A") == "1"
    assert config.hermes_dotenv("B") == "2"
    assert config.hermes_dotenv("MY_TEST_VAR") == "hello"
    assert config.hermes_dotenv("MISSING") == ""
    monkeypatch.setenv("MY_TEST_VAR", "from-env")
    assert config.hermes_dotenv("MY_TEST_VAR") == "from-env"


def test_gateway_config_validation_errors(tmp_path: Path) -> None:
    GC = config.GatewayConfig
    with pytest.raises(ValueError, match="mapping"):
        GC.from_mapping([1])
    with pytest.raises(ValueError, match="non-empty"):
        GC.from_mapping({"channels": []})
    with pytest.raises(ValueError, match="must be a mapping"):
        GC.from_mapping({"channels": ["x"]})
    with pytest.raises(ValueError, match="type is required"):
        GC.from_mapping({"channels": [{"id": "a"}]})
    with pytest.raises(ValueError, match="duplicate channel id"):
        GC.from_mapping({"channels": [{"type": "qq", "id": "x"}, {"type": "qq", "id": "x"}]})
    with pytest.raises(ValueError, match="config must be a mapping"):
        GC.from_mapping({"channels": [{"type": "qq", "config": "nope"}]})
    cfg = GC.from_mapping(
        {"channels": [{"type": "qq", "config": {}}, {"type": "tel", "id": 5, "tenant_id": 7}]}
    )
    assert cfg.channels[0].id is None and cfg.channels[1].tenant_id == "7"

    with pytest.raises(FileNotFoundError, match="gateway config not found"):
        GC.load(tmp_path / "nope.yaml")
    empty = tmp_path / "empty.yaml"
    empty.write_text("", encoding="utf-8")
    with pytest.raises(ValueError, match="empty or not valid YAML"):
        GC.load(empty)


# ---- http --------------------------------------------------------------------


def test_http_error_and_helper_edges(tmp_path: Path, monkeypatch) -> None:
    class FakeClient:
        def __init__(self, exc):  # noqa: ANN001
            self.exc = exc

        def __enter__(self):  # noqa: ANN204
            return self

        def __exit__(self, *a):  # noqa: ANN002
            return False

        def request(self, *a, **k):  # noqa: ANN002, ANN003, ANN202
            raise self.exc

    calls: list = []

    def client_for(exc):  # noqa: ANN001, ANN202
        def _factory(*a, **k):  # noqa: ANN002, ANN003
            calls.append(1)
            return FakeClient(exc)

        return _factory

    monkeypatch.setattr(httpx, "Client", client_for(httpx.TimeoutException("slow")))
    with pytest.raises(http.HttpError) as ei:
        http.request("POST", "http://x", retries=3, backoff=0.01)
    assert len(calls) == 1 and ei.value.cause is not None  # POST timeout not retried

    calls.clear()
    monkeypatch.setattr(httpx, "Client", client_for(httpx.UnsupportedProtocol("nope")))
    with pytest.raises(http.HttpError, match="UnsupportedProtocol"):
        http.request("GET", "http://x", retries=3)
    assert len(calls) == 1

    # helper accessors / data-uri helpers
    class Resp:
        headers = {"content-type": "image/png; charset=binary"}
        content = b"raw-bytes"
        text = "{}"

        def json(self):  # noqa: ANN201
            return {"ok": 1}

    monkeypatch.setattr(http, "get", lambda url, **kw: Resp())
    monkeypatch.setattr(http, "post", lambda url, **kw: Resp())
    assert http.get_json("http://x") == {"ok": 1}
    assert http.post_json("http://x") == {"ok": 1}
    raw, mime = http.fetch_bytes("http://x")
    assert raw == b"raw-bytes" and mime == "image/png"

    class Resp2:
        headers = {}

        content = b"z"
        text = ""

        def json(self):  # noqa: ANN201
            return {}

    monkeypatch.setattr(http, "get", lambda url, **kw: Resp2())
    assert http.fetch_bytes("http://x")[1] == "application/octet-stream"

    assert http.data_uri("QUJD", "image/png") == "data:image/png;base64,QUJD"
    assert http.decode_data_uri("data:image/png;base64,QUJD") == (b"ABC", "image/png")
    assert http.decode_data_uri("nonsense,QUJD")[1] == "application/octet-stream"
    assert http.decode_data_uri("data:;base64,QUJD") == (b"ABC", "application/octet-stream")

    dest = tmp_path / "sub" / "out.bin"
    out = http.save_bytes(dest, b"hello")
    assert out == dest and dest.read_bytes() == b"hello"


# ---- obs ----------------------------------------------------------------------


def test_obs_record_and_summarize_edges(tmp_path: Path, monkeypatch) -> None:
    token = obs.set_session_dir(tmp_path / "sess")
    assert obs.current_session_dir() == tmp_path / "sess"
    obs.record("turn", prompt_tokens=3, completion_tokens=4)
    obs.record("weird-kind", detail="x")
    obs.reset(token)
    assert obs.current_session_dir() is None
    orig_var = obs._session_dir  # noqa: SLF001
    try:
        obs._session_dir = SimpleNamespace(
            reset=lambda t: (_ for _ in ()).throw(ValueError("bad token"))
        )  # noqa: SLF001
        obs.reset(object())  # ValueError inside reset is swallowed
    finally:
        obs._session_dir = orig_var  # noqa: SLF001

    # guard scrub failure is swallowed and the event still lands
    token2 = obs.set_session_dir(tmp_path / "sess2")
    from agent3.core import guard

    monkeypatch.setattr(
        guard, "scrub_value", lambda v, **k: (_ for _ in ()).throw(RuntimeError("scrub fail"))
    )
    obs.record("turn", prompt_tokens=1)
    obs.reset(token2)

    # unwritable path (a file path) is swallowed
    f = tmp_path / "afile"
    f.write_text("x", encoding="utf-8")
    token3 = obs.set_session_dir(f)
    obs.record("turn")
    obs.reset(token3)

    # missing/unparseable events file
    assert obs.read_events(tmp_path / "nope") == []
    bad = tmp_path / "bad"
    bad.mkdir()
    (bad / obs.EVENTS_FILE).write_text(
        'not json\n[1,2]\n{"kind": "turn", "prompt_tokens": 2, "completion_tokens": 5}\n',
        encoding="utf-8",
    )
    summary = obs.summarize(bad)
    assert summary["events"] == 1 and summary["tokens"] == {
        "prompt_tokens": 2,
        "completion_tokens": 5,
    }

    assert obs.read_events(tmp_path / "sess")[0]["kind"] == "turn"
    s2 = obs.summarize(tmp_path / "sess")
    assert s2["counts"].get("weird-kind") == 1 and s2["tokens"]["prompt_tokens"] == 3


# ---- ledger -------------------------------------------------------------------


def test_ledger_git_failure_and_io_failure(tmp_path: Path, monkeypatch) -> None:
    ledger.repo_commit.cache_clear()
    monkeypatch.setattr(
        ledger.subprocess, "run", lambda *a, **k: (_ for _ in ()).throw(OSError("no git"))
    )
    assert ledger.repo_commit() is None
    assert ledger.repo_dirty() is None
    ledger.repo_commit.cache_clear()

    monkeypatch.setattr(
        ledger.store, "append_jsonl", lambda *a, **k: (_ for _ in ()).throw(OSError("disk"))
    )
    ledger.record(tmp_path, {"session": "s"})  # swallowed
    monkeypatch.setattr(
        ledger.store, "atomic_write_json", lambda *a, **k: (_ for _ in ()).throw(OSError("disk"))
    )
    ledger.write_manifest(tmp_path, {"session": "s"})  # swallowed

    entry = ledger.build_manifest(
        session="s",
        turn=1,
        model="m",
        security="off",
        workspace=tmp_path,
        prompt="p",
        usage={"prompt_tokens": 2, "completion_tokens": 3},
        cost_cny=0.01,
        elapsed_s=1.234,
        error="boom",
    )
    assert entry["error"] == "boom" and entry["cost_cny"] == 0.01


# ---- store --------------------------------------------------------------------


def test_store_read_and_load_edges(tmp_path: Path) -> None:
    f = tmp_path / "x.jsonl"
    f.write_text('\n{not json}\n[1,2]\n{"a": 1}\n', encoding="utf-8")
    assert store.read_jsonl(f) == [{"a": 1}]

    sdir = tmp_path / "sess"
    sdir.mkdir()
    assert store.load_messages(sdir) is None  # no file
    from langchain_core.messages import HumanMessage, messages_to_dict

    valid = messages_to_dict([HumanMessage(content="hi")])
    (sdir / store.HISTORY_FILE).write_text(
        json.dumps({"messages": "not-list"})
        + "\n"
        + json.dumps({"messages": valid})
        + "\n"
        + json.dumps({"messages": [{"bad": "row"}]})
        + "\n",
        encoding="utf-8",
    )
    msgs = store.load_messages(sdir)
    assert msgs and msgs[0].content == "hi"

    assert store.load_session_meta(sdir) == {}  # missing
    (sdir / store.SESSION_FILE).write_text("{bad", encoding="utf-8")
    assert store.load_session_meta(sdir) == {}
    (sdir / store.SESSION_FILE).write_text("[1, 2]", encoding="utf-8")
    assert store.load_session_meta(sdir) == {}


def test_prune_sessions_edges(tmp_path: Path) -> None:
    assert store.prune_sessions(tmp_path / "none", 5) == []
    assert store.prune_sessions(tmp_path, 0) == []

    root = tmp_path / "sessions"
    old = root / "old"
    fresh = root / "fresh"
    old.mkdir(parents=True)
    fresh.mkdir()
    (root / "stray.txt").write_text("x", encoding="utf-8")
    (old / "a.txt").write_text("x", encoding="utf-8")
    (fresh / "b.txt").write_text("x", encoding="utf-8")
    os_old = time.time() - 10 * 86400
    for p in [old / "a.txt", old]:
        import os

        os.utime(p, (os_old, os_old))
    # broken symlink inside old: stat raises OSError → skipped in scan
    (old / "broken").symlink_to(tmp_path / "nope-target")
    removed = store.prune_sessions(root, 1)
    assert removed == [old] and not old.exists() and fresh.exists()
