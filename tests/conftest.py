"""Make the repo self-contained for ``pytest`` (src layout + vendored harness2)."""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
for _p in (ROOT / "src", ROOT / "third_party" / "harness2"):
    _s = str(_p)
    if _s not in sys.path:
        sys.path.insert(0, _s)
