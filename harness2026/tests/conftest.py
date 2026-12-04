import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

from h2026.data import BarData, TF_SECONDS  # noqa: E402
from h2026.instruments import HOURS_24_7, get_spec  # noqa: E402

T0 = int(pd.Timestamp("2024-01-02", tz="UTC").timestamp())


def make_bars(opens, highs, lows, closes, tf="H1", symbol="EURUSD", t0=T0):
    n = len(opens)
    step = TF_SECONDS[tf]
    return BarData(symbol, tf, step, np.arange(n, dtype=np.int64) * step + t0,
                   np.asarray(opens, float), np.asarray(highs, float),
                   np.asarray(lows, float), np.asarray(closes, float), np.full(n, 100.0))


def walk_bars(n=600, seed=0, tf="H4", symbol="EURUSD", start=1.10, vol=0.0012, t0=T0):
    """Random-walk OHLC with no structure."""
    rng = np.random.default_rng(seed)
    c = start * np.exp(np.cumsum(rng.normal(0, vol, n)))
    o = np.concatenate([[start], c[:-1]]) * np.exp(rng.normal(0, vol / 4, n))
    hi = np.maximum(o, c) * np.exp(np.abs(rng.normal(0, vol / 2, n)))
    lo = np.minimum(o, c) * np.exp(-np.abs(rng.normal(0, vol / 2, n)))
    return make_bars(o, hi, lo, c, tf=tf, symbol=symbol, t0=t0)


@pytest.fixture
def eur():
    """EURUSD spec open 24/7 so synthetic bars never fall on a closed hour."""
    return get_spec("EURUSD").with_(hours=HOURS_24_7)


@pytest.fixture
def zero_cost():
    from h2026.costs import CostModel
    return CostModel(spread_tables={"EURUSD": {h: 0.0 for h in range(24)}},
                     slippage_pips={"EURUSD": 0.0})


@pytest.fixture(autouse=True)
def _tests_run_unguarded(monkeypatch):
    """Tests use synthetic files, so they run inside the TEST-ONLY unguarded context and never pick
    up the repository's real manifest by accident. Tests of the guards themselves use ``guarded``."""
    from h2026.data import unguarded
    with unguarded():
        yield


@pytest.fixture
def guarded(monkeypatch):
    """Leave the unguarded test context: the real fail-closed behaviour."""
    from h2026 import data as _d
    monkeypatch.delenv("H2026_DATA_TRUST", raising=False)
    monkeypatch.delenv("H2026_BURNT_SPANS", raising=False)
    token = _d._UNGUARDED.set(False)
    yield
    _d._UNGUARDED.reset(token)


@pytest.fixture(autouse=True)
def _no_ambient_trust_manifest(monkeypatch):
    """Tests use synthetic files: never pick up the repository's real data_trust.json by accident."""
    monkeypatch.setenv("H2026_DATA_TRUST", str(ROOT / "tests" / "_no_such_trust_file.json"))
    monkeypatch.setenv("H2026_BURNT_SPANS", str(ROOT / "tests" / "_no_such_burnt_file.json"))
