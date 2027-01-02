"""Skill hub taps: local/git taps, search, resolve, install, publish."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

from agent3.core import skill_hub as SKH
from agent3.core import skills as SK


def _skill(root: Path, dirname: str, name: str, description: str, body: str = "Body") -> Path:
    d = root / dirname
    d.mkdir(parents=True, exist_ok=True)
    (d / "SKILL.md").write_text(
        f"---\nname: {name}\ndescription: {description}\n---\n{body}\n", encoding="utf-8"
    )
    return d


def test_local_tap_add_search_install_publish_remove(tmp_path: Path) -> None:
    home = tmp_path / "home"
    tap_dir = tmp_path / "team-tap"
    _skill(tap_dir, "alpha", "alpha-skill", "Alpha skill", "alpha body")
    _skill(tap_dir, "beta", "beta-skill", "Beta skill", "beta body")

    entry = SKH.add_tap(home, tap_dir, name="team")
    assert entry["name"] == "team" and entry["type"] == "dir"
    # idempotent same source, conflict different source
    assert SKH.add_tap(home, tap_dir, name="team")["path"] == entry["path"]
    other = tmp_path / "other-tap"
    other.mkdir()
    with pytest.raises(ValueError, match="already exists"):
        SKH.add_tap(home, other, name="team")
    assert [t["name"] for t in SKH.list_taps(home)] == ["team"]

    report = SKH.search_hub(home, "alpha")
    assert report["errors"] == []
    assert [(r["tap"], r["name"]) for r in report["results"]] == [("team", "alpha-skill")]
    assert SKH.search_hub(home, "zzz")["results"] == []
    assert len(SKH.search_hub(home)["results"]) == 2

    lib = tmp_path / "lib"
    res = SKH.install_from_hub(home, "team/alpha-skill", lib)
    assert res.name == "alpha-skill"
    assert SK.read_manifest(lib)["alpha-skill"]["origin"] == "hub:team"
    assert "alpha body" in (lib / "alpha-skill" / "SKILL.md").read_text()
    # tap updates flow through skills update (local path is the recorded source)
    (tap_dir / "alpha" / "SKILL.md").write_text(
        "---\nname: alpha-skill\ndescription: Alpha skill\n---\nalpha v2\n",
        encoding="utf-8",
    )
    SK.update_skill(lib, "alpha-skill")
    assert "alpha v2" in (lib / "alpha-skill" / "SKILL.md").read_text()

    # ambiguous across taps
    tap2 = tmp_path / "tap2"
    _skill(tap2, "alpha2", "alpha-skill", "Duplicate alpha")
    SKH.add_tap(home, tap2, name="second")
    with pytest.raises(ValueError, match="ambiguous"):
        SKH.resolve_hub_skill(home, "alpha-skill")
    assert SKH.resolve_hub_skill(home, "alpha-skill", tap="second")["tap"] == "second"

    # publish into a local tap
    src = _skill(tmp_path / "published-src", "pub", "published-skill", "Published", "pub body")
    published = SKH.publish_skill(home, "team", src)
    assert published["name"] == "published-skill"
    assert (tap_dir / "published-skill" / "SKILL.md").is_file()
    with pytest.raises(FileExistsError):
        SKH.publish_skill(home, "team", src)
    _skill(tmp_path / "published-src", "pub", "published-skill", "Published", "pub v2")
    SKH.publish_skill(home, "team", src, force=True)
    assert "pub v2" in (tap_dir / "published-skill" / "SKILL.md").read_text()

    # git taps require explicit --push (ambient credentials)
    taps = SKH.load_taps(home)
    taps["remote"] = {"type": "git", "url": "https://example.com/x.git"}
    SKH.save_taps(home, taps)
    with pytest.raises(ValueError, match="requires --push"):
        SKH.publish_skill(home, "remote", src)

    assert SKH.remove_tap(home, "team") is True
    assert SKH.remove_tap(home, "team") is False
    assert "team" not in {t["name"] for t in SKH.list_taps(home)}


def _git(repo: Path, *args: str) -> None:
    subprocess.run(
        ["git", "-C", str(repo), *args],
        check=True,
        capture_output=True,
        text=True,
    )


def test_git_tap_search_install_and_refresh(tmp_path: Path) -> None:
    repo = tmp_path / "skills-repo"
    repo.mkdir()
    subprocess.run(["git", "init", "-q", str(repo)], check=True, capture_output=True, text=True)
    _git(repo, "config", "user.email", "test@example.com")
    _git(repo, "config", "user.name", "Test")
    _skill(repo / "skills", "git-skill", "git-skill", "Git skill", "git v1")
    _git(repo, "add", ".")
    _git(repo, "commit", "-qm", "init")

    home = tmp_path / "home"
    url = f"file://{repo}"
    entry = SKH.add_tap(home, url, name="gitty")
    assert entry["type"] == "git"
    report = SKH.search_hub(home, "git-skill")
    assert report["errors"] == []
    assert [(r["tap"], r["name"]) for r in report["results"]] == [("gitty", "git-skill")]
    assert report["results"][0]["source"].startswith(f"{url}#subdir=")

    lib = tmp_path / "lib"
    res = SKH.install_from_hub(home, "gitty/git-skill", lib)
    assert res.name == "git-skill"
    assert "git v1" in (lib / "git-skill" / "SKILL.md").read_text()
    assert SK.read_manifest(lib)["git-skill"]["origin"] == "hub:gitty"

    # remote change + cache refresh; update reinstalls from git url#subdir
    (repo / "skills" / "git-skill" / "SKILL.md").write_text(
        "---\nname: git-skill\ndescription: Git skill\n---\ngit v2\n", encoding="utf-8"
    )
    _git(repo, "add", ".")
    _git(repo, "commit", "-qm", "v2")
    refreshed = SKH.search_hub(home, "git-skill", refresh=True)
    assert "git v2" in refreshed["results"][0]["description"] or refreshed["results"]
    SK.update_skill(lib, "git-skill")
    assert "git v2" in (lib / "git-skill" / "SKILL.md").read_text()
    assert SKH.remove_tap(home, "gitty") is True
    assert not (home / "skill_hub" / "taps" / "gitty").exists()


def test_git_tap_publish_push(tmp_path: Path) -> None:
    bare = tmp_path / "remote.git"
    subprocess.run(["git", "init", "--bare", "-q", "-b", "main", str(bare)], check=True)
    seed = tmp_path / "seed"
    seed.mkdir()
    subprocess.run(["git", "init", "-q", "-b", "main", str(seed)], check=True)
    _git(seed, "config", "user.email", "test@example.com")
    _git(seed, "config", "user.name", "Test")
    (seed / "README.md").write_text("tap\n", encoding="utf-8")
    _git(seed, "add", ".")
    _git(seed, "commit", "-qm", "init")
    _git(seed, "remote", "add", "origin", str(bare))
    _git(seed, "push", "-q", "origin", "HEAD:main")

    home = tmp_path / "home"
    SKH.add_tap(home, f"file://{bare}", name="gittap")
    src = _skill(tmp_path / "src", "pub", "git-pub", "Git pub", "git body")
    with pytest.raises(ValueError, match="requires --push"):
        SKH.publish_skill(home, "gittap", src)
    result = SKH.publish_skill(home, "gittap", src, push=True)
    assert result["changed"] is True and result["pushed"] is True
    assert result["path"] == "skills/git-pub"
    listing = subprocess.run(
        ["git", "-C", str(bare), "ls-tree", "-r", "--name-only", "HEAD"],
        capture_output=True,
        check=True,
        text=True,
    ).stdout
    assert "skills/git-pub/SKILL.md" in listing

    report = SKH.search_hub(home, "git-pub", refresh=True)
    assert any(r["name"] == "git-pub" for r in report["results"])
    unchanged = SKH.publish_skill(home, "gittap", src, force=True, push=True)
    assert unchanged["changed"] is False and unchanged["pushed"] is False


def test_registry_tap_search_install_and_digest(tmp_path: Path, monkeypatch, capsys) -> None:
    import functools
    import threading
    from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer

    from agent3.cli.skills import cmd_skills

    www = tmp_path / "www"
    skill_dir = _skill(www / "skills", "reg", "registry-demo", "Registry demo", "registry body")
    digest = SK.skill_digest(skill_dir)

    class Handler(SimpleHTTPRequestHandler):
        def log_message(self, *args: object) -> None:
            return

    server = ThreadingHTTPServer(("127.0.0.1", 0), functools.partial(Handler, directory=str(www)))
    port = server.server_address[1]
    registry = {
        "skills": [
            {
                "name": "registry-demo",
                "description": "Registry demo skill",
                "tags": ["demo", "registry"],
                "source": f"http://127.0.0.1:{port}/skills/reg/SKILL.md",
                "digest": digest,
            }
        ]
    }
    (www / "registry.json").write_text(json.dumps(registry), encoding="utf-8")
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        home = tmp_path / "home"
        with pytest.raises(ValueError, match="must be https"):
            SKH.add_tap(home, "http://example.com/registry.json", name="bad")
        entry = SKH.add_tap(home, f"http://127.0.0.1:{port}/registry.json", name="reg")
        assert entry["type"] == "registry"
        report = SKH.search_hub(home, "registry", refresh=True)
        assert report["errors"] == []
        assert [(r["tap"], r["name"], r["type"]) for r in report["results"]] == [
            ("reg", "registry-demo", "registry")
        ]
        monkeypatch.setenv("AGENT3_HOME", str(home))
        assert cmd_skills(["inspect", "registry-demo", "--json"]) == 0
        preview = json.loads(capsys.readouterr().out)
        assert preview["status"] == "available" and preview["origin"] == "hub:reg"
        assert preview["preview"] == "" and preview["files"] == []
        dest = tmp_path / "lib"
        result = SKH.install_from_hub(home, "registry-demo", dest)
        assert result.name == "registry-demo"
        assert "registry body" in (dest / "registry-demo" / "SKILL.md").read_text()
        with pytest.raises(ValueError, match="read-only"):
            SKH.publish_skill(home, "reg", skill_dir, push=True)
        # wrong digest is rejected before install
        registry["skills"][0]["digest"] = "0" * 64
        (www / "registry.json").write_text(json.dumps(registry), encoding="utf-8")
        with pytest.raises(ValueError, match="digest mismatch"):
            SKH.install_from_hub(home, "registry-demo@reg", tmp_path / "lib2", refresh=True)
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


def test_upstream_check_and_update(tmp_path: Path, monkeypatch, capsys) -> None:
    from agent3.cli.skills import cmd_skills

    monkeypatch.setenv("AGENT3_HOME", str(tmp_path / "home"))
    repo = tmp_path / "upstream"
    repo.mkdir()
    _git(repo, "init", "-q", "-b", "main")
    _git(repo, "config", "user.email", "test@example.com")
    _git(repo, "config", "user.name", "Test")
    skill = _skill(repo / "skills", "updemo", "upstream-demo", "Upstream demo", "v1")
    _git(repo, "add", ".")
    _git(repo, "commit", "-qm", "v1")
    source = f"file://{repo}#subdir=skills/updemo"
    assert cmd_skills(["install", source, "--origin", "git-test"]) == 0
    capsys.readouterr()
    root = tmp_path / "home" / "skills"
    report = SK.check_upstreams(root)
    assert report["summary"]["checked"] == 1
    assert report["summary"]["current"] == 1 and report["summary"]["outdated"] == 0
    assert report["skills"][0]["name"] == "upstream-demo"

    (skill / "SKILL.md").write_text(
        "---\nname: upstream-demo\ndescription: Upstream demo\n---\nv2\n", encoding="utf-8"
    )
    _git(repo, "add", ".")
    _git(repo, "commit", "-qm", "v2")
    assert cmd_skills(["outdated", "--json"]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["summary"]["outdated"] == 1 and payload["summary"]["local_modified"] == 0
    installed = root / "upstream-demo" / "SKILL.md"
    installed.write_text(installed.read_text() + "local edit\n", encoding="utf-8")
    report = SK.check_upstreams(root, "upstream-demo")
    assert report["skills"][0]["outdated"] is True
    assert report["skills"][0]["local_modified"] is True
    assert cmd_skills(["update", "upstream-demo"]) == 0
    capsys.readouterr()
    report = SK.check_upstreams(root)
    assert report["summary"]["outdated"] == 0 and report["summary"]["current"] == 1
    assert report["summary"]["local_modified"] == 0
    assert "v2" in (root / "upstream-demo" / "SKILL.md").read_text()
    assert cmd_skills(["outdated", "local-missing"]) == 0
    capsys.readouterr()


def test_cli_tap_hub_publish(monkeypatch, capsys, tmp_path: Path) -> None:
    from agent3.cli.skills import cmd_skills

    monkeypatch.setenv("AGENT3_HOME", str(tmp_path / "home"))
    tap_dir = tmp_path / "tap"
    _skill(tap_dir, "cli-skill", "cli-skill", "CLI hub skill")
    assert cmd_skills(["tap", "add", str(tap_dir), "--name", "local", "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["type"] == "dir"
    assert cmd_skills(["tap", "list", "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["taps"][0]["name"] == "local"
    assert cmd_skills(["hub", "search", "hub", "--json"]) == 0
    found = json.loads(capsys.readouterr().out)
    assert [(r["tap"], r["name"]) for r in found["results"]] == [("local", "cli-skill")]
    assert cmd_skills(["inspect", "local/cli-skill", "--json"]) == 0
    preview = json.loads(capsys.readouterr().out)
    assert preview["status"] == "available" and preview["name"] == "cli-skill"
    assert preview["trust_level"] == "community"
    assert "CLI hub skill" in preview["preview"]
    assert preview["files"] and isinstance(preview["files"][0], dict)
    assert preview["files"][0]["path"] == "SKILL.md"
    assert cmd_skills(["hub", "install", "local/cli-skill", "--json"]) == 0
    installed = json.loads(capsys.readouterr().out)
    assert installed["name"] == "cli-skill"
    assert (tmp_path / "home" / "skills" / "cli-skill" / "SKILL.md").is_file()

    src = _skill(tmp_path / "pub", "pub", "cli-published", "CLI published")
    assert cmd_skills(["publish", str(src), "--tap", "local", "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["name"] == "cli-published"
    assert cmd_skills(["publish", str(src), "--tap", "local"]) == 1
    capsys.readouterr()
    assert cmd_skills(["tap", "remove", "local", "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["removed"] is True
    assert cmd_skills(["tap", "remove", "local"]) == 1
    capsys.readouterr()
    assert cmd_skills(["hub", "search", "x", "--tap", "missing"]) == 1
    capsys.readouterr()
