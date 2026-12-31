"""CLI ops: backup/import, logs/status/usage, prompt-size, completion."""

from __future__ import annotations

import json
import stat
import time
import zipfile
from pathlib import Path

from agent3 import cli
from agent3.core import backup as B
from agent3.core.turn_engine import TurnEngine
from agent3.tools.cron import CronStore


def _make_home(tmp_path: Path) -> tuple[Path, Path]:
    home = tmp_path / "home"
    (home / "sub").mkdir(parents=True)
    (home / "config.yaml").write_text("model: x\n", encoding="utf-8")
    (home / "providers.yaml").write_text("providers: {}\n", encoding="utf-8")
    (home / "a2a_token").write_text("SECRET-TOKEN", encoding="utf-8")
    (home / "webhook_token").write_text("WEBHOOK-TOKEN", encoding="utf-8")
    (home / "sub" / "nested.txt").write_text("hello", encoding="utf-8")
    (home / "cache").mkdir()
    (home / "cache" / "blob.bin").write_bytes(b"cached")
    (home / "broken_link").symlink_to(home / "config.yaml")
    runs = tmp_path / "runs" / "gateway_runs"
    (runs / "sessions" / "abc").mkdir(parents=True)
    (runs / "sessions" / "abc" / "events.jsonl").write_text(
        '{"ts":1,"kind":"turn"}\n', encoding="utf-8"
    )
    (runs / "ledger.jsonl").write_text('{"ts":1,"turns":1}\n', encoding="utf-8")
    return home, runs


def test_backup_verify_and_restore_roundtrip(tmp_path: Path) -> None:
    home, runs = _make_home(tmp_path)
    archive = tmp_path / "out" / "b.zip"
    res = B.create_backup(home, archive, runs=[runs])
    assert archive.is_file() and stat.S_IMODE(archive.stat().st_mode) == 0o600
    assert res["files"] == 5 and res["runs"] == 2
    assert res["skipped_secrets"] == ["a2a_token", "webhook_token"]
    assert res["skipped_cache_count"] == 1 and "broken_link" in res["skipped_symlinks"]
    sidecar = Path(res["sidecar"])
    assert sidecar.is_file() and res["sha256"] in sidecar.read_text(encoding="utf-8")
    with zipfile.ZipFile(archive) as zf:
        manifest = json.loads(zf.read("MANIFEST.json"))
        names = zf.namelist()
    assert manifest["format"] == B.BACKUP_FORMAT and manifest["version"] == 1
    assert "home/a2a_token" not in names and "home/cache/blob.bin" not in names
    assert "runs/gateway_runs/ledger.jsonl" in names
    assert {f["path"] for f in manifest["files"]} == set(names) - {"MANIFEST.json"}
    v = B.verify_archive(archive)
    assert v["checksum_verified"] and v["files"] == 5

    # restore into a fresh home + runs target
    home2 = tmp_path / "home2"
    runs2 = tmp_path / "runs2"
    r = B.restore_backup(archive, home2, runs_dir=runs2)
    assert r["files_restored"] == 5 and r["runs_files"] == 2
    assert (home2 / "config.yaml").read_text(encoding="utf-8") == "model: x\n"
    assert (home2 / "sub" / "nested.txt").read_text(encoding="utf-8") == "hello"
    assert not (home2 / "a2a_token").exists()  # excluded from backup
    assert (runs2 / "gateway_runs" / "ledger.jsonl").read_text(encoding="utf-8").startswith("{")
    # restoring again refuses existing files unless force
    try:
        B.restore_backup(archive, home2, runs_dir=runs2)
        raise AssertionError("expected conflict")
    except FileExistsError as exc:
        assert "already exist" in str(exc)
    r2 = B.restore_backup(archive, home2, runs_dir=runs2, force=True)
    assert r2["files_restored"] == 5
    # dry-run never writes
    home3 = tmp_path / "home3"
    dry = B.restore_backup(archive, home3, runs_dir=tmp_path / "runs3", dry_run=True)
    assert dry["dry_run"] and dry["files"] == 5 and not home3.exists()
    # runs skipped when --runs-dir missing
    home4 = tmp_path / "home4"
    rs = B.restore_backup(archive, home4)
    assert rs["runs_skipped"] == 2 and rs["home_files"] == 3

    # checksum mismatch rejects
    try:
        B.restore_backup(archive, tmp_path / "home5", sha256="0" * 64)
        raise AssertionError("expected checksum error")
    except ValueError as exc:
        assert "checksum mismatch" in str(exc)
    # tampered file with matching archive digest still caught by manifest hash
    bad = tmp_path / "bad.zip"
    with zipfile.ZipFile(archive) as zin, zipfile.ZipFile(bad, "w") as zout:
        for item in zin.infolist():
            data = zin.read(item.filename)
            if item.filename == "home/config.yaml":
                data = b"tampered\n"
            zout.writestr(item, data)
    try:
        B.verify_archive(bad)
        raise AssertionError("expected manifest mismatch")
    except ValueError as exc:
        assert "manifest mismatch" in str(exc)
    # unsafe path entry rejected
    unsafe = tmp_path / "unsafe.zip"
    with zipfile.ZipFile(unsafe, "w") as zf:
        zf.writestr(
            "MANIFEST.json",
            json.dumps(
                {
                    "format": B.BACKUP_FORMAT,
                    "version": 1,
                    "files": [{"path": "home/../evil", "sha256": "x", "size": 1, "mode": 0o600}],
                }
            ),
        )
    try:
        B.restore_backup(unsafe, tmp_path / "h6", force=True)
        raise AssertionError("expected unsafe path error")
    except ValueError as exc:
        assert "unsafe archive path" in str(exc)


def test_backup_include_secrets_and_cli(tmp_path: Path, capsys) -> None:
    home, _runs = _make_home(tmp_path)
    archive = tmp_path / "sec.zip"
    res = B.create_backup(home, archive, include_secrets=True, include_cache=True)
    assert res["secrets_included"] and not res["skipped_secrets"]
    # restore writes secret files 0600
    out_home = tmp_path / "h_sec"
    B.restore_backup(archive, out_home)
    tok = out_home / "a2a_token"
    assert tok.read_text(encoding="utf-8") == "SECRET-TOKEN"
    assert stat.S_IMODE(tok.stat().st_mode) == 0o600

    ok = cli.main(["backup", "--home", str(home), "--output", str(tmp_path / "cli.zip")])
    out = capsys.readouterr().out
    assert ok == 0 and "backup:" in out and "sha256:" in out and "skipped token files" in out
    ok2 = cli.main(["import", str(tmp_path / "cli.zip"), "--home", str(tmp_path / "imp"), "--json"])
    assert ok2 == 0 and json.loads(capsys.readouterr().out)["files_restored"] == 3
    # conflict → exit 1 on stderr
    bad = cli.main(["import", str(tmp_path / "cli.zip"), "--home", str(tmp_path / "imp")])
    assert bad == 1 and "already exist" in capsys.readouterr().err
    # corrupt archive checksum → exit 1
    arch = tmp_path / "cli.zip"
    arch.write_bytes(b"not a zip")
    fail = cli.main(["import", str(arch), "--home", str(tmp_path / "h9")])
    assert fail == 1 and "failed" in capsys.readouterr().err


def test_logs_cli(tmp_path: Path, capsys) -> None:
    out = tmp_path / "gw"
    sd = out / "sessions" / "abc123"
    sd.mkdir(parents=True)
    (sd / "manifest.json").write_text(json.dumps({"session": "qq-main:u1"}))
    rows = [
        {"ts": 1000.0, "kind": "turn", "turn": 1, "cost_cny": 0.1},
        {"ts": 1001.0, "kind": "tool", "tool": "read_file"},
        {"ts": 1002.0, "kind": "turn", "turn": 2, "cost_cny": 0.2},
        {"ts": 1003.0, "kind": "approval", "tool": "execute"},
    ]
    (sd / "events.jsonl").write_text(
        "\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8"
    )
    assert cli.main(["logs", "--output", str(out), "--json", "--limit", "2"]) == 0
    got = json.loads(capsys.readouterr().out)
    assert [r["kind"] for r in got] == ["turn", "approval"]
    assert got[0]["session"] == "qq-main:u1" and got[0]["turn"] == 2
    assert cli.main(["logs", "--output", str(out), "--kind", "tool", "--json"]) == 0
    only_tool = json.loads(capsys.readouterr().out)
    assert len(only_tool) == 1 and only_tool[0]["tool"] == "read_file"
    assert (
        cli.main(
            [
                "logs",
                "--output",
                str(out),
                "--session",
                "qq-main:u1",
                "--grep",
                "approval",
                "--json",
            ]
        )
        == 0
    )
    assert len(json.loads(capsys.readouterr().out)) == 1
    assert cli.main(["logs", "--output", str(out), "--limit", "2"]) == 0
    text = capsys.readouterr().out
    assert "approval" in text and "qq-main:u1" in text and "tool=" in text
    assert cli.main(["logs", "--output", str(tmp_path / "empty"), "--json"]) == 0
    assert json.loads(capsys.readouterr().out) == []
    assert cli.main(["logs", "--output", str(tmp_path / "empty")]) == 0
    assert "(no events)" in capsys.readouterr().out


def test_status_cli(tmp_path: Path, capsys, monkeypatch) -> None:
    home = tmp_path / "home"
    home.mkdir()
    store = CronStore(home / "cron.json")
    job = store.add("every 30m", "check", "qq-main:u1", label="t")
    out = tmp_path / "gw"
    (out / "sessions" / "s1").mkdir(parents=True)
    # midday today: ``time.time() - 10`` crossed midnight when the suite ran at 00:00 and
    # made ``today_turns`` count one row instead of two
    lt = time.localtime()
    noon = time.mktime((lt.tm_year, lt.tm_mon, lt.tm_mday, 12, 0, 0, 0, 0, -1))
    rows = [
        {
            "ts": noon,
            "session": "s1",
            "model": "m1",
            "prompt_tokens": 5,
            "completion_tokens": 2,
            "cost_cny": 0.05,
            "tool_calls": 1,
        },
        {
            "ts": noon + 5,
            "session": "s1",
            "model": "m1",
            "prompt_tokens": 3,
            "completion_tokens": 1,
            "cost_cny": 0.02,
            "tool_calls": 0,
            "error": "boom",
        },
    ]
    (out / "ledger.jsonl").write_text(
        "\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8"
    )
    monkeypatch.setenv("AGENT3_CRON_FILE", str(home / "cron.json"))
    monkeypatch.setattr("agent3.infra.config.cron_file", lambda: home / "cron.json")
    assert cli.main(["status", "--home", str(home), "--output", str(out), "--json"]) == 0
    data = json.loads(capsys.readouterr().out)
    assert data["home"] == str(home)
    assert data["cron"]["total"] == 1 and data["cron"]["enabled"] == 1
    assert data["cron"]["next"]["id"] == job.id
    assert data["sessions"] == 1
    assert data["ledger"]["turns"] == 2 and data["ledger"]["errors"] == 1
    assert abs(data["ledger"]["cost_cny"] - 0.07) < 1e-9
    assert data["ledger"]["today_turns"] == 2
    assert "paused" in data and "model" in data
    assert cli.main(["status", "--home", str(home), "--output", str(out)]) == 0
    txt = capsys.readouterr().out
    assert "gateway switch:" in txt and "cron: 1 job(s)" in txt and "turns=2" in txt


def test_usage_cli(tmp_path: Path, capsys) -> None:
    out = tmp_path / "gw"
    out.mkdir()
    now = time.time()
    rows = [
        {
            "ts": now - 30,
            "session": "s1",
            "model": "m1",
            "prompt_tokens": 10,
            "completion_tokens": 5,
            "cost_cny": 0.10,
            "tool_calls": 2,
        },
        {
            "ts": now - 20,
            "session": "s2",
            "model": "m2",
            "prompt_tokens": 20,
            "completion_tokens": 10,
            "cost_cny": 0.30,
            "tool_calls": 1,
            "error": "x",
        },
        {
            "ts": now - 8 * 86400,
            "session": "s1",
            "model": "m1",
            "prompt_tokens": 1,
            "completion_tokens": 1,
            "cost_cny": 0.99,
            "tool_calls": 0,
        },
    ]
    (out / "ledger.jsonl").write_text(
        "\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8"
    )
    assert cli.main(["usage", "--output", str(out), "--days", "7", "--json"]) == 0
    data = json.loads(capsys.readouterr().out)
    assert data["rows"] == 2 and data["total"]["turns"] == 2
    assert abs(data["total"]["cost_cny"] - 0.40) < 1e-9
    assert data["total"]["errors"] == 1
    assert data["by_model"]["m2"]["cost_cny"] == 0.30
    assert data["by_model"]["m1"]["turns"] == 1
    assert sum(b["turns"] for b in data["by_day"].values()) == 2
    assert data["sessions"]["s2"]["cost_cny"] == 0.30
    assert (
        cli.main(["usage", "--output", str(out), "--days", "30", "--session", "s1", "--json"]) == 0
    )
    d2 = json.loads(capsys.readouterr().out)
    assert d2["rows"] == 2 and abs(d2["total"]["cost_cny"] - 1.09) < 1e-9
    assert cli.main(["usage", "--output", str(out), "--days", "7"]) == 0
    txt = capsys.readouterr().out
    assert "usage: 2 turns" in txt and "model m2:" in txt and "session s1" in txt
    assert cli.main(["usage", "--output", str(tmp_path / "none")]) == 0
    assert "(no usage rows)" in capsys.readouterr().out


def test_prompt_size_cli(tmp_path: Path, capsys) -> None:
    ws = tmp_path / "ws"
    (ws / "skills" / "s1").mkdir(parents=True)
    (ws / "systemprompt.md").write_text("SYSTEM PROMPT\n", encoding="utf-8")
    (ws / "skills" / "s1" / "SKILL.md").write_text("skill body\n", encoding="utf-8")
    eng = TurnEngine(model="m", output_dir=tmp_path / "out")
    key = "s:ps"
    sd = eng.session_dir(key)
    sd.mkdir(parents=True)
    (sd / "messages.jsonl").write_text(
        json.dumps(
            {
                "v": 1,
                "ts": 1,
                "messages": [
                    {"type": "human", "data": {"content": "hi"}},
                    {"type": "ai", "data": {"content": "hello"}},
                ],
            }
        )
        + "\n",
        encoding="utf-8",
    )
    (sd / "goal.json").write_text(json.dumps({"text": "finish it", "created_at": 1000, "turns": 2}))
    assert (
        cli.main(
            [
                "prompt-size",
                "--workspace",
                str(ws),
                "--output",
                str(tmp_path / "out"),
                "--session",
                key,
                "--message",
                "hello",
                "--json",
            ]
        )
        == 0
    )
    data = json.loads(capsys.readouterr().out)
    comps = {c["name"]: c for c in data["components"]}
    assert comps["system_prompt"]["bytes"] > 0
    assert comps["history"]["bytes"] > 0 and data["history"]["messages"] == 2
    assert data["history"]["by_role"]["user"] > 0
    assert comps["goal"]["bytes"] > 0
    assert comps["user_message"]["bytes"] == 5
    assert data["total_bytes"] == sum(c["bytes"] for c in data["components"])
    assert any(f["path"] == "systemprompt.md" for f in data["workspace_files"])
    assert "tool schemas" in data["not_included"][0]
    assert cli.main(["prompt-size", "--workspace", str(ws), "--message", "hi"]) == 0
    txt = capsys.readouterr().out
    assert "system_prompt" in txt and "top workspace files" in txt and "not included" in txt
    bad = cli.main(["prompt-size", "--session", key, "--output", str(tmp_path / "out")])
    # session workspace doesn't exist → error rc 2
    assert bad == 2


def test_completion_cli(capsys) -> None:
    assert cli.main(["completion", "bash"]) == 0
    bash = capsys.readouterr().out
    assert "complete -F" in bash and "agent3" in bash and "gateway" in bash and "backup" in bash
    assert cli.main(["completion", "zsh"]) == 0
    zsh = capsys.readouterr().out
    assert zsh.startswith("#compdef agent3") and "prompt-size" in zsh
    assert cli.main(["completion", "fish"]) == 0
    fish = capsys.readouterr().out
    assert "complete -c agent3" in fish and "-a status" in fish and "-a import" in fish
    assert all(name in bash for name in ("logs", "status", "usage", "prompt-size", "completion"))
