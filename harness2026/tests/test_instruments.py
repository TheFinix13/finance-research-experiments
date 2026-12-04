import pytest
from h2026.instruments import (HOURS_FX, InstrumentSpec, LotBelowMinimum, get_spec,
                               lots_for_risk, weekly_windows)
import pandas as pd


def ts(s):
    return pd.Timestamp(s, tz="UTC").timestamp()


def test_lots_round_down_never_up():
    s = get_spec("EURUSD")
    # 100 USD risk / (50 pips * 10 USD per pip per lot) = 0.2 lots exactly
    assert lots_for_risk(s, 100, 0.0050, 1.10) == pytest.approx(0.20)
    # 29.9 USD / (10 pips * 10) = 0.299 lots -> 0.29, not 0.30
    assert lots_for_risk(s, 29.9, 0.0010, 1.10) == pytest.approx(0.29)
    # 0.0299 -> 0.02 (floor), never 0.03
    assert lots_for_risk(s, 29.9, 0.0100, 1.10) == pytest.approx(0.02)


def test_minimum_lot_above_budget_is_refused():
    s = get_spec("EURUSD")
    # 0.01 lot with a 100-pip stop risks 10 USD; a 9.99 USD budget must refuse
    with pytest.raises(LotBelowMinimum):
        lots_for_risk(s, 9.99, 0.0100, 1.10)
    assert lots_for_risk(s, 10.0, 0.0100, 1.10) == pytest.approx(0.01)


def test_v1_case_85_pip_stop_on_1000_usd():
    # Part 3: 1% of 990 USD = 9.90 USD, 85.7 pip stop -> raw 0.0116 lot -> 0.01
    s = get_spec("GBPUSD")
    assert lots_for_risk(s, 9.90, 0.00857, 1.30) == pytest.approx(0.01)
    # 0.37% budget (3.66 USD) cannot fund the minimum lot at that stop
    with pytest.raises(LotBelowMinimum):
        lots_for_risk(s, 3.66, 0.00857, 1.30)


def test_usd_base_pair_value_depends_on_price():
    s = get_spec("USDCAD")
    assert s.value_per_price_unit(1.25) == pytest.approx(100000 / 1.25)
    # 100 USD risk, 50 pip stop at 1.25: loss per lot = 0.005*100000/1.25 = 400 -> 0.25 lot
    assert lots_for_risk(s, 100, 0.0050, 1.25) == pytest.approx(0.25)


def test_gold_index_crypto_stock_specs_size_correctly():
    gold = get_spec("XAUUSD")           # contract 100 oz: 1.0 move = 100 USD per lot
    assert lots_for_risk(gold, 100, 5.0, 2000) == pytest.approx(0.20)
    idx = get_spec("US500")             # 1 USD per point per lot, lot step 0.1
    assert lots_for_risk(idx, 100, 25.0, 5000) == pytest.approx(4.0)
    btc = get_spec("BTCUSD")
    assert lots_for_risk(btc, 100, 1000.0, 60000) == pytest.approx(0.10)
    aapl = get_spec("AAPL")             # 100 shares per lot
    assert lots_for_risk(aapl, 100, 2.0, 200) == pytest.approx(0.50)


def test_bad_inputs():
    s = get_spec("EURUSD")
    with pytest.raises(ValueError):
        lots_for_risk(s, 0, 0.001, 1.1)
    with pytest.raises(ValueError):
        lots_for_risk(s, 10, 0, 1.1)


def test_lot_max_caps():
    s = get_spec("EURUSD").with_(lot_max=1.0)
    assert lots_for_risk(s, 1e6, 0.0010, 1.1) == pytest.approx(1.0)


def test_fx_hours():
    s = get_spec("EURUSD")
    assert s.is_open_during(ts("2024-01-03 12:00"), ts("2024-01-03 13:00"))      # Wednesday
    assert not s.is_open_during(ts("2024-01-06 12:00"), ts("2024-01-06 16:00"))  # Saturday
    assert not s.is_open_during(ts("2024-01-05 22:00"), ts("2024-01-05 23:00"))  # Fri 22:00 closed
    assert s.is_open_during(ts("2024-01-07 22:00"), ts("2024-01-07 23:00"))      # Sun 22:00 open
    assert s.is_open_during(ts("2024-01-07 00:00"), ts("2024-01-08 00:00"))      # D1 bar with open part
    assert not s.is_open_during(ts("2024-01-06 00:00"), ts("2024-01-07 00:00"))  # whole Saturday


def test_stock_and_crypto_hours():
    assert not get_spec("AAPL").is_open_during(ts("2024-01-03 03:00"), ts("2024-01-03 04:00"))
    assert get_spec("AAPL").is_open_during(ts("2024-01-03 15:00"), ts("2024-01-03 16:00"))
    assert get_spec("BTCUSD").is_open_during(ts("2024-01-06 03:00"), ts("2024-01-06 04:00"))


def test_swap_triple_wednesday_and_weekend_skip():
    s = get_spec("EURUSD")   # long swap -6.5 USD per lot per night
    # hold Tue 12:00 -> Wed 12:00 crosses Tue 22:00 only: 1 night
    assert s.swap_usd(+1, 1.0, ts("2024-01-02 12:00"), ts("2024-01-03 12:00")) == pytest.approx(-6.5)
    # hold Wed 12:00 -> Thu 12:00 crosses Wed 22:00: triple
    assert s.swap_usd(+1, 1.0, ts("2024-01-03 12:00"), ts("2024-01-04 12:00")) == pytest.approx(-19.5)
    # Fri 12:00 -> Mon 12:00 crosses Fri 22:00 (1), Sat and Sun skipped
    assert s.swap_usd(+1, 1.0, ts("2024-01-05 12:00"), ts("2024-01-08 12:00")) == pytest.approx(-6.5)
    # short side credit
    assert s.swap_usd(-1, 2.0, ts("2024-01-02 12:00"), ts("2024-01-03 12:00")) == pytest.approx(5.0)
    # intraday, no rollover crossed
    assert s.swap_usd(+1, 1.0, ts("2024-01-02 08:00"), ts("2024-01-02 20:00")) == 0.0


def test_crypto_swap_every_calendar_night():
    b = get_spec("BTCUSD")
    nights = b.swap_nights(ts("2024-01-05 12:00"), ts("2024-01-09 12:00"))
    assert len(nights) == 4 and all(m == 1 for _, m in nights)


def test_weekly_windows_wrap():
    w = weekly_windows((6, "22:00", 4, "22:00"))
    assert (0, 4 * 1440 + 22 * 60) in w and (6 * 1440 + 22 * 60, 7 * 1440) in w
