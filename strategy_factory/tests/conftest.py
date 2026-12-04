import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "harness2026"))

import pytest  # noqa: E402

from h2026.data import unguarded  # noqa: E402


@pytest.fixture(autouse=True)
def _unguarded_data():
    """Tests use synthetic bars, so the harness data guards are switched off for them only."""
    with unguarded():
        yield
