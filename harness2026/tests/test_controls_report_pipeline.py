import numpy as np
import pandas as pd
import pytest

from conftest import walk_bars
from h2026.causality import CausalityError
from h2026.controls import coin_flip_control, monkey_control, shuffle_bars, shuffled_control
from h2026.costs import CostModel
from h2026.data import SealConfig
from h2026.engine import run_engine
from h2026.instruments import HOURS_24_7, get_spec
from h2026.ledger import Ledger
from h2026.pipeline import run_study
from h2026.report import build_report
from h2026.stats import block_bootstrap_mean, daily_series, max_drawdown
from h2026.strategies import Breakout, LeakyPeek


@pytest.fixture
def spec():
    return get_spec("EURUSD").with_(hours=HOURS_24_7)


@pytest.fixture
def world(spec):
    d = walk_bars(1500, seed=21, tf="H4", vol=0.004)
    cm = CostModel()
    r = run_engine(d, Breakout(20), spec, cm, risk_usd=100)
    return {"EURUSD": d}, {"EURUSD": spec}, cm, r.trades


# ------------------------------------------------------------------ stats
def test_block_bootstrap_interval_contains_mean_and_is_deterministic():
    x = np.random.default_rng(0).normal(0.1, 1, 300)
    m, lo, hi = block_bootstrap_mean(x, block=10, n_boot=2000, seed=3)
    assert lo < m < hi and (m, lo, hi) == block_bootstrap_mean(x, block=10, n_boot=2000, seed=3)
    assert hi - lo < 0.5


def test_block_bootstrap_wider_when_dependent():
    rng = np.random.default_rng(1)
    base = rng.normal(0, 1, 40)
    dep = np.repeat(base, 10)                       # strongly clustered
    iid = rng.normal(0, 1, 400)
    w = lambda v: np.subtract(*block_bootstrap_mean(v, 20, 2000, 1)[:0:-1])
    assert w(dep) > 2 * w(iid)


def test_max_drawdown_and_daily_series():
    assert max_drawdown(np.array([1, 2, 1, 0.5, 3])) == pytest.approx(1.5)
    assert max_drawdown(np.array([-1, -2])) == pytest.approx(2.0)
    days, v = daily_series(np.array([86400 * 3 + 5, 86400 * 3 + 9]), np.array([1.0, 2.0]), 0, 86400 * 5)
    assert list(v) == [0, 0, 0, 3.0, 0, 0] and days[1] == 86400


# ------------------------------------------------------------------ controls
def test_shuffle_bars_keeps_validity_and_component_multiset():
    d = walk_bars(400, seed=2)
    s = shuffle_bars(d, np.random.default_rng(0))
    assert len(s) == len(d) and s.open[0] == d.open[0]
    assert (s.high >= np.maximum(s.open, s.close) - 1e-12).all()
    assert (s.low <= np.minimum(s.open, s.close) + 1e-12).all()
    assert np.array_equal(s.time, d.time)
    r_old = np.sort(np.log(d.close / d.open)[1:]); r_new = np.sort(np.log(s.close / s.open)[1:])
    assert np.allclose(r_old, r_new, atol=1e-9)
    assert not np.allclose(s.close, d.close)          # order really changed


@pytest.mark.parametrize("kind", ["monkey", "monkey_capped", "coin", "shuffle"])
def test_controls_output_shape_and_determinism(world, kind):
    datas, specs, cm, trades = world
    f = {"monkey": lambda: monkey_control(datas, specs, cm, trades, n_runs=15, seed=4, risk_usd=100),
         "monkey_capped": lambda: monkey_control(datas, specs, cm, trades, n_runs=15, seed=4,
                                                 risk_usd=100, horizon_bars=30),
         "coin": lambda: coin_flip_control(datas, specs, cm, trades, n_runs=15, seed=4, risk_usd=100),
         "shuffle": lambda: shuffled_control(lambda d: Breakout(20), datas, specs, cm, trades,
                                             n_runs=15, seed=4, risk_usd=100, block=5)}[kind]
    a, b = f(), f()
    assert a == b
    assert a["n_runs"] == 15 and a["lo"] <= a["mean_R"] <= a["hi"]
    assert 0 <= a["p_ge"] <= 1 and np.isfinite(a["strategy_mean_R"])
    assert ("capped 30" in a["control"]) == (kind == "monkey_capped")
    assert ("uncapped" in a["control"]) == (kind in ("monkey", "coin"))


def test_controls_do_not_read_the_realised_outcome_of_the_real_trades(world):
    """Stop and target distances come from the real trades, nothing else does: changing every
    realised outcome (exit reason, holding time, R) must not change a control's runs."""
    import copy
    datas, specs, cm, trades = world
    altered = []
    for t in trades:
        u = copy.copy(t)
        u.bars_held, u.exit_reason, u.exit_index = 1, "target", u.entry_index + 1
        u.net_R, u.gross_R, u.net_usd = 99.0, 99.0, 9999.0
        altered.append(u)
    for fn, kw in ((monkey_control, {}), (monkey_control, {"horizon_bars": 25}), (coin_flip_control, {})):
        a = fn(datas, specs, cm, trades, n_runs=8, seed=6, risk_usd=100, **kw)
        b = fn(datas, specs, cm, altered, n_runs=8, seed=6, risk_usd=100, **kw)
        for k in ("mean_R", "lo", "hi", "mean_trades_per_run", "n_runs"):
            assert a[k] == b[k]


def test_capped_variant_honours_the_fixed_horizon_and_uncapped_does_not(world, spec):
    from h2026.strategies import ScriptedEntries
    datas, specs, cm, trades = world
    d = datas["EURUSD"]
    script = {50: (1, 0.2, None, 12)}            # stop far away, no target, cap 12 bars
    r = run_engine(d, ScriptedEntries(script), spec, cm, risk_usd=200)
    assert r.trades[0].exit_reason == "close_order" and r.trades[0].bars_held == 12
    r = run_engine(d, ScriptedEntries({50: (1, 0.2, None, None)}), spec, cm, risk_usd=200)
    assert r.trades[0].exit_reason != "close_order" and r.trades[0].bars_held > 100


def test_run_all_controls_reports_capped_and_uncapped_separately(world):
    from h2026.controls import run_all_controls
    datas, specs, cm, trades = world
    names = [c["control"] for c in run_all_controls(lambda d: Breakout(20), datas, specs, cm, trades,
                                                    n_runs=3, risk_usd=100, horizon_bars=30,
                                                    shuffle_blocks=(1, 5))]
    assert names == ["monkey[uncapped]", "monkey[capped 30 bars]", "coin_flip[uncapped]",
                     "coin_flip[capped 30 bars]", "shuffled_bars[block 1]", "shuffled_bars[block 5]"]
    names = [c["control"] for c in run_all_controls(lambda d: Breakout(20), datas, specs, cm, trades,
                                                    n_runs=3, risk_usd=100, shuffle_blocks=(1,))]
    assert names == ["monkey[uncapped]", "coin_flip[uncapped]", "shuffled_bars[block 1]"]


def test_shuffle_moves_volume_with_its_bar_and_block_keeps_runs_together():
    d = walk_bars(200, seed=2)
    vol = np.arange(len(d), dtype=float)
    d = d.replace_arrays(volume=vol)
    s = shuffle_bars(d, np.random.default_rng(1), block=5)
    assert sorted(s.volume) == sorted(vol) and s.volume[0] == 0
    # inside a block, volume stays consecutive (the block moved as a unit)
    runs = np.diff(s.volume[1:])
    assert (runs == 1).mean() > 0.7


def test_monkey_and_coin_flip_capped_match_trade_count(world):
    datas, specs, cm, trades = world
    n = len(trades)
    assert n > 20
    for res in (monkey_control(datas, specs, cm, trades, n_runs=10, risk_usd=100, horizon_bars=20),
                coin_flip_control(datas, specs, cm, trades, n_runs=10, risk_usd=100, horizon_bars=20)):
        assert abs(res["mean_trades_per_run"] - n) <= 0.25 * n
    # uncapped monkeys on a pure-stop strategy cannot always find room: never more than the real count
    res = monkey_control(datas, specs, cm, trades, n_runs=10, risk_usd=100)
    assert 0 < res["mean_trades_per_run"] <= n


def test_coin_flip_on_a_directional_edge_beats_the_control(spec):
    """Trend-following on a persistent trend: the real direction must beat random direction."""
    rng = np.random.default_rng(7)
    n = 1500
    drift = np.where((np.arange(n) // 40) % 2 == 0, 0.0012, -0.0012)
    ret = drift + rng.normal(0, 0.0012, n)
    c = 1.1 * np.exp(np.cumsum(ret)); o = np.concatenate([[1.1], c[:-1]])
    hi, lo = np.maximum(o, c) * 1.0004, np.minimum(o, c) * 0.9996
    from conftest import make_bars
    d = make_bars(o, hi, lo, c, tf="H4")
    cm = CostModel()
    tr = run_engine(d, Breakout(8, 4, atr_mult=3.0), spec, cm, risk_usd=100).trades
    assert len(tr) > 20
    res = coin_flip_control({"EURUSD": d}, {"EURUSD": spec}, cm, tr, n_runs=40, risk_usd=100,
                            horizon_bars=15)
    assert res["strategy_mean_R"] > res["hi"] and res["p_ge"] == 0.0
    assert "capped 15" in res["control"]


def test_no_edge_series_strategy_sits_inside_control_band(world):
    datas, specs, cm, trades = world
    res = monkey_control(datas, specs, cm, trades, n_runs=60, risk_usd=100)
    assert res["lo"] - 0.3 <= res["strategy_mean_R"] <= res["hi"] + 0.3


# ------------------------------------------------------------------ report
def _rep(trades, **kw):
    base = dict(study_id="s", strategy_id="x", params={}, instruments=["EURUSD"], timeframe="H4",
                trades=trades, n_trials_study=7, n_trials_all=9, refusals={}, deflated={"n_trials": 7, "dsr": 0.3},
                pbo={"pbo": float("nan"), "n_configs": 0}, gate={"summary": "GATE PASS", "passed": True},
                controls=[], cost_source="cost table: PLACEHOLDER", spans=[], touched_sealed=False,
                risk_usd=100.0)
    base.update(kw)
    return build_report(**base)


def test_report_prints_n_gross_net_and_breakeven(world):
    _, _, _, trades = world
    rep = _rep(trades)
    txt = rep.to_text()
    assert "N TRIALS (this study) = 7" in txt and "N TRIALS (whole ledger) = 9" in txt
    assert "comparable group used for deflation) = 7" in txt
    assert "GROSS mean R" in txt and "NET   mean R" in txt and "break-even win rate" in txt
    assert "years positive" in txt and "deflated Sharpe" in txt
    assert "swap timing bound" in txt and rep.net_mean_R_swap_lo >= rep.net_mean_R - 1e-9
    assert rep.gross_mean_R > rep.net_mean_R                       # costs always bite
    assert rep.net_ci[0] < rep.net_mean_R < rep.net_ci[1]
    assert 0 < rep.breakeven_win_rate_net < 1 and 0 < rep.breakeven_win_rate_gross < 1
    assert rep.n_trades == len(trades) and 0 <= rep.hit_rate <= 1


def test_report_breakeven_formula_hand_case(world):
    _, _, _, trades = world
    import copy
    ts = []
    for k, r in enumerate([2.0, -1.0, -1.0, 2.0, -1.0]):
        t = copy.copy(trades[0]); t.net_R = r; t.gross_R = r + 0.1; t.net_usd = r * 100
        t.exit_time = 1_600_000_000 + k * 86400 * 200
        ts.append(t)
    rep = _rep(ts)
    assert rep.hit_rate == pytest.approx(0.4)
    assert rep.avg_win_R == pytest.approx(2.0) and rep.avg_loss_R == pytest.approx(1.0)
    assert rep.breakeven_win_rate_net == pytest.approx(1 / 3)
    assert rep.profit_factor == pytest.approx(4 / 3)
    assert rep.years_total >= 2 and rep.years_positive >= 1


def test_report_with_no_trades_does_not_crash():
    rep = _rep([])
    assert rep.n_trades == 0 and "N TRIALS" in rep.to_text()


# ------------------------------------------------------------------ pipeline
@pytest.fixture
def parquet_paths(tmp_path):
    out = {}
    for k, (sym, seed) in enumerate((("EURUSD", 31), ("GBPUSD", 32))):
        d = walk_bars(900, seed=seed, tf="D1", symbol=sym, vol=0.006)
        idx = pd.to_datetime(d.time, unit="s", utc=True)
        df = pd.DataFrame({"open": d.open, "high": d.high, "low": d.low, "close": d.close,
                           "volume": d.volume}, index=idx)
        p = tmp_path / f"{sym}_D1.parquet"
        df.to_parquet(p)
        out[sym] = p
    return out


def test_pipeline_clean_strategy_end_to_end(tmp_path, parquet_paths):
    led = Ledger(tmp_path / "led.jsonl")
    seal = SealConfig("2030-01-01", {})
    rep = run_study(study_id="T", strategy_id="breakout", params={"lookback": 20},
                    factory=lambda d: Breakout(20), paths=parquet_paths, timeframe="D1",
                    ledger=led, seal=seal, risk_usd=100, n_control_runs=10)
    assert rep.gate["passed"] and rep.n_trials_study == 1 and rep.n_trials_all == 1
    assert [c["control"] for c in rep.controls] == [
        "monkey[uncapped]", "coin_flip[uncapped]", "shuffled_bars[block 1]",
        "shuffled_bars[block 5]", "shuffled_bars[block 20]"]
    txt = rep.to_text()
    assert "N TRIALS" in txt and "DATA TRUST UNCHECKED" in txt and "comparable trials only" in txt
    assert rep.deflated_sharpe["scope"] == "group"
    tr = led.trials(study_id="T")
    assert len(tr) == 1 and tr[0]["status"] == "ok" and tr[0]["instruments"] == ["EURUSD", "GBPUSD"]
    assert tr[0]["data_spans"][0]["sha256"] and tr[0]["touched_sealed"] is False
    # a second variant raises N and gives PBO something to work with
    for lb in (10, 30, 40):
        rep = run_study(study_id="T", strategy_id="breakout", params={"lookback": lb},
                        factory=lambda d, lb=lb: Breakout(lb), paths=parquet_paths, timeframe="D1",
                        ledger=led, seal=seal, risk_usd=100, run_controls=False)
    assert rep.n_trials_study == 4 and led.trial_count(study_id="T") == 4
    assert rep.deflated_sharpe["n_trials"] == 4 and rep.deflated_sharpe["programme"]["n_trials"] == 4
    assert tr[0]["group"]["timeframe"] == "D1" and tr[0]["group_id"]
    assert rep.pbo["n_configs"] == 4 and np.isfinite(rep.pbo["pbo"])
    assert led.verify()[0]


def test_pipeline_leaky_strategy_is_blocked_but_still_counted(tmp_path, parquet_paths):
    led = Ledger(tmp_path / "led.jsonl")
    seal = SealConfig("2030-01-01", {})
    with pytest.raises(CausalityError) as ei:
        run_study(study_id="L", strategy_id="peek", params={}, factory=lambda d: LeakyPeek(d),
                  paths=parquet_paths, timeframe="D1", ledger=led, seal=seal, risk_usd=100)
    assert ei.value.gate["passed"] is False
    t = led.trials(study_id="L")
    assert len(t) == 1 and t[0]["status"] == "gate_failed" and not t[0].get("returns_file")
    assert led.trial_count() == 1


def test_pipeline_refuses_sealed_data_unless_unclipped_is_asked_for(tmp_path, parquet_paths):
    from h2026.data import SealedSpanError
    led = Ledger(tmp_path / "led.jsonl")
    seal = SealConfig("2024-06-01", {})
    with pytest.raises(SealedSpanError):
        run_study(study_id="U", strategy_id="breakout", params={}, factory=lambda d: Breakout(20),
                  paths=parquet_paths, timeframe="D1", ledger=led, seal=seal, clip_sealed=False,
                  run_controls=False)
    assert led.trial_count() == 0               # nothing was run, nothing was counted
    rep = run_study(study_id="U", strategy_id="breakout", params={}, factory=lambda d: Breakout(20),
                    paths=parquet_paths, timeframe="D1", ledger=led, seal=seal, clip_sealed=True,
                    risk_usd=100, run_controls=False)
    assert rep.touched_sealed is False
    assert all(s["last"] < "2024-06-01T00" for s in rep.spans)


def test_report_flags_controls_with_fewer_trades_than_the_strategy(world):
    _, _, _, trades = world
    ctl = [dict(control="monkey[uncapped]", n_runs=5, mean_R=1.0, lo=0.0, hi=2.0, strategy_mean_R=0.0,
                p_ge=0.5, mean_trades_per_run=len(trades) * 0.3),
           dict(control="monkey[capped 20 bars]", n_runs=5, mean_R=0.0, lo=-0.1, hi=0.1,
                strategy_mean_R=0.0, p_ge=0.5, mean_trades_per_run=float(len(trades)))]
    txt = _rep(trades, controls=ctl).to_text()
    lines = [l for l in txt.splitlines() if l.strip().startswith("monkey")]
    assert "NOT LIKE FOR LIKE" in lines[0].upper() and "NOT LIKE FOR LIKE" not in lines[1].upper()


# ------------------------------------------------------------------ family-specific nulls
def test_sign_flip_null_keeps_bar_sizes_and_timestamps_and_flips_direction():
    from h2026.controls import sign_flip_null
    d = walk_bars(500, seed=3)
    s = sign_flip_null(d, np.random.default_rng(0))
    assert np.array_equal(s.time, d.time) and len(s) == len(d) and s.open[0] == d.open[0]
    assert (s.high >= np.maximum(s.open, s.close) - 1e-12).all() and (s.low <= np.minimum(s.open, s.close) + 1e-12).all()
    r0, r1 = np.log(d.close / d.open), np.log(s.close / s.open)
    assert np.allclose(np.abs(r0), np.abs(r1), atol=1e-9)                    # sizes preserved
    assert (np.sign(r0) != np.sign(r1)).mean() > 0.3                         # about half flipped
    # volatility clustering preserved: |r| autocorrelation unchanged, signed autocorrelation not
    ac = lambda x: np.corrcoef(x[:-1], x[1:])[0, 1]
    assert ac(np.abs(r1)) == pytest.approx(ac(np.abs(r0)), abs=1e-9)


def test_vol_matched_shuffle_keeps_the_volatility_path():
    from conftest import make_bars
    from h2026.controls import vol_matched_shuffle_null
    rng = np.random.default_rng(5)
    n = 1200
    sd = np.where((np.arange(n) // 100) % 2 == 0, 0.0008, 0.006)             # calm and wild regimes
    c = 1.1 * np.exp(np.cumsum(rng.normal(0, sd)))
    o = np.concatenate([[1.1], c[:-1]])
    d = make_bars(o, np.maximum(o, c) * 1.0003, np.minimum(o, c) * 0.9997, c, tf="H4")
    s = vol_matched_shuffle_null(d, np.random.default_rng(1))
    assert np.array_equal(s.time, d.time) and (s.high >= s.low).all()
    a0, a1 = np.abs(np.log(d.close / d.open)), np.abs(np.log(s.close / s.open))
    w = lambda x: np.convolve(x, np.ones(20) / 20, "valid")
    assert np.corrcoef(w(a0)[30:], w(a1)[30:])[0, 1] > 0.6                   # regimes stay where they were
    plain = shuffle_bars(d, np.random.default_rng(1))
    ap = np.abs(np.log(plain.close / plain.open))
    assert abs(np.corrcoef(w(a0)[30:], w(ap)[30:])[0, 1]) < 0.3             # a plain shuffle loses them


def test_family_null_runs_through_the_pipeline_and_a_bad_hook_is_refused(world):
    from h2026.controls import family_null_control, run_all_controls
    datas, specs, cm, trades = world
    out = run_all_controls(lambda d: Breakout(20), datas, specs, cm, trades, n_runs=3, risk_usd=100,
                           shuffle_blocks=(1,), family_nulls={"sign_flip": "sign_flip", "mine": lambda d, r: d})
    assert [c["control"] for c in out][-2:] == ["null[sign_flip]", "null[mine]"]
    with pytest.raises(ValueError, match="length and timestamps"):
        family_null_control("bad", lambda d, r: d.prefix(10), lambda d: Breakout(20), datas, specs, cm,
                            trades, n_runs=1, risk_usd=100)


def test_validation_only_run_is_recorded_and_noted(tmp_path, parquet_paths):
    led = Ledger(tmp_path / "led.jsonl")
    rep = run_study(study_id="V", strategy_id="breakout", params={}, factory=lambda d: Breakout(20),
                    paths=parquet_paths, timeframe="D1", ledger=led, seal=SealConfig("2030-01-01", {}),
                    risk_usd=100, run_controls=False, validation_only=True)
    assert led.trials(study_id="V")[0]["validation_only"] is True
    assert "VALIDATION-ONLY RUN" in rep.to_text()


def test_cost_contract_fingerprint_separates_groups_with_the_same_label(tmp_path, parquet_paths):
    led = Ledger(tmp_path / "led.jsonl")
    seal = SealConfig("2030-01-01", {})
    a = CostModel(source="same")
    b = CostModel(source="same", slippage_pips={"EURUSD": 1.5, "GBPUSD": 1.5})
    for cm in (a, b):
        run_study(study_id="C", strategy_id="breakout", params={"x": 1}, factory=lambda d: Breakout(20),
                  paths=parquet_paths, timeframe="D1", ledger=led, seal=seal, costs=cm, risk_usd=100,
                  run_controls=False)
    ts = led.trials(study_id="C")
    assert ts[0]["group_id"] != ts[1]["group_id"]
    assert ts[0]["group"]["cost_contract"]["fingerprint"] != ts[1]["group"]["cost_contract"]["fingerprint"]
