from dataclasses import replace

import numpy as np
import pytest

from conftest import make_bars, walk_bars
from h2026.costs import CostModel
from h2026.engine import Order, Strategy, run_engine
from h2026.instruments import get_spec


class Script(Strategy):
    """Issues the orders listed for each bar index (at that bar's close)."""
    strategy_id = "script"

    def __init__(self, plan):
        super().__init__()
        self.plan = plan

    def on_bar(self, bar, ctx):
        return self.plan.get(bar.index)


def flat(n, p=1.1000):
    return [p] * n


def bars_from(rows):
    """rows: (open, high, low, close) per bar."""
    o, h, l, c = zip(*rows)
    return make_bars(o, h, l, c, tf="H1")


def costs(spread_pips=1.0, slip_pips=0.5, comm=0.0):
    return CostModel(spread_tables={"EURUSD": {h: spread_pips for h in range(24)}},
                     slippage_pips={"EURUSD": slip_pips},
                     commission_per_lot_per_side={"EURUSD": comm})


def test_order_fills_at_next_open_never_same_bar(eur, zero_cost):
    d = bars_from([(1.1000, 1.1010, 1.0990, 1.1005),     # signal bar
                   (1.1020, 1.1030, 1.1010, 1.1025),     # fill bar, open 1.1020
                   (1.1025, 1.1030, 1.1020, 1.1025)])
    r = run_engine(d, Script({0: Order.enter(+1, 0.0050)}), eur, zero_cost, risk_usd=100)
    t = r.trades[0]
    assert t.entry_index == 1 and t.entry_chart == pytest.approx(1.1020)
    assert t.exit_reason == "end_of_data"


def test_long_target_costs_and_r(eur):
    d = bars_from([(1.1000, 1.1005, 1.0995, 1.1000),
                   (1.1000, 1.1010, 1.0990, 1.1005),
                   (1.1005, 1.1045, 1.1000, 1.1040)])
    r = run_engine(d, Script({0: Order.enter(+1, 0.0020, 0.0040)}), eur, costs(1.0, 0.5),
                   risk_usd=100)
    t = r.trades[0]
    assert t.lots == pytest.approx(0.5)
    # fill-anchored: ask 1.1001, target 1.1041 on the bid
    assert t.exit_reason == "target" and t.exit_chart == pytest.approx(1.1041)
    assert t.entry_fill == pytest.approx(1.10015) and t.exit_fill == pytest.approx(1.1041)
    assert t.stop_level == pytest.approx(1.0981) and t.target_level == pytest.approx(1.1041)
    assert t.gross_usd == pytest.approx(205.0)
    assert t.spread_usd == pytest.approx(5.0)       # 1 pip * 0.5 lot * 10 USD
    assert t.slippage_usd == pytest.approx(2.5)     # entry only: targets do not slip
    assert t.gross_R == pytest.approx(2.05) and t.net_R == pytest.approx(1.975)
    assert t.risk_nominal_usd == pytest.approx(100.0)


def test_short_stop_pays_spread_at_exit_and_slips_both_ends(eur):
    d = bars_from([(1.1000, 1.1005, 1.0995, 1.1000),
                   (1.1000, 1.1010, 1.0990, 1.1005),
                   (1.1005, 1.1025, 1.1000, 1.1020)])
    r = run_engine(d, Script({0: Order.enter(-1, 0.0020, 0.0040)}), eur, costs(1.0, 0.5),
                   risk_usd=100)
    t = r.trades[0]
    # ask high = 1.1025 + 0.0001 >= stop 1.1020: exit at the ask level 1.1020 = bid-equivalent 1.1019
    assert t.exit_reason == "stop" and t.exit_chart == pytest.approx(1.1019)
    assert t.exit_fill == pytest.approx(1.10205) and t.entry_fill == pytest.approx(1.09995)
    assert t.gross_usd == pytest.approx(-95.0)
    assert t.spread_usd == pytest.approx(5.0)
    assert t.slippage_usd == pytest.approx(5.0)     # 0.5 pip in and 0.5 pip out
    assert t.net_usd == pytest.approx(-105.0) and t.net_R == pytest.approx(-1.05)


def test_one_spread_per_round_trip_both_sides(eur):
    d = walk_bars(300, seed=3, tf="H1")
    for side in (+1, -1):
        r = run_engine(d, Script({5: Order.enter(side, 0.0100, 0.0100)}), eur,
                       costs(2.0, 0.0), risk_usd=100)
        t = r.trades[0]
        assert t.spread_usd == pytest.approx(2.0 * 0.0001 * t.lots * 100000)


def test_stop_gap_exits_at_open_not_level(eur):
    d = bars_from([(1.1000, 1.1005, 1.0995, 1.1000),
                   (1.1000, 1.1005, 1.0995, 1.1000),
                   (1.0950, 1.0960, 1.0940, 1.0955)])    # opens 50 pips below the 1.0980 stop
    r = run_engine(d, Script({0: Order.enter(+1, 0.0020)}), eur, costs(0, 0), risk_usd=100)
    t = r.trades[0]
    assert t.exit_reason == "stop_gap" and t.exit_chart == pytest.approx(1.0950)
    assert t.gross_R == pytest.approx(-2.5)


def test_target_gap_exits_at_open_for_short(eur):
    d = bars_from([(1.1000, 1.1005, 1.0995, 1.1000),
                   (1.1000, 1.1005, 1.0995, 1.1000),
                   (1.0950, 1.0960, 1.0940, 1.0955)])    # gap down through a 1.0960 short target
    r = run_engine(d, Script({0: Order.enter(-1, 0.0050, 0.0040)}), eur, costs(0, 0), risk_usd=100)
    t = r.trades[0]
    assert t.exit_reason == "target_gap" and t.exit_chart == pytest.approx(1.0950)
    assert t.gross_R > 0.8       # better than the 0.8R planned: favourable gap is kept


def test_same_bar_stop_and_target_resolves_to_stop(eur):
    d = bars_from([(1.1000, 1.1005, 1.0995, 1.1000),
                   (1.1000, 1.1005, 1.0995, 1.1000),
                   (1.1000, 1.1100, 1.0900, 1.1000)])    # touches both 1.0980 and 1.1040
    for side, ex in ((+1, 1.0980), (-1, 1.1020)):
        r = run_engine(d, Script({0: Order.enter(side, 0.0020, 0.0040)}), eur, costs(0, 0),
                       risk_usd=100)
        t = r.trades[0]
        assert t.exit_reason == "stop" and t.exit_chart == pytest.approx(ex)
        assert t.net_R == pytest.approx(-1.0)


def test_entry_bar_can_stop_out_immediately(eur):
    d = bars_from([(1.1000, 1.1005, 1.0995, 1.1000),
                   (1.1000, 1.1005, 1.0970, 1.0990)])    # fill bar dips through the stop
    r = run_engine(d, Script({0: Order.enter(+1, 0.0020)}), eur, costs(0, 0), risk_usd=100)
    t = r.trades[0]
    assert t.exit_index == 1 and t.exit_reason == "stop" and t.bars_held == 0


def test_net_equals_gross_minus_costs_plus_swap(eur):
    d = walk_bars(2000, seed=5, tf="H1")
    plan = {i: Order.enter(1 if (i // 40) % 2 else -1, 0.0040, 0.0060)
            for i in range(10, 1990, 40)}
    r = run_engine(d, Script(plan), eur, costs(1.5, 0.3, comm=3.5), risk_usd=50)
    assert len(r.trades) > 20
    for t in r.trades:
        assert t.net_usd == pytest.approx(
            t.gross_usd - t.spread_usd - t.slippage_usd + t.swap_usd - t.commission_usd, abs=1e-9)
        assert t.commission_usd == pytest.approx(2 * 3.5 * t.lots)


def test_min_lot_refusal_is_logged_not_rounded_up(eur, zero_cost):
    d = bars_from([(1.1, 1.1, 1.1, 1.1)] * 4)
    r = run_engine(d, Script({0: Order.enter(+1, 0.0100)}), eur, zero_cost, risk_usd=9.0)
    assert not r.trades and r.rejection_counts() == {"rejected_min_lot": 1}


def test_second_entry_while_in_position_rejected(eur, zero_cost):
    d = bars_from([(1.1, 1.1001, 1.0999, 1.1)] * 6)
    r = run_engine(d, Script({0: Order.enter(+1, 0.01), 2: Order.enter(+1, 0.01)}), eur,
                   zero_cost, risk_usd=100)
    assert len(r.trades) == 1 and r.rejection_counts() == {"rejected_in_position": 1}


def test_market_closed_entry_rejected():
    spec = get_spec("EURUSD")
    # Saturday 2024-01-06 hourly bars are closed for FX
    d = make_bars([1.1] * 5, [1.1] * 5, [1.1] * 5, [1.1] * 5, tf="H1",
                  t0=int(__import__("pandas").Timestamp("2024-01-06 02:00", tz="UTC").timestamp()))
    r = run_engine(d, Script({0: Order.enter(+1, 0.01)}), spec, costs(0, 0), risk_usd=100)
    assert not r.trades and r.rejection_counts() == {"rejected_market_closed": 1}


def test_modify_moves_stop_and_close_order_exits_at_next_open(eur, zero_cost):
    d = bars_from([(1.1000, 1.1005, 1.0995, 1.1000),
                   (1.1000, 1.1030, 1.0995, 1.1025),      # fill bar
                   (1.1025, 1.1035, 1.1015, 1.1030),      # modify applies at this open
                   (1.1030, 1.1032, 1.1005, 1.1010),      # low 1.1005 < new stop 1.1010
                   (1.1010, 1.1020, 1.1000, 1.1015)])
    plan = {0: Order.enter(+1, 0.0050), 1: Order.modify(stop=1.1010)}
    r = run_engine(d, Script(plan), eur, zero_cost, risk_usd=100)
    t = r.trades[0]
    assert t.exit_reason == "stop" and t.exit_chart == pytest.approx(1.1010)
    # close order
    plan = {0: Order.enter(+1, 0.0050), 2: Order.close("x")}
    r = run_engine(d, Script(plan), eur, zero_cost, risk_usd=100)
    t = r.trades[0]
    assert t.exit_reason == "close_order" and t.exit_index == 3 and t.exit_chart == pytest.approx(1.1030)


def test_close_while_flat_logged(eur, zero_cost):
    d = bars_from([(1.1, 1.1, 1.1, 1.1)] * 3)
    r = run_engine(d, Script({0: Order.close()}), eur, zero_cost)
    assert r.rejection_counts() == {"close_while_flat": 1}


def test_order_on_last_bar_is_logged_but_never_fills(eur, zero_cost):
    d = bars_from([(1.1, 1.1, 1.1, 1.1)] * 3)
    r = run_engine(d, Script({2: Order.enter(+1, 0.01)}), eur, zero_cost, risk_usd=100)
    assert not r.trades and len(r.order_log) == 1


def test_strategy_sees_only_the_past(eur, zero_cost):
    seen = []

    class Spy(Strategy):
        def on_bar(self, bar, ctx):
            h = ctx.history
            assert len(h) == bar.index + 1 and ctx.index == bar.index
            assert h.close[-1] == bar.close
            base = h.close.base                      # the underlying buffer
            assert np.isnan(base[len(h):]).all()      # the future is not in memory
            seen.append(bar.index)

    d = walk_bars(120, seed=1)
    run_engine(d, Spy(), eur, zero_cost)
    assert seen == list(range(120))


def test_swap_appears_in_trade_across_wednesday(eur, zero_cost):
    # hourly bars from Tue 2024-01-02 00:00; enter bar 1, hold ~ 2 days
    d = walk_bars(80, seed=2, tf="H1", vol=0.0001)
    r = run_engine(d, Script({0: Order.enter(+1, 0.05)}), eur, zero_cost, risk_usd=100)
    t = r.trades[0]
    assert t.exit_reason == "end_of_data"
    # entry Tue 01:00, last bar closes Fri 08:00: Tue 22:00 (x1), Wed 22:00 (x3), Thu 22:00 (x1)
    assert t.swap_usd == pytest.approx(-6.5 * t.lots * 5)


def test_engine_is_deterministic(eur):
    d = walk_bars(500, seed=9)
    plan = {i: Order.enter(1, 0.004, 0.006) for i in range(10, 480, 25)}
    a = run_engine(d, Script(plan), eur, costs())
    b = run_engine(d, Script(plan), eur, costs())
    assert a.order_bytes() == b.order_bytes()
    assert [t.net_usd for t in a.trades] == [t.net_usd for t in b.trades]


def test_usd_base_pair_gross_uses_exit_price_conversion():
    spec = get_spec("USDCAD").with_(hours=((0, 7 * 1440),))
    d = make_bars([1.3000, 1.3000, 1.3100], [1.3005, 1.3010, 1.3120],
                  [1.2995, 1.2995, 1.3090], [1.3000, 1.3005, 1.3110], tf="H1", symbol="USDCAD")
    cm = CostModel(spread_tables={"USDCAD": {h: 0.0 for h in range(24)}}, slippage_pips={"USDCAD": 0.0})
    r = run_engine(d, Script({0: Order.enter(+1, 0.0050, 0.0100)}), spec, cm, risk_usd=100)
    t = r.trades[0]
    assert t.exit_reason == "target_gap" and t.exit_chart == pytest.approx(1.3100)
    assert t.gross_usd == pytest.approx(0.0100 * t.lots * 100000 / 1.3100)


def test_short_stop_and_target_trigger_on_the_ask_not_the_bid(eur):
    cm = costs(2.0, 0.0)                                   # 2 pip spread, no slippage
    # short: B = 1.1000, stop 1.1020 (ask level). Bid high 1.1019 never reaches it,
    # but ask high = 1.1019 + 0.0002 = 1.1021 does.
    d = bars_from([(1.1000, 1.1005, 1.0995, 1.1000),
                   (1.1000, 1.1010, 1.0990, 1.1005),
                   (1.1005, 1.1019, 1.1000, 1.1010)])
    t = run_engine(d, Script({0: Order.enter(-1, 0.0020)}), eur, cm, risk_usd=100).trades[0]
    assert t.exit_reason == "stop" and t.exit_fill == pytest.approx(1.1020)
    assert t.net_R == pytest.approx(-1.0)
    # one pip lower and the stop is NOT hit (ask high 1.1017 + ... = 1.1019 < 1.1020)
    d2 = bars_from([(1.1000, 1.1005, 1.0995, 1.1000),
                    (1.1000, 1.1010, 1.0990, 1.1005),
                    (1.1005, 1.1017, 1.1000, 1.1010)])
    t = run_engine(d2, Script({0: Order.enter(-1, 0.0020)}), eur, cm, risk_usd=100).trades[0]
    assert t.exit_reason == "end_of_data"
    # short target 1.0960 (ask level): ask low = 1.0961 + 0.0002 no; 1.0958 + 0.0002 = 1.0960 yes
    base = [(1.1000, 1.1005, 1.0995, 1.1000), (1.1000, 1.1010, 1.0990, 1.1005)]
    miss = run_engine(bars_from(base + [(1.1005, 1.1010, 1.0961, 1.0970)]),
                      Script({0: Order.enter(-1, 0.0050, 0.0040)}), eur, cm, risk_usd=100).trades[0]
    hit = run_engine(bars_from(base + [(1.1005, 1.1010, 1.0958, 1.0970)]),
                     Script({0: Order.enter(-1, 0.0050, 0.0040)}), eur, cm, risk_usd=100).trades[0]
    assert miss.exit_reason == "end_of_data" and hit.exit_reason == "target"
    assert hit.net_R == pytest.approx(0.8)               # exactly the target, spread is inside the level


def test_long_and_short_are_mirror_images_on_a_stop_out(eur):
    cm = costs(1.0, 0.5)
    up = bars_from([(1.1000, 1.1005, 1.0995, 1.1000), (1.1000, 1.1010, 1.0990, 1.1005),
                    (1.1005, 1.1008, 1.0970, 1.0980)])
    dn = bars_from([(1.1000, 1.1005, 1.0995, 1.1000), (1.1000, 1.1010, 1.0990, 1.0995),
                    (1.0995, 1.1030, 1.0992, 1.1020)])
    lng = run_engine(up, Script({0: Order.enter(+1, 0.0020)}), eur, cm, risk_usd=100).trades[0]
    sht = run_engine(dn, Script({0: Order.enter(-1, 0.0020)}), eur, cm, risk_usd=100).trades[0]
    assert lng.exit_reason == sht.exit_reason == "stop"
    assert lng.net_R == pytest.approx(sht.net_R) == pytest.approx(-1.05)   # 1 R + 0.5 + 0.5 pip slip
    assert lng.spread_usd == pytest.approx(sht.spread_usd)


def test_swap_has_a_lower_bound_for_in_bar_exits(eur, zero_cost):
    # daily bars; entry bar 1, stopped out inside bar 3: close-time swap counts a night, open-time not
    d = make_bars([1.1, 1.1, 1.1, 1.1, 1.1], [1.1005, 1.1005, 1.1005, 1.1005, 1.1005],
                  [1.0995, 1.0995, 1.0995, 1.0900, 1.0995], [1.1] * 5, tf="D1")
    t = run_engine(d, Script({0: Order.enter(+1, 0.0050)}), eur, zero_cost, risk_usd=100).trades[0]
    assert t.exit_reason == "stop" and t.exit_index == 3
    assert t.swap_usd < t.swap_lo_usd <= 0            # upper bound on the charge is the larger charge
    nights_hi = round(t.swap_usd / (-6.5 * t.lots))
    nights_lo = round(t.swap_lo_usd / (-6.5 * t.lots))
    assert nights_hi - nights_lo == 1


def test_never_trades_across_a_data_discontinuity(eur, zero_cost):
    d = bars_from([(1.1, 1.1005, 1.0995, 1.1)] * 8)
    d = replace(d, discontinuity_bars=(4,))
    seen = []

    class Watch(Script):
        def on_bar(self, bar, ctx):
            seen.append(ctx.last_gap_index)
            return super().on_bar(bar, ctx)
    plan = {0: Order.enter(+1, 0.05), 3: Order.enter(+1, 0.05), 6: Order.enter(+1, 0.05)}
    r = run_engine(d, Watch(plan), eur, zero_cost, risk_usd=100)
    assert r.trades[0].exit_reason == "discontinuity" and r.trades[0].exit_index == 4
    assert r.rejection_counts() == {"rejected_discontinuity": 1}      # the order issued at bar 3 for bar 4
    assert r.trades[1].entry_index == 7                                # bar 6's order fills after the gap
    assert seen[:4] == [-1] * 4 and seen[4:] == [4] * 4                # the strategy only learns of it at bar 4
