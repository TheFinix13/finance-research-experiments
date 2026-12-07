"""Plumbing smoke test on SYNTHETIC null M1 data (no real returns are read). Checks run_stage end to end and that a null gives no systematic edge."""
import os, sys, json
import numpy as np, pandas as pd
os.environ["H6_OUT"] = "/tmp/h6_smoke"
import lib

def fake(name):
    idx = pd.date_range("2014-11-01", "2026-12-04", freq="5min", tz="UTC")
    idx = idx[idx.dayofweek < 5]
    rng = np.random.default_rng(abs(hash(name)) % 2**32)
    close = 3000 * np.exp(np.cumsum(rng.normal(0, 4e-4, len(idx))))
    return pd.DataFrame({"open": close, "high": close, "low": close, "close": close, "volume": 1.0}, index=idx)

lib.build_m1 = fake
import run_stage
sys.argv = ["run_stage.py", sys.argv[1]] + sys.argv[2:]
run_stage.main()
R = json.load(open("/tmp/h6_smoke/stage_%s.json" % sys.argv[1]))
print({n: {r: (round(R["inst"][n][r]["c0"]["gross_mean"], 3), round(R["inst"][n][r]["c1"]["p_one"], 3)) for r in lib.RULES} for n in R["inst"]})
print("us3 R1", {k: R["us3"]["R1"][k]["mean"] for k in ["c0", "c1"]}, R["us3"]["R1"]["bootstrap_net_c1"])
print("r5", {n: R["r5"][n] and round(R["r5"][n]["oos_r2_pct"], 3) for n in R["r5"]})
