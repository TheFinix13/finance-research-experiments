import json

import pytest

from conftest import make_bars
from h2026.costs import CostModel, default_hour_table
from h2026.engine import Order, Strategy, run_engine
from h2026.instruments import HOURS_24_7, get_spec


def test_default_table_is_placeholder_and_peaks_at_rollover():
    spec = get_spec("EURUSD")
    t = default_hour_table(spec)
    assert len(t) == 24 and t[22] == max(t.values()) and t[13] < t[3]
    cm = CostModel()
    assert not cm.measured and "PLACEHOLDER" in cm.describe()


def test_intraday_spread_uses_fill_hour_daily_uses_mean():
    spec = get_spec("EURUSD")
    cm = CostModel(spread_tables={"EURUSD": {h: float(h) for h in range(24)}})
    t13 = 13 * 3600
    assert cm.spread_pips(spec, t13, 3600) == 13.0
    assert cm.spread_pips(spec, t13 + 86400 * 5, 14400) == 13.0
    assert cm.spread_pips(spec, t13, 86400) == pytest.approx(11.5)
    assert cm.spread_price(spec, t13, 3600) == pytest.approx(13 * 0.0001)


def test_multiplier_scales_spread_and_slippage():
    spec = get_spec("EURUSD")
    cm = CostModel()
    c2 = cm.with_multiplier(2.0)
    assert c2.spread_pips(spec, 0, 3600) == pytest.approx(2 * cm.spread_pips(spec, 0, 3600))
    assert c2.slippage_price(spec) == pytest.approx(2 * cm.slippage_price(spec))


def test_from_json_measured_table(tmp_path):
    f = tmp_path / "m.json"
    f.write_text(json.dumps({"source": "mt5_demo_log:2026-12-01", "measured": True,
                             "spreads": {"EURUSD": {str(h): 0.5 for h in range(24)}},
                             "slippage_pips": {"EURUSD": 0.1},
                             "commission_per_lot_per_side": {"EURUSD": 3.5}}))
    cm = CostModel.from_json(f)
    spec = get_spec("EURUSD")
    assert cm.measured and cm.spread_pips(spec, 0, 3600) == 0.5
    assert cm.slippage_price(spec) == pytest.approx(1e-5) and cm.commission_per_side(spec) == 3.5
    assert "MEASURED" in cm.describe() and "mt5_demo_log" in cm.describe()


def test_engine_charges_the_hour_of_the_fill_bar():
    spec = get_spec("EURUSD").with_(hours=HOURS_24_7)
    cm = CostModel(spread_tables={"EURUSD": {h: (5.0 if h == 3 else 1.0) for h in range(24)}},
                   slippage_pips={"EURUSD": 0.0})
    # hourly bars from 2024-01-02 00:00; signal at bar 1 -> fill at bar 2 (02:00) vs bar 2 shifted
    class S(Strategy):
        def __init__(self, at):
            super().__init__(); self.at = at
        def on_bar(self, bar, ctx):
            return Order.enter(+1, 0.05) if bar.index == self.at else None
    d = make_bars([1.1] * 10, [1.1001] * 10, [1.0999] * 10, [1.1] * 10, tf="H1")
    r2 = run_engine(d, S(1), spec, cm, risk_usd=100).trades[0]     # fills 02:00, 1 pip
    r3 = run_engine(d, S(2), spec, cm, risk_usd=100).trades[0]     # fills 03:00, 5 pips
    assert r3.spread_usd / r3.lots == pytest.approx(5 * r2.spread_usd / r2.lots)


def test_exness_bar_field_table_converts_points_to_pips_and_is_labelled(tmp_path):
    from h2026.costs import CostModel
    f = tmp_path / "sp.csv"
    rows = ["symbol,hour_utc,median_spread_points,p90_spread_points,point_size,basis"]
    for h in range(24):
        rows.append(f"EURUSD,{h},{9 if h == 0 else 8}.0,12.0,1e-05,Exness demo Standard bar spread field")
        rows.append(f"USDJPY,{h},12.0,20.0,0.001,Exness demo Standard bar spread field")
        rows.append(f"NOSPEC,{h},5.0,6.0,0.01,Exness demo Standard bar spread field")
    f.write_text("\n".join(rows) + "\n")
    spec, jpy = get_spec("EURUSD"), get_spec("USDJPY")
    cm = CostModel.from_exness_csv(f)
    assert cm.spread_pips(spec, 0, 3600) == pytest.approx(0.9)               # 9 points of 1e-5 = 0.9 pip
    assert cm.spread_pips(spec, 5 * 3600, 3600) == pytest.approx(0.8)
    assert cm.spread_pips(jpy, 0, 3600) == pytest.approx(1.2)                # 12 points of 0.001 = 0.012 = 1.2 pip of 0.01
    assert cm.skipped_symbols == ("NOSPEC",) and sorted(cm.spread_tables) == ["EURUSD", "USDJPY"]
    assert cm.cost_kind == "bar_field" and not cm.measured
    d = cm.describe()
    assert "BAR SPREAD FIELD" in d and "not tick-level" in d and "placeholders" in d and "EURUSD" in d
    p90 = CostModel.from_exness_csv(f, stat="p90")
    assert p90.spread_pips(spec, 5 * 3600, 3600) == pytest.approx(1.2)
    assert CostModel().cost_kind == "placeholder"


def test_fingerprint_changes_with_the_numbers_not_just_the_label():
    spec = get_spec("EURUSD")
    a = CostModel(source="same label")
    b = CostModel(source="same label", spread_tables={"EURUSD": {h: 3.0 for h in range(24)}})
    c = CostModel(source="same label", slippage_pips={"EURUSD": 0.9})
    d = CostModel(source="other label")
    fp = lambda m, sp=spec: m.fingerprint({"EURUSD": sp})
    assert len({fp(a), fp(b), fp(c)}) == 3 and fp(a) == fp(d)               # label alone does not matter
    assert fp(a) != fp(a, spec.with_(swap_long_per_lot_night=-1.0))        # nor does an unchanged spec name
    assert fp(a.with_multiplier(2.0)) != fp(a)
