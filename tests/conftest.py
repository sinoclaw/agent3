"""Make the repo self-contained for ``pytest`` (src layout + vendored harness2)."""

from __future__ import annotations

import os
import sys
from collections.abc import Iterator
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
for _p in (ROOT / "src", ROOT / "third_party" / "harness2"):
    _s = str(_p)
    if _s not in sys.path:
        sys.path.insert(0, _s)


import pytest  # noqa: E402


@pytest.fixture(autouse=True)
def _isolate_kill_switch(
    tmp_path_factory: pytest.TempPathFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The kill switch lives in $AGENT3_HOME — a paused gateway must never leak into tests."""
    monkeypatch.setenv("AGENT3_SWITCH_FILE", str(tmp_path_factory.mktemp("switch") / "switch.json"))


@pytest.fixture(autouse=True)
def _isolate_host_llm_credentials(
    tmp_path_factory: pytest.TempPathFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    """CI has no ~/.hermes and no LLM env vars — a test must never lean on the host's.

    Without this, a test that forgets to stub ``make_chat_model`` passes on the dev box
    (where ~/.hermes/config.yaml holds a DeepSeek key) and fails in CI.
    """
    monkeypatch.setenv("HERMES_HOME", str(tmp_path_factory.mktemp("hermes_home")))
    for var in (
        "AGENT3_HERMES_CONFIG",
        "AGENT3_HERMES_ENV",
        "AGENT3_LLM_BASE_URL",
        "AGENT3_LLM_API_KEY",
    ):
        monkeypatch.delenv(var, raising=False)


@pytest.fixture(autouse=True)
def _isolate_hindsight_sessions(monkeypatch: pytest.MonkeyPatch) -> None:
    """Tests must not write live Hindsight sessions or start embedded Hindsight."""
    monkeypatch.setenv("AGENT3_HINDSIGHT_SESSIONS", "0")
    monkeypatch.setenv("AGENT3_HINDSIGHT_EMBEDDED", "0")


@pytest.fixture(autouse=True)
def _isolate_host_agent3_home(
    tmp_path_factory: pytest.TempPathFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    """No test may read the host's ``~/.agent3`` (skills library, cron store, a2a peers…).

    ``user_skills_dir()`` is overlaid into every session workspace: with 24 skills installed on
    the dev box, ``/reload skills`` truncates the alphabetical list at 20 and
    ``test_reload_skills_rebuilds_agent`` looks for its own skill in vain — it passes in CI
    (empty home) and fails locally.  Same class of leak as the deployed gateway env file.
    """
    monkeypatch.setenv("AGENT3_HOME", str(tmp_path_factory.mktemp("agent3_home")))
    monkeypatch.delenv("AGENT3_SKILLS_DIR", raising=False)  # else it points at the host library


@pytest.fixture(autouse=True)
def _restore_environ_after_test() -> Iterator[None]:
    """No test may leak process env into the next one.

    ``cmd_doctor`` (and any code calling ``config.load_env_file``) writes the deployed
    gateway's env file straight into ``os.environ`` — on the dev box that is the live
    deployment's credentials, e.g. ``AGENT3_PROVIDER_DEEPSEEK_BASE_URL``, which then made
    ``tests/test_providers.py`` fail only in a full-suite run.  Snapshot and restore the
    whole environment around every test (the outer fixture: monkeypatch teardown runs first).
    """
    snapshot = dict(os.environ)
    yield
    os.environ.clear()
    os.environ.update(snapshot)
