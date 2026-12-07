"""Run one pre-registered stage of H6 (screen | confirm | sealed). Frozen by PROTOCOL.md + PROTOCOL_AMENDMENT_1.md.

A stage only reads sessions up to its own end date. Training data for R5 and the vol-rank history come from EARLIER dates only.
Writes h6/out/stage_<name>.json and .md. Never touches the other stages' outputs.
usage: run_stage.py screen|confirm|sealed [--instruments US500,USTEC,US30,DE40]
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

import numpy as np
import pandas as pd

import lib

US = ["US500", "USTEC", "US30"]


def load_costs():
    d = json.loads((lib.H6 / "out" / "data_checks.json").read_text())
    c1 = {n: d["exness_cost"][n]["c1_bp"] for n in lib.INSTRUMENTS}
    mid = {n: d["exness_cost_h1_eras"][n]["2025"]["c3_bp"] for n in lib.INSTRUMENTS}
    wide = {n: d["exness_cost_h1_eras"][n]["wide_era_2023-07_to_2024-12"]["c3_bp"] for n in lib.INSTRUMENTS}
    return {"c0": {n: 0.0 for n in lib.INSTRUMENTS}, "c1": c1, "c2": {n: 2 * v for n, v in c1.items()}, "c_mid": mid, "c_wide": wide}


def load(names, start, end):
    sig = {}
    for n in names:
        # extra 400 calendar days of history so the 250-session vol rank is defined at the start of the window; those rows are never scored
        pre = (pd.Timestamp(start) - pd.Timedelta(days=400)).strftime("%Y-%m-%d")
        s = lib.signals(n, max(pre, lib.START), end)
        s["tercile"] = lib.vol_tercile(s["rv"])
        sig[n] = s
    return sig


def net_series(sig, name, rule, cost, start, end):
    s = sig[name].loc[start:end]
    g = lib.gross_bp(s, rule)
    d = lib.direction(s, rule)
    net = g - cost
    net = net.where(d != 0, 0.0)
    return g, net, d


def summarise(net: pd.Series, gross: pd.Series, d: pd.Series) -> dict:
    traded = d.abs() > 0
    x = net[traded].dropna()
    nw = lib.nw_test(x.values)
    return dict(n=int(len(x)), hit=float((gross[traded].dropna() > 0).mean()) if len(x) else float("nan"),
                gross_mean=float(gross[traded].mean()), net_mean=nw["mean"], t=nw["t"], p_one=nw["p_one"],
                sharpe=lib.sharpe(x.values), max_dd_bp=lib.max_dd(x.values), sd=float(x.std(ddof=1)) if len(x) > 1 else float("nan"))


def us3_daily(sig, rule, costs, start, end, pf=US):
    cols = {}
    for n in pf:
        g, net, d = net_series(sig, n, rule, costs[n], start, end)
        cols[n] = net.where(g.notna() | (d == 0))
    df = pd.DataFrame(cols).dropna()
    return df.mean(axis=1)


def fold_means(x: pd.Series, folds):
    out = []
    for a, b in folds:
        y = x.loc[a:b].dropna()
        out.append(dict(fold=f"{a[:4]}-{b[:4]}", n=int(len(y)), mean=float(y.mean()) if len(y) else None))
    return out


def conditional(sig, rule, start, end, costs_c1, pf=US):
    """Primary-style contrasts on US3 gross bp: vol terciles (US500 as the reference instrument) and news days."""
    gross = pd.DataFrame({n: lib.gross_bp(sig[n].loc[start:end], rule) for n in pf}).dropna()
    g = gross.mean(axis=1)
    ter = sig[pf[0]].loc[start:end, "tercile"].reindex(g.index)
    news = lib.news_dates()
    isnews = pd.Series([d.date() in (news["NFP"] | news["CPI"] | news["FOMC"]) for d in g.index], index=g.index)
    kinds = {k: pd.Series([d.date() in v for d in g.index], index=g.index) for k, v in news.items()}
    c1 = float(np.mean([costs_c1[n] for n in pf]))
    res = dict(
        vol=dict(low=dict(n=int((ter == 0).sum()), gross=float(g[ter == 0].mean()), net_c1=float(g[ter == 0].mean() - c1)),
                 mid=dict(n=int((ter == 1).sum()), gross=float(g[ter == 1].mean()), net_c1=float(g[ter == 1].mean() - c1)),
                 high=dict(n=int((ter == 2).sum()), gross=float(g[ter == 2].mean()), net_c1=float(g[ter == 2].mean() - c1)),
                 high_minus_low=lib.welch(g[ter == 2].values, g[ter == 0].values),
                 high_nw=lib.nw_test((g[ter == 2] - c1).values)),
        news=dict(news=dict(n=int(isnews.sum()), gross=float(g[isnews].mean()), net_c1=float(g[isnews].mean() - c1)),
                  other=dict(n=int((~isnews).sum()), gross=float(g[~isnews].mean())),
                  news_minus_other=lib.welch(g[isnews].values, g[~isnews].values),
                  news_nw=lib.nw_test((g[isnews] - c1).values),
                  by_type={k: dict(n=int(v.sum()), gross=float(g[v].mean()), net_c1=float(g[v].mean() - c1), nw=lib.nw_test((g[v] - c1).values)) for k, v in kinds.items()}),
    )
    return res


def r5_oos(sig, name, test_start, test_end, c1):
    """Diagnostic: expanding OLS (r_last on r_first, r_pre) refit each 1 Jan on all earlier sessions; sign-of-forecast trade; Campbell-Thompson OOS R^2."""
    s = sig[name].dropna(subset=["r_first", "r_pre", "r_last"])
    rows = []
    for y in range(int(test_start[:4]), int(test_end[:4]) + 1):
        tr = s[s.index < pd.Timestamp(f"{y}-01-01")]
        te = s.loc[f"{y}-01-01":f"{y}-12-31"]
        te = te.loc[test_start:test_end]
        if len(tr) < 400 or len(te) == 0:
            continue
        X = np.column_stack([np.ones(len(tr)), tr["r_first"], tr["r_pre"]])
        beta = np.linalg.lstsq(X, tr["r_last"].values, rcond=None)[0]
        pred = beta[0] + beta[1] * te["r_first"].values + beta[2] * te["r_pre"].values
        rows.append(pd.DataFrame({"pred": pred, "y": te["r_last"].values, "bench": tr["r_last"].mean()}, index=te.index).assign(b1=beta[1], b2=beta[2]))
    if not rows:
        return None
    d = pd.concat(rows)
    r2 = 1 - ((d["y"] - d["pred"]) ** 2).sum() / ((d["y"] - d["bench"]) ** 2).sum()
    pnl = np.sign(d["pred"]) * d["y"] * 1e4
    return dict(n=int(len(d)), oos_r2_pct=float(100 * r2), gross_mean=float(pnl.mean()), net_c1_mean=float(pnl.mean() - c1),
                nw_p_net_c1=lib.nw_test((pnl - c1).values)["p_one"], mean_b1=float(d["b1"].mean()), mean_b2=float(d["b2"].mean()))


def roll_week_mask(idx: pd.DatetimeIndex) -> pd.Series:
    out = []
    for d in idx:
        flag = False
        for m in (3, 6, 9, 12):
            first = pd.Timestamp(d.year, m, 1)
            third_fri = first + pd.Timedelta(days=(4 - first.weekday()) % 7 + 14)
            if third_fri - pd.Timedelta(days=1) <= d <= third_fri + pd.Timedelta(days=3):
                flag = True
        out.append(flag)
    return pd.Series(out, index=idx)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("stage", choices=list(lib.SPLITS))
    ap.add_argument("--instruments", default="US500,USTEC,US30,DE40")
    a = ap.parse_args()
    names = a.instruments.split(",")
    start, end = lib.SPLITS[a.stage]
    costs = load_costs()
    sig = load(names, start, end)
    R = {"stage": a.stage, "window": [start, end], "costs_bp": costs, "instruments": names, "coverage": {}, "inst": {}, "us3": {}}
    for n in names:
        s = sig[n].loc[start:end]
        sess = lib.sessions(n, start, end)
        valid = lib.gross_bp(s, "R1").notna().sum()
        R["coverage"][n] = dict(calendar_sessions=int(len(sess)), valid_signal_days=int(valid), missing=int(len(sess) - valid))
    folds = lib.FOLDS
    pvals, keys = [], []
    for n in names:
        R["inst"][n] = {}
        for rule in lib.RULES:
            row = {}
            for cname, cvals in costs.items():
                g, net, d = net_series(sig, n, rule, cvals[n], start, end)
                row[cname] = summarise(net, g, d)
            g, net1, d = net_series(sig, n, rule, costs["c1"][n], start, end)
            row["folds_net_c1"] = fold_means(net1.where(d != 0), folds)
            R["inst"][n][rule] = row
            pvals.append(row["c1"]["p_one"]); keys.append((n, rule))
    if a.stage == "screen":
        q = lib.bh_qvalues(pvals)
        for (n, rule), qq in zip(keys, q):
            R["inst"][n][rule]["bh_q_family16"] = qq
    pf = [n for n in US if n in names]
    if pf:
        R["primary_portfolio"] = pf
        for rule in lib.RULES:
            row = {}
            for cname, cvals in costs.items():
                x = us3_daily(sig, rule, cvals, start, end, pf)
                row[cname] = dict(n=int(len(x)), mean=float(x.mean()), **{k: v for k, v in lib.nw_test(x.values).items() if k in ("t", "p_one")},
                                  sharpe=lib.sharpe(x.values), max_dd_bp=lib.max_dd(x.values))
            x1 = us3_daily(sig, rule, costs["c1"], start, end, pf)
            row["folds_net_c1"] = fold_means(x1, folds)
            row["years_net_c1"] = {int(y): float(v) for y, v in x1.groupby(x1.index.year).mean().items()}
            if rule == "R1":
                lo, hi, p0 = lib.stationary_bootstrap_ci(x1.values)
                row["bootstrap_net_c1"] = dict(ci95=[lo, hi], p_mean_le_0=p0)
                row["breakeven_cost_bp"] = float(x1.mean() + np.mean([costs["c1"][n] for n in pf]))
            R["us3"][rule] = row
        R["us3_conditional_R1"] = conditional(sig, "R1", start, end, costs["c1"], pf)
        R["us3_conditional_R1_first_intraday"] = None
        R["sensitivity"] = {}
        alt = {n: sig[n].copy() for n in pf}
        for n in pf:
            alt[n]["r_first"] = alt[n]["r_first_intraday"]
        x = us3_daily(alt, "R1", costs["c1"], start, end, pf)
        R["sensitivity"]["R1_first_intraday_only_net_c1"] = dict(mean=float(x.mean()), **{k: v for k, v in lib.nw_test(x.values).items() if k in ("t", "p_one")}, n=int(len(x)))
        x1 = us3_daily(sig, "R1", costs["c1"], start, end, pf)
        m = roll_week_mask(x1.index)
        xr = x1[~m]
        R["sensitivity"]["R1_excluding_futures_roll_weeks_net_c1"] = dict(mean=float(xr.mean()), n=int(len(xr)), dropped=int(m.sum()), **{k: v for k, v in lib.nw_test(xr.values).items() if k in ("t", "p_one")})
    ts = {"screen": "2018-01-01", "confirm": "2020-01-01", "partial": "2017-01-01"}[a.stage]
    sig_full = load(names, lib.START, end)
    R["r5"] = {n: r5_oos(sig_full, n, max(ts, start), end, costs["c1"][n]) for n in names}
    out = Path(os.environ.get("H6_OUT", str(lib.H6 / "out")))
    out.mkdir(exist_ok=True)
    (out / f"stage_{a.stage}.json").write_text(json.dumps(R, indent=1, default=float))
    print(f"wrote stage_{a.stage}.json", {n: R["coverage"][n] for n in names})


if __name__ == "__main__":
    main()
