"""agent³ — Harness² × deepagents.

Brand: **agent³** (written as ``agent3`` in ASCII).  The name is arithmetic:
Harness² (squared) applied to one agent gives agent³ (cubed).
"""

from __future__ import annotations

import sys as _sys
from pathlib import Path as _Path

# The vendored Harness² tree lives next to the checkout (third_party/harness2).
# Make it importable for `agent3` without requiring PYTHONPATH to be set (systemd
# units and tests do set it; a plain `pip install -e .` console script does not).
_VENDORED = _Path(__file__).resolve().parents[2] / "third_party" / "harness2"
if _VENDORED.is_dir() and str(_VENDORED) not in _sys.path:
    _sys.path.insert(0, str(_VENDORED))

__all__ = ["BRAND", "SLUG", "__version__"]

__version__ = "0.140.0"

#: Display brand (use this in user-facing text).
BRAND = "agent³"
#: ASCII identifier (packages, CLI binaries, env vars).
SLUG = "agent3"
