"""Make the repo self-contained for ``pytest`` (src layout + vendored harness2)."""

from __future__ import annotations

import sys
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
