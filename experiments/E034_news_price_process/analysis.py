"""E034 Stage 1: scheduled-news price-process characterisation on EURUSD M5.

Implements PROTOCOL.md sections 3-4 exactly: frozen 349-event calendar, matched controls
(same weekday, same clock minute, non-event weeks within +-26 weeks, CHF de-peg week out,
target 20 / minimum 8 per event), locked horizons, locked stop grid, bootstrap 95% CIs over
events (5,000 resamples, seed 42), BH at alpha 0.10. Descriptive only: no strategy outcome,
no R, no Sharpe. Writes results.json and prints the summary used by REPORT.md.

Implementation notes (data handling, not metric changes; disclosed in the report):
- A window [a, b) in minutes holds the M5 bars whose open time t satisfies t0+a <= t < t0+b.
- The t0 bar must exist and the [0,+30) window must be complete (6 bars); the pre-window
  [-60,-5) needs >= 9 of 11 bars; [0,+60) >= 10 of 12; [0,+240) >= 38 of 48. An event or
  control candidate failing this is unusable.
- RV in a window chains log returns from the first bar's open through the closes.
- Controls are chosen deterministically: candidates ordered by |week offset|, earlier week
  first on ties; the first 20 usable are taken.
- One-sided bootstrap p for ratio > 1 (or rho != 0 two-sided), add-one corrected.

usage: python3 experiments/E034_news_price_process/analysis.py
"""
from __future__ import annotations

import hashlib
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

import numpy as np
import pandas as pd

REPO = Path(__file__).resolve().parents[2]
HERE = Path(__file__).resolve().parent
PARQUET = Path("/Users/the1finix/Documents/GitHub/multi-pair-trading-agent/data/parquet/EURUSD_M5.parquet")
CALENDAR = REPO / "programs" / "E033" / "data" / "news_calendar_frozen_2026-07-24.json"
CAL_SHA = "cfd186021ea87a5a"

SPAN = ("2015-01-01", "2025-12-31")
HORIZONS = {"pre": (-60, -5), "h05": (0, 5), "h30": (0, 30), "h60": (0, 60), "h240": (0, 240)}
MIN_BARS = {"pre": 9, "h05": 1, "h30": 6, "h60": 10, "h240": 38}
STOPS_PIPS = (10, 15, 20, 30, 45, 60)
PIP = 0.0001
N_BOOT, SEED = 5000, 42
TARGET_CONTROLS, MIN_CONTROLS = 20, 8
CHF_WEEK = (datetime(2015, 1, 12, tzinfo=timezone.utc), datetime(2015, 1, 19, tzinfo=timezone.utc))


def typ(title: str) -> str:
    if "NFP" in title or "Employment" in title:
        return "NFP"
    if "Consumer Price" in title:
        return "CPI"
    return "FOMC"


def bh(pvals: list[float], alpha: float = 0.10) -> list[bool]:
    m = len(pvals)
    order = np.argsort(pvals)
    passed = [False] * m
    thresh = 0
    for rank, idx in enumerate(order, 1):
        if pvals[idx] <= alpha * rank / m:
            thresh = rank
    for rank, idx in enumerate(order, 1):
        passed[idx] = rank <= thresh
    return passed


class Bars:
    def __init__(self):
        df = pd.read_parquet(PARQUET)
        df = df[(df.index >= SPAN[0]) & (df.index <= SPAN[1] + " 23:59:59")]
        self.t = df.index.astype("datetime64[s, UTC]").view("int64")   # epoch seconds, any source unit
        self.o = df["open"].to_numpy(float)
        self.h = df["high"].to_numpy(float)
        self.l = df["low"].to_numpy(float)
        self.c = df["close"].to_numpy(float)
        self.n = len(df)

    def window(self, t0: int, a: int, b: int):
        lo = np.searchsorted(self.t, t0 + a * 60, "left")
        hi = np.searchsorted(self.t, t0 + b * 60, "left")
        return lo, hi

    def has_t0(self, t0: int) -> bool:
        i = np.searchsorted(self.t, t0, "left")
        return i < self.n and self.t[i] == t0


def usable(bars: Bars, t0: int) -> bool:
    if not bars.has_t0(t0):
        return False
    for k, (a, b) in HORIZONS.items():
        lo, hi = bars.window(t0, a, b)
        if hi - lo < MIN_BARS[k]:
            return False
    return True


def measure(bars: Bars, t0: int) -> dict:
    out = {}
    i0 = np.searchsorted(bars.t, t0, "left")
    p0 = bars.o[i0]
    for k, (a, b) in HORIZONS.items():
        lo, hi = bars.window(t0, a, b)
        px = np.concatenate([[bars.o[lo]], bars.c[lo:hi]])
        r = np.diff(np.log(px))
        out[f"rv_{k}"] = float(np.sum(r * r))
        out[f"range_{k}"] = float(bars.h[lo:hi].max() - bars.l[lo:hi].min())
        if k == "pre":
            out["sigma_pre"] = float(np.std(r))
    lo, hi = bars.window(t0, 0, 30)
    out["exc_down"] = float(p0 - bars.l[lo:hi].min())
    out["exc_up"] = float(bars.h[lo:hi].max() - p0)
    px30 = np.concatenate([[bars.o[lo]], bars.c[lo:hi]])
    r30 = np.diff(np.log(px30))
    s = out["sigma_pre"]
    out["jumps_h30"] = int(np.sum(np.abs(r30) > 4 * s)) if s > 0 else 0
    c05 = bars.c[i0]
    out["r_0_5"] = float(np.log(c05 / p0))
    out["r_5_30"] = float(np.log(bars.c[hi - 1] / c05))
    lo60, hi60 = bars.window(t0, 0, 60)
    out["r_5_60"] = float(np.log(bars.c[hi60 - 1] / c05))
    return out


def main() -> None:
    assert hashlib.sha256(CALENDAR.read_bytes()).hexdigest().startswith(CAL_SHA), "calendar fixture changed"
    cal = json.loads(CALENDAR.read_text())["events"]
    bars = Bars()

    events = [{"t": datetime.fromisoformat(e["time_utc"]), "type": typ(e["title"])} for e in cal]
    event_dates = set()
    for e in events:
        d = e["t"].date()
        for off in (-1, 0, 1):             # +-1 trading day, realised as +-1 weekday
            dd = d + timedelta(days=off)
            event_dates.add(dd)

    rng = np.random.default_rng(SEED)
    rows, dropped_cov, dropped_ctl = [], 0, 0
    for e in events:
        t0 = int(e["t"].timestamp())
        if not usable(bars, t0):
            dropped_cov += 1
            continue
        ctls = []
        for k in range(1, 27):
            for sgn in (-1, 1):
                cand = e["t"] + timedelta(weeks=sgn * k)
                if CHF_WEEK[0] <= cand < CHF_WEEK[1]:
                    continue
                if any((cand.date() + timedelta(days=o)) in event_dates for o in (-1, 0, 1)):
                    continue
                ct0 = int(cand.timestamp())
                if usable(bars, ct0):
                    ctls.append(ct0)
            if len(ctls) >= TARGET_CONTROLS:
                break
        if len(ctls) < MIN_CONTROLS:
            dropped_ctl += 1
            continue
        m = measure(bars, t0)
        m["type"], m["year"] = e["type"], e["t"].year
        m["n_controls"] = len(ctls)
        m["controls"] = [measure(bars, ct0) for ct0 in ctls[:TARGET_CONTROLS]]
        rows.append(m)

    n_ev = len(rows)
    print(f"events usable {n_ev}/349 (coverage dropped {dropped_cov}, control-starved {dropped_ctl})")
    underpowered = n_ev < 200

    def per_event_ratio(key: str) -> np.ndarray:
        out = []
        for m in rows:
            denom = float(np.median([c[key] for c in m["controls"]]))
            if denom > 0:
                out.append(m[key] / denom)
        return np.asarray(out)

    def boot_ci(stat_fn, n_items: int):
        idx = rng.integers(0, n_items, (N_BOOT, n_items))
        vals = np.array([stat_fn(ix) for ix in idx])
        return vals, (float(np.percentile(vals, 2.5)), float(np.percentile(vals, 97.5)))

    res = {"n_events": n_ev, "dropped_coverage": dropped_cov, "dropped_controls": dropped_ctl,
           "control_count_distribution": {str(k): sum(1 for m in rows if m["n_controls"] == k)
                                          for k in sorted({m["n_controls"] for m in rows})},
           "underpowered": underpowered}

    # Metrics 1-2 and placebo: per-event ratios, mean with bootstrap CI over events.
    ratio_p = {}
    for name, key in [("rv", "rv_"), ("range", "range_")]:
        for hz in ("h30", "h05", "h60", "h240", "pre"):
            r = per_event_ratio(key + hz)
            vals, ci = boot_ci(lambda ix, r=r: float(np.mean(r[ix])), len(r))
            p = (1 + int(np.sum(vals <= 1.0))) / (N_BOOT + 1)
            res[f"{name}_ratio_{hz}"] = {"mean": float(np.mean(r)), "median": float(np.median(r)),
                                         "ci": ci, "p_gt1": p, "n": len(r)}
            if hz == "h30":
                ratio_p[name] = p

    # Metric 3: excursion probability per stop, per direction, event vs pooled-control.
    exc = {}
    for direction in ("down", "up"):
        ev_x = np.array([m[f"exc_{direction}"] for m in rows])
        ct_x = [np.array([c[f"exc_{direction}"] for c in m["controls"]]) for m in rows]
        per_s = {}
        pvals = []
        for S in STOPS_PIPS:
            thr = S * PIP

            def stat(ix):
                fe = float(np.mean(ev_x[ix] > thr))
                fc = float(np.mean(np.concatenate([ct_x[i] for i in ix]) > thr))
                return fe / fc if fc > 0 else np.inf

            vals, ci = boot_ci(stat, n_ev)
            fin = vals[np.isfinite(vals)]
            p = (1 + int(np.sum(fin <= 1.0))) / (len(fin) + 1)
            fe0 = float(np.mean(ev_x > thr))
            fc0 = float(np.mean(np.concatenate(ct_x) > thr))
            per_s[str(S)] = {"event_frac": fe0, "control_frac": fc0,
                             "ratio": fe0 / fc0 if fc0 > 0 else None, "ci": ci, "p_gt1": p}
            pvals.append(p)
        flags = bh(pvals)
        for S, f in zip(STOPS_PIPS, flags):
            per_s[str(S)]["bh_pass"] = bool(f)
        exc[direction] = per_s
    res["excursion"] = exc
    ratio_p["excursion"] = min(min(v["p_gt1"] for v in exc[d].values()) for d in exc)

    # Metric 4: jump-count ratio of means.
    ev_j = np.array([m["jumps_h30"] for m in rows], float)
    ct_j = np.array([np.mean([c["jumps_h30"] for c in m["controls"]]) for m in rows])

    def jstat(ix):
        den = float(np.mean(ct_j[ix]))
        return float(np.mean(ev_j[ix])) / den if den > 0 else np.inf

    vals, ci = boot_ci(jstat, n_ev)
    fin = vals[np.isfinite(vals)]
    p = (1 + int(np.sum(fin <= 1.0))) / (len(fin) + 1)
    res["jump_ratio_h30"] = {"event_mean": float(np.mean(ev_j)), "control_mean": float(np.mean(ct_j)),
                             "ratio": float(np.mean(ev_j) / np.mean(ct_j)), "ci": ci, "p_gt1": p}
    ratio_p["jumps"] = p

    # Metric 5: persistence. Pooled primary [0,+5] vs [+5,+30]; per type for the section-6 gate.
    from scipy.stats import spearmanr

    def pers(sel: list[int], k2: str):
        a = np.array([rows[i]["r_0_5"] for i in sel])
        b = np.array([rows[i][k2] for i in sel])
        rho0 = float(spearmanr(a, b).statistic)
        idx = rng.integers(0, len(sel), (N_BOOT, len(sel)))
        boots = np.array([spearmanr(a[ix], b[ix]).statistic for ix in idx])
        ci = (float(np.percentile(boots, 2.5)), float(np.percentile(boots, 97.5)))
        p = 2 * min((1 + int(np.sum(boots <= 0))) / (N_BOOT + 1),
                    (1 + int(np.sum(boots >= 0))) / (N_BOOT + 1))
        return {"rho": rho0, "ci": ci, "p_two_sided": min(p, 1.0), "n": len(sel)}

    all_ix = list(range(n_ev))
    res["persistence_pooled"] = {"r5_30": pers(all_ix, "r_5_30"), "r5_60": pers(all_ix, "r_5_60")}
    ratio_p["persistence"] = res["persistence_pooled"]["r5_30"]["p_two_sided"]
    per_type = {}
    type_p, type_keys = [], []
    for ty in ("NFP", "CPI", "FOMC"):
        sel = [i for i in all_ix if rows[i]["type"] == ty]
        if len(sel) >= 10:
            per_type[ty] = {"r5_30": pers(sel, "r_5_30"), "r5_60": pers(sel, "r_5_60")}
            for hk in ("r5_30", "r5_60"):
                type_p.append(per_type[ty][hk]["p_two_sided"])
                type_keys.append((ty, hk))
    flags = bh(type_p)
    for (ty, hk), f in zip(type_keys, flags):
        per_type[ty][hk]["bh_pass"] = bool(f)
    res["persistence_per_type"] = per_type

    # Family BH over the five primaries.
    fam = ["rv", "range", "excursion", "jumps", "persistence"]
    fam_p = [ratio_p[k] for k in fam]
    fam_pass = bh(fam_p)
    res["primary_family"] = {k: {"p": p, "bh_pass": bool(f)} for k, p, f in zip(fam, fam_p, fam_pass)}

    # Secondaries: per-type and per-year RV ratio at [0,+30].
    def rv_ratio_for(sel):
        r = []
        for i in sel:
            den = float(np.median([c["rv_h30"] for c in rows[i]["controls"]]))
            if den > 0:
                r.append(rows[i]["rv_h30"] / den)
        return {"mean": float(np.mean(r)), "median": float(np.median(r)), "n": len(r)} if r else None

    res["rv_h30_by_type"] = {ty: rv_ratio_for([i for i in all_ix if rows[i]["type"] == ty])
                             for ty in ("NFP", "CPI", "FOMC")}
    res["rv_h30_by_year"] = {str(y): rv_ratio_for([i for i in all_ix if rows[i]["year"] == y])
                             for y in sorted({m["year"] for m in rows})}

    # Verdict per section 7.
    h1 = res["rv_ratio_h30"]["ci"][0] > 1.0 and res["primary_family"]["rv"]["bh_pass"]
    h2 = all(exc[d][str(S)]["bh_pass"] and (exc[d][str(S)]["ratio"] or 0) > 1.0
             for d in ("down", "up") for S in STOPS_PIPS)
    h3 = any(per_type[ty][hk].get("bh_pass") and
             (per_type[ty][hk]["ci"][0] > 0 or per_type[ty][hk]["ci"][1] < 0)
             for ty in per_type for hk in ("r5_30", "r5_60"))
    if underpowered:
        verdict = "underpowered"
    elif res["rv_ratio_h30"]["ci"][0] <= 1.0:
        verdict = "null"
    elif h1 and h2 and h3:
        verdict = "characterised_tradable_candidate"
    elif h1 and h2:
        verdict = "characterised"
    else:
        verdict = "null" if not h1 else "characterised_partial_h2_failed"
    res["h1"], res["h2"], res["h3"], res["verdict"] = bool(h1), bool(h2), bool(h3), verdict

    (HERE / "results.json").write_text(json.dumps(res, indent=1))
    print(json.dumps({k: res[k] for k in ("rv_ratio_h30", "rv_ratio_pre", "range_ratio_h30",
                                          "jump_ratio_h30", "persistence_pooled", "primary_family",
                                          "h1", "h2", "h3", "verdict")}, indent=1))
    print("written", HERE / "results.json")


if __name__ == "__main__":
    main()
