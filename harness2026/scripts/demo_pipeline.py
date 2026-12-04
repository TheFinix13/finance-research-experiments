"""Demonstration of the harness on a trivial rule. NOT evidence about any strategy.

Data: EURUSD, GBPUSD, USDCAD, daily and H4, read from the agent's parquet cache
(read-only), clipped to before 2025-01-01 by the seal guard. These spans were used
by earlier v1 studies, so nothing here is a clean out-of-sample result. Spread is the Exness bar field (median by hour);
slippage, swap and commission are placeholders. Data trust is enforced from data_trust.json. Revision 2 (20 Nov 2026). Run: .venv/bin/python harness2026/scripts/demo_pipeline.py
"""
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

import numpy as np

from h2026 import CausalityError, CostModel, Ledger, SealConfig, get_spec, load_bars, prefix_parity, run_study
from h2026.engine import run_engine
from h2026.strategies import Breakout, LeakyPeek, WholeSeriesZScore
from fixtures.v1_zones import CausalZoneFade, V1ZoneFade

CACHE = Path("/Users/the1finix/Documents/GitHub/multi-pair-trading-agent/data/parquet")
SYMS = ["EURUSD", "GBPUSD", "USDCAD"]
LEDGER = Ledger(ROOT / "ledger" / "demo_ledger.jsonl")
SPREADS = ROOT.parent / "output" / "exness_spread_by_hour.csv"
# Spread: Exness demo Standard BAR spread field, median by UTC hour (a bar-level quote, not tick-level
# fills). Slippage, swap and commission remain placeholders.
COSTS = CostModel.from_exness_csv(SPREADS) if SPREADS.exists() else CostModel()
# Trend/breakout family: the sign-flip surrogate (keeps volatility clustering, destroys direction
# persistence) is the family-specific null; the plain shuffled bars are reported beside it.
NULLS = {"sign_flip": "sign_flip"}
STUDY = "demo-breakout-2026-11-19"
RISK = 100.0          # 1% of a notional 10,000 USD demo account
N_CTRL = {"D1": 100, "H4": 40}
# Fixed maximum horizons for the CAPPED monkey and coin-flip controls, written here BEFORE the
# run and not derived from any trade: 20 daily bars (about a month) and 120 H4 bars (about a month).
HORIZON = {"D1": 20, "H4": 120}


def paths(tf):
    return {s: CACHE / f"{s}_{tf}.parquet" for s in SYMS}


def save(rep, name):
    import json
    (ROOT / "outputs" / f"report_{name}.json").write_text(json.dumps(rep.to_dict(), indent=1))
    rep.trades.drop(columns=["entry_dt", "exit_dt"]).to_csv(ROOT / "outputs" / f"trades_{name}.csv", index=False)


def section(t):
    print("\n" + "#" * 78 + f"\n# {t}\n" + "#" * 78, flush=True)


def main():
    t0 = time.time()
    print(f"harness2026 demo, ledger {LEDGER.path.name}, study {STUDY}")
    print(COSTS.describe())

    section("1. SEAL GUARD: asking for the whole file must raise")
    try:
        load_bars(paths("D1")["EURUSD"], "EURUSD", "D1")
    except Exception as e:
        print(f"{type(e).__name__}: {e}")

    section("2. LEAKY EXAMPLES AGAINST THE GATE (EURUSD D1, 2015 to 2024)")
    d = load_bars(paths("D1")["EURUSD"], "EURUSD", "D1", clip_sealed=True)
    spec = get_spec("EURUSD")
    for name, fac in (("clean 20-day breakout", lambda x: Breakout(20)),
                      ("LEAKY reads bar t+1", lambda x: LeakyPeek(x)),
                      ("LEAKY whole-series z-score", lambda x: WholeSeriesZScore(x))):
        g = prefix_parity(fac, d, spec, costs=COSTS, risk_usd=RISK)
        print(f"- {name}: {g.summary()}")

    section("3. v1 ZONE DETECTOR (copied read-only) ON REAL EURUSD H4, 2018 to 2024")
    h4 = load_bars(paths("H4")["EURUSD"], "EURUSD", "H4", start="2018-01-01", end="2024-12-31")
    print(f"{len(h4)} H4 bars; note this is the fixture rule from tests/fixtures/v1_zones.py, "
          "NOT the v1 strategy: only the detector is v1's.")
    v1 = V1ZoneFade(h4)
    r = run_engine(h4, v1, spec, risk_usd=RISK)
    share = 100 * v1.pre_impulse_orders / max(1, v1.orders)
    print(f"v1-detector rule issued {v1.orders} orders; {v1.pre_impulse_orders} ({share:.1f}%) were "
          "issued BEFORE the impulse candle that creates the zone had printed "
          "(Part 3 measured 39% on the real v1 tape; the share depends on the entry rule).")
    g = prefix_parity(lambda x: V1ZoneFade(x), h4, spec, risk_usd=RISK)
    print("- v1 detector:", g.summary())
    g = prefix_parity(lambda x: CausalZoneFade(x), h4, spec, risk_usd=RISK)
    print("- causal rewrite (trailing median, usable from impulse close):", g.summary())

    section("4. FULL PIPELINE, 20-day breakout, daily, three pairs")
    for lb in (10, 30, 40, 55, 80, 20):      # the headline 20 runs last, so its N is the full count
        rep = run_study(study_id=STUDY, strategy_id="breakout", params={"lookback": lb, "exit": 10},
                        factory=lambda x, lb=lb: Breakout(lb, 10), paths=paths("D1"), timeframe="D1",
                        ledger=LEDGER, risk_usd=RISK, costs=COSTS, family_nulls=NULLS, clip_sealed=True, run_controls=(lb == 20),
                        n_control_runs=N_CTRL["D1"], control_horizon_bars=HORIZON["D1"],
                        note="demo sweep")
        if lb == 20:
            print(rep.to_text(), flush=True)
            save(rep, "D1_breakout20")
    print(f"[sweep] N trials in study after the D1 sweep: {LEDGER.trial_count(study_id=STUDY)}; "
          f"PBO over the 6 lookbacks: {rep.pbo}", flush=True)

    section("5. FULL PIPELINE, 120-bar (about 20-day) breakout, H4, three pairs")
    for lb in (60, 240, 120):
        rep = run_study(study_id=STUDY, strategy_id="breakout", params={"lookback": lb, "exit": 60},
                        factory=lambda x, lb=lb: Breakout(lb, 60), paths=paths("H4"), timeframe="H4",
                        ledger=LEDGER, risk_usd=RISK, costs=COSTS, family_nulls=NULLS, clip_sealed=True, run_controls=(lb == 120),
                        n_control_runs=N_CTRL["H4"], note="demo sweep",
                        control_horizon_bars=HORIZON["H4"])
        if lb == 120:
            print(rep.to_text(), flush=True)
            save(rep, "H4_breakout120")

    section("6. LEAKY STRATEGY THROUGH THE PIPELINE: blocked, still counted as a trial")
    try:
        run_study(study_id=STUDY, strategy_id="leaky_peek", params={}, factory=lambda x: LeakyPeek(x),
                  paths=paths("D1"), timeframe="D1", ledger=LEDGER, risk_usd=RISK, clip_sealed=True)
    except CausalityError as e:
        print("CausalityError:", str(e)[:400])
    ok, msg = LEDGER.verify()
    print(f"\nledger: {LEDGER.trial_count()} trials in total, "
          f"{LEDGER.trial_count(study_id=STUDY)} in study {STUDY}; chain verify: {ok} ({msg})")
    print(f"elapsed {time.time() - t0:.0f} s")


if __name__ == "__main__":
    main()
