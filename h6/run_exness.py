"""Study B (PROTOCOL_AMENDMENT_2): Exness-native M15 bars, four instruments, actual per-session spread cost.
Splits: B-dev 2023-06-26..2025-12-31, B-sealed 2026-01-01..2026-12-03 (open once, after Study A is finished).
usage: run_exness.py dev|sealed
"""
import json
import sys

import numpy as np
import pandas as pd

import lib

PT = {"US500": 0.01, "USTEC": 0.01, "US30": 0.1, "DE40": 0.1}
SYM = {"US500": "US500m", "USTEC": "USTECm", "US30": "US30m", "DE40": "DE30m"}
US = ["US500", "USTEC", "US30"]
SPLIT = {"dev": ("2023-06-26", "2025-12-31"), "sealed": ("2026-01-01", "2026-12-03")}
M15 = pd.Timedelta(minutes=15)


def load(name):
    d = pd.read_csv(lib.H6 / "mt5_exness" / f"{SYM[name]}_M15.csv").drop_duplicates("time")
    d["t"] = pd.to_datetime(d["time"], unit="s", utc=True)
    return d.set_index("t").sort_index()


def build(name, start, end):
    m = load(name)
    s = lib.signals(name, start, end, m1=m, with_vol=False, stale=pd.Timedelta(minutes=16))
    sess = lib.sessions(name, start, end)
    pts_e, pts_x = [], []
    for day, r in sess.iterrows():
        te, tx = r["close"] - lib.M30, r["close"] - M15
        pts_e.append(m.at[te, "spread"] * PT[name] if te in m.index else np.nan)
        pts_x.append(m.at[tx, "spread"] * PT[name] if tx in m.index else np.nan)
    s["cost_long_bp"] = np.array(pts_e) / s["p_entry"].values * 1e4
    s["cost_short_bp"] = np.array(pts_x) / s["p_exit"].values * 1e4
    return s


def net(s, rule, mult=1.0):
    d = lib.direction(s, rule)
    g = lib.gross_bp(s, rule)
    c = np.where(d > 0, s["cost_long_bp"], np.where(d < 0, s["cost_short_bp"], 0.0)) * mult
    n = (g - c).where(d != 0, 0.0)
    return g, n, d


def summ(g, n, d):
    tr = d.abs() > 0
    x = n[tr].dropna()
    t = lib.nw_test(x.values)
    return dict(n=int(len(x)), hit=float((g[tr].dropna() > 0).mean()), gross_mean=float(g[tr].mean()), net_mean=t["mean"], t=t["t"], p_one=t["p_one"], sharpe=lib.sharpe(x.values), max_dd_bp=lib.max_dd(x.values))


def main():
    which = sys.argv[1]
    start, end = SPLIT[which]
    R = {"study": "B", "split": which, "window": [start, end], "coverage": {}, "inst": {}, "us3": {}}
    sig = {}
    for n in lib.INSTRUMENTS:
        sig[n] = build(n, start, end)
        sess = lib.sessions(n, start, end)
        R["coverage"][n] = dict(calendar_sessions=len(sess), valid=int(lib.gross_bp(sig[n], "R1").notna().sum()))
    eras = {"dev": [("2023-06-26", "2024-12-31", "wide_2023H2_2024"), ("2025-01-01", "2025-12-31", "2025")], "sealed": [("2026-01-01", "2026-12-03", "2026")]}[which]
    pv, keys = [], []
    for n in lib.INSTRUMENTS:
        R["inst"][n] = {}
        for rule in lib.RULES:
            g, nn, d = net(sig[n], rule)
            g2, n2, _ = net(sig[n], rule, 2.0)
            row = dict(actual=summ(g, nn, d), double_spread=summ(g2, n2, d), gross_only=summ(g, g.where(d != 0, 0.0), d))
            row["eras"] = {lab: summ(g.loc[a:b], nn.loc[a:b], d.loc[a:b]) for a, b, lab in eras}
            hy = {}
            for y in sorted(set(nn.index.year)):
                for h, (m0, m1_) in enumerate([(1, 6), (7, 12)]):
                    sel = (nn.index.year == y) & (nn.index.month >= m0) & (nn.index.month <= m1_)
                    x = nn[sel][d[sel] != 0].dropna()
                    if len(x) > 20:
                        hy[f"{y}H{h + 1}"] = dict(n=int(len(x)), mean=float(x.mean()))
            row["half_years_net"] = hy
            R["inst"][n][rule] = row
            pv.append(row["actual"]["p_one"]); keys.append((n, rule))
    if which == "dev":
        for (n, rule), q in zip(keys, lib.bh_qvalues(pv)):
            R["inst"][n][rule]["bh_q_family16"] = q
    for rule in lib.RULES:
        cols_n, cols_g = {}, {}
        for n in US:
            g, nn, d = net(sig[n], rule)
            cols_n[n] = nn.where(g.notna() | (d == 0)); cols_g[n] = g.where(d != 0, 0.0).where(g.notna() | (d == 0))
        X = pd.DataFrame(cols_n).dropna().mean(axis=1)
        G = pd.DataFrame(cols_g).dropna().mean(axis=1)
        row = dict(n=int(len(X)), net_mean=float(X.mean()), gross_mean=float(G.mean()), **{k: v for k, v in lib.nw_test(X.values).items() if k in ("t", "p_one")}, sharpe=lib.sharpe(X.values), max_dd_bp=lib.max_dd(X.values))
        row["eras"] = {lab: dict(n=int(len(X.loc[a:b])), net_mean=float(X.loc[a:b].mean()), gross_mean=float(G.loc[a:b].mean()), **{k: v for k, v in lib.nw_test(X.loc[a:b].values).items() if k in ("t", "p_one")}) for a, b, lab in eras}
        row["years"] = {int(y): dict(net=float(v), gross=float(G[G.index.year == y].mean())) for y, v in X.groupby(X.index.year).mean().items()}
        if rule == "R1":
            lo, hi, p0 = lib.stationary_bootstrap_ci(X.values)
            row["bootstrap_net"] = dict(ci95=[lo, hi], p_mean_le_0=p0)
        R["us3"][rule] = row
    sp = {}
    for n in lib.INSTRUMENTS:
        for a, b, lab in eras:
            x = sig[n].loc[a:b]
            sp[f"{n}_{lab}"] = dict(long_cost_bp_median=float(x["cost_long_bp"].median()), short_cost_bp_median=float(x["cost_short_bp"].median()), long_cost_bp_p90=float(x["cost_long_bp"].quantile(.9)))
    R["spread_by_era"] = sp
    (lib.H6 / "out").mkdir(exist_ok=True)
    (lib.H6 / "out" / f"studyB_{which}.json").write_text(json.dumps(R, indent=1, default=float))
    print("wrote", which, R["coverage"])


if __name__ == "__main__":
    main()
