import numpy as np
import pytest

from conftest import walk_bars
from h2026.costs import CostModel
from h2026.crosscheck import reference_exit_compare, vectorbt_pnl_compare
from h2026.engine import Order, Strategy, run_engine
from h2026.instruments import HOURS_24_7, get_spec
from h2026.strategies import Breakout


class Alternating(Strategy):
    """Enters every 7 bars with a rotating side, stop and target (exercises every exit type)."""
    def on_bar(self, bar, ctx):
        if ctx.position is not None:
            return Order.close() if ctx.position.bars_held >= 9 else None
        if bar.index % 7 == 0:
            return Order.enter(1 if (bar.index // 7) % 2 else -1, 0.006, 0.009 if bar.index % 3 else None)


@pytest.mark.parametrize("symbol,seed", [("EURUSD", 1), ("USDCAD", 2)])
def test_engine_trades_match_the_reference_scan(symbol, seed):
    spec = get_spec(symbol).with_(hours=HOURS_24_7)
    d = walk_bars(4000, seed=seed, tf="H4", vol=0.004, symbol=symbol, start=1.3 if symbol == "USDCAD" else 1.1)
    cm = CostModel()
    for strat in (Alternating(), Breakout(20)):
        r = run_engine(d, strat, spec, cm, risk_usd=100)
        assert len(r.trades) > 30
        res = reference_exit_compare(d, r.trades, spec, cm)
        assert res["ok"], res["first_mismatches"]
        assert res["level_exits_checked"] > 10


def test_reference_scan_catches_a_planted_engine_error():
    spec = get_spec("EURUSD").with_(hours=HOURS_24_7)
    d = walk_bars(2000, seed=3, tf="H4", vol=0.004)
    cm = CostModel()
    r = run_engine(d, Alternating(), spec, cm, risk_usd=100)
    bad = [t for t in r.trades]
    i = next(k for k, t in enumerate(bad) if t.exit_reason == "stop")
    bad[i].exit_chart += 1e-4
    assert not reference_exit_compare(d, bad, spec, cm)["ok"]


@pytest.mark.parametrize("symbol", ["EURUSD", "USDCAD"])
def test_vectorbt_agrees_with_engine_pnl(symbol):
    pytest.importorskip("vectorbt")
    spec = get_spec(symbol).with_(hours=HOURS_24_7)
    d = walk_bars(1500, seed=4, tf="H4", vol=0.004, symbol=symbol, start=1.3 if symbol == "USDCAD" else 1.1)
    r = run_engine(d, Alternating(), spec, CostModel(), risk_usd=100)
    res = vectorbt_pnl_compare(d, r.trades, spec)
    assert res["n_trades"] > 20 and res["ok"], res
    assert res["max_abs_diff_usd"] < 1e-3 and res["total_vectorbt_usd"] == pytest.approx(res["total_engine_usd"], abs=0.01)
