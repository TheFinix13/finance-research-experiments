"""Amendment 4 item 2 and 3: descriptive volatility/news cuts for Study B (pooled dev + sealed), plus two-sided t for R1-R4. No gates."""
import json

import numpy as np
import pandas as pd

import lib
import run_exness as B

START, END = "2023-06-26", "2026-12-03"
M15 = pd.Timedelta(minutes=15)


def rv_series(name, m, start, end):
    s = lib.sessions(name, start, end)
    out = {}
    for day, r in s.iterrows():
        n = int(round((r["close"] - lib.M30 - r["open"]) / M15))
        grid = r["open"] + pd.to_timedelta(np.arange(n + 1) * 15, unit="m")
        p = lib.price_at(m, grid, pd.Timedelta(minutes=16))
        out[day] = np.sqrt(np.sum(np.diff(np.log(p)) ** 2)) if not np.isnan(p).any() else np.nan
    return pd.Series(out)


def two_sided(x):
    t = lib.nw_test(x.values)
    return dict(n=t["n"], mean=t["mean"], t=t["t"], p_two=2 * min(t["p_one"], 1 - t["p_one"]))


def main():
    sig, rv = {}, {}
    for n in B.US:
        sig[n] = B.build(n, START, END)
        rv[n] = rv_series(n, B.load(n), START, END)
    news = lib.news_dates()
    res = {"two_sided_gross_us3": {}, "conditional_R1": {}}
    for rule in lib.RULES:
        G = pd.DataFrame({n: lib.gross_bp(sig[n], rule).where(lib.direction(sig[n], rule) != 0, 0.0) for n in B.US}).dropna().mean(axis=1)
        res["two_sided_gross_us3"][rule] = two_sided(G)
    # R1 net at actual spread, US3 equal weight
    X, G = {}, {}
    for n in B.US:
        g, nn, d = B.net(sig[n], "R1")
        X[n], G[n] = nn.where(g.notna()), g.where(d != 0, 0.0)
    X = pd.DataFrame(X).dropna().mean(axis=1)
    G = pd.DataFrame(G).dropna().mean(axis=1)
    ref = rv["US500"].reindex(G.index)
    ter = lib.vol_tercile(ref.reset_index(drop=True))
    ter.index = ref.index
    res["conditional_R1"]["vol"] = {name: dict(n=int((ter == k).sum()), gross=float(G[ter == k].mean()), net=float(X[ter == k].mean()),
                                               gross_t=lib.nw_test(G[ter == k].values)["t"]) for name, k in (("low", 0), ("mid", 1), ("high", 2))}
    res["conditional_R1"]["vol"]["high_minus_low_gross"] = lib.welch(G[ter == 2].values, G[ter == 0].values)
    res["conditional_R1"]["vol"]["terciles_defined_on_sessions"] = int(ter.notna().sum())
    isn = pd.Series([d.date() in (news["NFP"] | news["CPI"] | news["FOMC"]) for d in G.index], index=G.index)
    res["conditional_R1"]["news"] = dict(
        news=dict(n=int(isn.sum()), gross=float(G[isn].mean()), net=float(X[isn].mean())),
        other=dict(n=int((~isn).sum()), gross=float(G[~isn].mean()), net=float(X[~isn].mean())),
        news_minus_other_gross=lib.welch(G[isn].values, G[~isn].values),
        by_type={k: dict(n=int(pd.Series([d.date() in v for d in G.index], index=G.index).sum()),
                         gross=float(G[pd.Series([d.date() in v for d in G.index], index=G.index)].mean())) for k, v in news.items()})
    (lib.H6 / "out" / "studyB_conditional.json").write_text(json.dumps(res, indent=1, default=float))
    print(json.dumps(res, indent=1, default=float))


if __name__ == "__main__":
    main()
