import numpy as np
import pandas as pd

import lib


def _m1(start, end, seed=0):
    idx = pd.date_range(start, end, freq="1min", tz="UTC")
    rng = np.random.default_rng(seed)
    close = 1000 * np.exp(np.cumsum(rng.normal(0, 1e-4, len(idx))))
    return pd.DataFrame({"open": close, "high": close, "low": close, "close": close, "volume": 1.0}, index=idx)


def test_price_at_uses_only_earlier_bars():
    m1 = _m1("2019-03-04", "2019-03-06")
    T = pd.DatetimeIndex([pd.Timestamp("2019-03-05 15:30", tz="UTC")])
    base = lib.price_at(m1, T)
    m2 = m1.copy()
    m2.loc[m2.index >= T[0], "close"] *= 7.0
    assert lib.price_at(m2, T)[0] == base[0]
    assert base[0] == m1.loc[T[0] - pd.Timedelta(minutes=1), "close"]


def test_price_at_stale_is_nan():
    m1 = _m1("2019-03-04 00:00", "2019-03-04 10:00")
    T = pd.DatetimeIndex([pd.Timestamp("2019-03-04 10:30", tz="UTC")])
    assert np.isnan(lib.price_at(m1, T)[0])


def test_dst_anchor_times():
    s = lib.sessions("US500", "2019-03-08", "2019-03-12")
    assert s.loc["2019-03-08", "open"] == pd.Timestamp("2019-03-08 14:30", tz="UTC")
    assert s.loc["2019-03-11", "open"] == pd.Timestamp("2019-03-11 13:30", tz="UTC")
    assert s.loc["2019-03-11", "close"] == pd.Timestamp("2019-03-11 20:00", tz="UTC")
    assert s.loc["2019-03-11", "prev_close"] == pd.Timestamp("2019-03-08 21:00", tz="UTC")
    de = lib.sessions("DE40", "2019-03-25", "2019-04-02")
    assert de.loc["2019-03-25", "open"] == pd.Timestamp("2019-03-25 08:00", tz="UTC")
    assert de.loc["2019-04-01", "open"] == pd.Timestamp("2019-04-01 07:00", tz="UTC")
    assert de.loc["2019-04-01", "close"] == pd.Timestamp("2019-04-01 15:30", tz="UTC")


def test_early_close_and_holiday_excluded():
    s = lib.sessions("US500", "2019-07-01", "2019-07-08")
    assert pd.Timestamp("2019-07-03") not in s.index
    assert pd.Timestamp("2019-07-04") not in s.index
    assert pd.Timestamp("2019-07-05") in s.index
    de = lib.sessions("DE40", "2019-12-20", "2020-01-03")
    for d in ["2019-12-24", "2019-12-25", "2019-12-26", "2019-12-31", "2020-01-01"]:
        assert pd.Timestamp(d) not in de.index


def test_signals_reproduce_known_returns_and_no_lookahead():
    m1 = _m1("2019-03-07", "2019-03-13", seed=3)
    sig = lib.signals("US500", "2019-03-11", "2019-03-12", m1=m1)
    d = pd.Timestamp("2019-03-12")
    P = lambda ts: m1.loc[pd.Timestamp(ts, tz="UTC") - pd.Timedelta(minutes=1), "close"]
    assert np.isclose(sig.at[d, "r_last"], np.log(P("2019-03-12 20:00") / P("2019-03-12 19:30")))
    assert np.isclose(sig.at[d, "r_first"], np.log(P("2019-03-12 14:00") / P("2019-03-11 20:00")))
    assert np.isclose(sig.at[d, "r_pre"], np.log(P("2019-03-12 19:30") / P("2019-03-12 19:00")))
    m2 = m1.copy()
    m2.loc[m2.index >= pd.Timestamp("2019-03-12 19:30", tz="UTC"), "close"] *= 1.5
    sig2 = lib.signals("US500", "2019-03-11", "2019-03-12", m1=m2)
    for c in ["r_first", "r_pre", "r_body", "rv"]:
        assert sig2.at[d, c] == sig.at[d, c], c


def test_rules():
    df = pd.DataFrame({"r_first": [1, 1, -1, 0], "r_pre": [1, -1, -1, 1], "r_body": [-1, 1, 1, 1], "r_last": [1e-3] * 4})
    assert list(lib.direction(df, "R1")) == [1, 1, -1, 0]
    assert list(lib.direction(df, "R2")) == [1, -1, -1, 1]
    assert list(lib.direction(df, "R3")) == [1, 0, -1, 0]
    assert list(lib.direction(df, "R4")) == [-1, 1, 1, 1]
    assert np.allclose(lib.gross_bp(df, "R1"), [10, 10, -10, 0])


def test_stats_null_and_effect():
    rng = np.random.default_rng(1)
    ps = [lib.nw_test(rng.normal(0, 1, 500))["p_one"] for _ in range(400)]
    assert 0.03 < np.mean(np.array(ps) < 0.1) < 0.2
    eff = lib.nw_test(rng.normal(0.3, 1, 1000))
    assert eff["p_one"] < 1e-5
    lo, hi, _ = lib.stationary_bootstrap_ci(rng.normal(0.3, 1, 600), reps=500)
    assert lo > 0 > -hi


def test_bh():
    assert lib.bh_fdr([0.001, 0.2, 0.6, 0.01]) == [True, False, False, True]
    q = lib.bh_qvalues([0.001, 0.2, 0.6, 0.01])
    assert q[0] <= q[3] <= q[1] <= q[2]


def test_vol_tercile_is_causal():
    rng = np.random.default_rng(0)
    rv = pd.Series(rng.random(400))
    a = lib.vol_tercile(rv)
    rv2 = rv.copy(); rv2.iloc[300:] = 99.0
    b = lib.vol_tercile(rv2)
    assert a.iloc[:300].equals(b.iloc[:300]) or a.iloc[:300].fillna(-1).equals(b.iloc[:300].fillna(-1))


def test_r3_keeps_missing_as_missing():
    df = pd.DataFrame({"r_first": [1, np.nan, 1], "r_pre": [1, 1, np.nan], "r_body": [1, 1, 1], "r_last": [1e-3] * 3})
    d = lib.direction(df, "R3")
    assert d.iloc[0] == 1 and d.iloc[1:].isna().all()
