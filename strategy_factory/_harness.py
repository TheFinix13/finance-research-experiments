"""Makes the lab harness (``h2026``) importable from the sibling ``harness2026`` folder.

The factory reuses the harness engine, cost model, data guards and trial ledger. It does
not copy them, so a fix in the lab reaches the factory.
"""
from __future__ import annotations

import sys
from pathlib import Path

HARNESS_DIR = Path(__file__).resolve().parent.parent / "harness2026"
REPO_ROOT = HARNESS_DIR.parent


def ensure_harness() -> None:
    try:
        import h2026  # noqa: F401
    except ImportError:
        if not HARNESS_DIR.exists():
            raise ImportError(f"harness2026 not found at {HARNESS_DIR}")
        sys.path.insert(0, str(HARNESS_DIR))
        import h2026  # noqa: F401


ensure_harness()
