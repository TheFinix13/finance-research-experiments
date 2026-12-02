"""Audit every existing price file (Claude Code, 2026-11-20). Read-only; writes only to output/data_audit/.

SEALED-SPAN RULE (Fiyin's decision of 20 Nov 2026): 2025-01-01 onward is sealed for every instrument.
On a sealed bar this script reads the TIMESTAMP only (counts, gaps, duplicates, order). Every test that
needs a price value (zero/negative, OHLC, outliers, cross-timeframe or cross-source agreement) runs on
bars strictly before 2025-01-01. No sealed price is computed on, stored or printed.

usage: .venv/bin/python scripts/data_audit.py
"""
from __future__ import annotations

import hashlib
import warnings
import json
import re
import sys
from pathlib import Path

import numpy as np
import pandas as pd

warnings.filterwarnings('ignore')
HERE = Path(__file__).resolve().parent
REPO = HERE.parent
GH = REPO.parent
OUT = REPO / "output" / "data_audit"
SEAL = pd.Timestamp("2025-01-01", tz="UTC")
FWD = pd.Timestamp("2026-08-04", tz="UTC")

STORES = [
    ("FRE_tier2", REPO / "data" / "parquet_tier2"),
    ("FRE_intraday", REPO / "data" / "parquet_intraday_2026-10-28"),
    ("MPTA_cache", GH / "multi-pair-trading-agent" / "data" / "parquet"),
    ("MPTA_root", GH / "multi-pair-trading-agent" / "data"),
    ("MPTAP_cache", GH / "multi-pair-trading-agent-product" / "data" / "parquet"),
    ("FETCHED_2026-11-20", REPO / "data" / "fetched_2026-11-20" / "parquet"),
    ("MT5SQUAD_2026-12-02", REPO / "data" / "mt5_squad_2026-12-02" / "parquet"),
    ("MT5SQUAD2_2026-12-02", REPO / "data" / "mt5_squad2_2026-12-02" / "parquet"),
    ("MERGED_2026-12-02", REPO / "data" / "merged_2026-12-02" / "parquet"),
]
TF_SEC = {"M1": 60, "M5": 300, "M15": 900, "H1": 3600, "H4": 14400, "D1": 86400}
ALIASES = {"5m": "M5", "15m": "M15"}
FX = {"EURUSD", "GBPUSD", "USDCAD", "AUDUSD", "NZDUSD", "USDJPY", "USDCHF", "EURGBP", "EURJPY", "GBPJPY",
      "EURCHF", "EURAUD", "AUDJPY", "CADJPY", "AUDNZD", "GBPCHF", "NZDJPY", "XAUUSD", "XAGUSD"}
CRYPTO = {"BTCUSD", "ETHUSD", "BTCUSDT", "ETHUSDT"}


def sha256(p: Path) -> str:
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for c in iter(lambda: f.read(1 << 20), b""):
            h.update(c)
    return h.hexdigest()


def parse_name(p: Path):
    m = re.match(r"([A-Z0-9]+)_(M1|M5|M15|H1|H4|D1)(?:_|\.)", p.name)
    return (m.group(1), m.group(2)) if m else (None, None)


def asset_class(sym: str) -> str:
    if sym in CRYPTO:
        return "crypto"
    if sym in FX:
        return "fx_metal"
    return "other"   # indices, energies: session breaks are normal


def ts_index(df: pd.DataFrame) -> pd.DatetimeIndex:
    idx = pd.DatetimeIndex(df.index)
    if idx.tz is None:
        raise ValueError("naive index")
    return idx.tz_convert("UTC")


def weekend_bar_mask(idx: pd.DatetimeIndex, tf: str) -> np.ndarray:
    """Bars opening in the FX weekend closure: Fri >= 22:00 UTC, all Saturday, Sun < 21:00 UTC (D1: Saturday label)."""
    dow, hr = idx.dayofweek.values, idx.hour.values
    if tf == "D1":
        return dow == 5
    if tf == "H4":   # Dukascopy H4 grid 00,04..20 UTC: Fri 20:00 and Sun 20:00 bars straddle the open/close
        return (dow == 5) | ((dow == 6) & (hr < 20))
    return ((dow == 4) & (hr >= 22)) | (dow == 5) | ((dow == 6) & (hr < 21))


def gap_stats(idx: pd.DatetimeIndex, tf: str, cls: str):
    """Timestamp-only. Gaps that do not span the weekend closure, by missing-bar count."""
    step = TF_SEC[tf]
    if len(idx) < 2:
        return {}
    t = idx.view("int64") // 10**9 if idx.dtype.kind == "M" else idx.astype("int64")
    t = np.asarray(idx.tz_convert("UTC").tz_localize(None).astype("datetime64[s]").astype("int64"))
    d = np.diff(t)
    gi = np.where(d > step)[0]
    wk_gaps = intra = 0
    missing_intra = 0
    biggest = []
    for i in gi:
        a, b = idx[i], idx[i + 1]
        # does the gap contain a Saturday 12:00 UTC?
        sat = a.normalize() + pd.Timedelta(days=(5 - a.dayofweek) % 7, hours=12)
        spans_weekend = (cls != "crypto") and (a < sat < b)
        if spans_weekend:
            wk_gaps += 1
        else:
            intra += 1
            missing_intra += int(d[i] // step) - 1
            biggest.append((int(d[i] // step) - 1, str(a), str(b)))
    biggest.sort(reverse=True)
    by_year = {}
    for n, a, b in biggest:
        by_year[a[:4]] = by_year.get(a[:4], 0) + 1
    return dict(gaps_total=int(len(gi)), gaps_weekend=wk_gaps, gaps_intraweek=intra,
                missing_bars_intraweek=missing_intra, largest_intraweek=biggest[:5],
                intraweek_gaps_by_year=by_year)


def roll_aggregate(src: pd.DataFrame, offset_h: int, shift_days: int, step: str = "1D"):
    key = (src.index - pd.Timedelta(hours=offset_h)).floor(step) + pd.Timedelta(days=shift_days)
    g = src.groupby(key)
    return pd.DataFrame({"open": g["open"].first(), "high": g["high"].max(), "low": g["low"].min(),
                         "close": g["close"].last()})


def match_rate(a: pd.DataFrame, b: pd.DataFrame, rel=1e-5):
    j = a.join(b, how="inner", lsuffix="_a", rsuffix="_b")
    if len(j) == 0:
        return None
    out = {"n": int(len(j))}
    for c in ("open", "high", "low", "close"):
        out[c] = float((np.abs(j[c + "_a"] - j[c + "_b"]) <= rel * np.abs(j[c + "_b"])).mean())
    return out


def audit_file(store: str, p: Path):
    sym, tf = parse_name(p)
    r = {"store": store, "file": p.name, "path": str(p), "symbol": sym, "tf": tf, "sha256": sha256(p),
         "bytes": p.stat().st_size}
    if sym is None:
        r["error"] = "unparsed filename"
        return r, None
    cls = asset_class(sym)
    r["class"] = cls
    df = pd.read_parquet(p)
    r["columns"] = list(df.columns)
    r["index_dtype"] = str(df.index.dtype)
    try:
        idx = ts_index(df)
    except Exception as e:  # noqa
        r["error"] = f"index: {e}"
        return r, None
    r["rows"] = int(len(df))
    r["first"], r["last"] = str(idx.min()), str(idx.max())
    r["monotonic_increasing"] = bool(idx.is_monotonic_increasing)
    r["duplicates"] = int(idx.duplicated().sum())
    r["sealed_rows"] = int((idx >= SEAL).sum())
    r["fwd_rows_from_2026_08_04"] = int((idx >= FWD).sum())
    r["index_name"] = df.index.name
    # off-grid timestamps (timezone-shift symptom)
    step = TF_SEC[tf]
    secs = np.asarray(idx.tz_convert("UTC").tz_localize(None).astype("datetime64[s]").astype("int64"))
    if tf == "D1":
        r["off_grid_rows"] = int((secs % 86400 != 0).sum())
    else:
        r["off_grid_rows"] = int((secs % step != 0).sum())
    sidx = idx.sort_values().drop_duplicates()
    if cls != "crypto" or True:
        wk = weekend_bar_mask(idx, tf)
        r["weekend_bars_all_rows"] = int(wk.sum())
    r.update(gap_stats(sidx, tf, cls))
    # weekly-open hour by season (timezone check), timestamps only, H1/M15/M5/H4
    if tf in ("H1", "M15", "M5", "H4") and cls == "fx_metal":
        s = pd.Series(sidx, index=sidx)
        wkkey = (sidx - pd.Timedelta(hours=12)).to_period("W-FRI")  # week starts after Friday close
        first = s.groupby(wkkey).first()
        summer = first[(first.dt.month >= 4) & (first.dt.month <= 9)]
        winter = first[(first.dt.month <= 2) | (first.dt.month >= 12)]
        r["weekly_open_hour_summer"] = {str(k): int(v) for k, v in summer.dt.hour.value_counts().head(4).items()}
        r["weekly_open_hour_winter"] = {str(k): int(v) for k, v in winter.dt.hour.value_counts().head(4).items()}
    # ---- price checks on pre-seal bars only ----
    pre = df[idx < SEAL].copy()
    pre.index = idx[idx < SEAL]
    pre = pre[~pre.index.duplicated(keep="first")].sort_index()
    del df
    r["pre_seal_rows"] = int(len(pre))
    if len(pre) == 0:
        r["pre_seal_note"] = "no bars before 2025-01-01"
        return r, None
    o, h, l, c = (pre[k].to_numpy(float) for k in ("open", "high", "low", "close"))
    v = pre["volume"].to_numpy(float) if "volume" in pre else np.zeros(len(pre))
    r["pre_nan"] = int(np.isnan(pre[["open", "high", "low", "close"]].to_numpy()).any(axis=1).sum())
    r["pre_nonpositive"] = int(((pre[["open", "high", "low", "close"]].to_numpy() <= 0)).any(axis=1).sum())
    tol = 1e-9
    viol = (h < np.maximum(o, c) - tol) | (l > np.minimum(o, c) + tol) | (h < l - tol)
    r["pre_ohlc_violations"] = int(viol.sum())
    flat = (o == h) & (h == l) & (l == c)
    r["pre_flat_bars"] = int(flat.sum())
    r["pre_zero_volume_bars"] = int((v <= 0).sum())
    r["pre_flat_zero_volume_bars"] = int((flat & (v <= 0)).sum())
    fz = pre.index[flat & (v <= 0)]
    r["pre_flat_zero_vol_by_year"] = {str(k): int(n) for k, n in pd.Series(1, index=fz).groupby(fz.year).sum().items()}
    r["pre_first_bar_flat_zero_vol_run"] = int(np.argmin(flat & (v <= 0))) if (flat & (v <= 0)).any() else 0
    wkp = weekend_bar_mask(pre.index, tf) & (cls != "crypto")
    r["pre_weekend_bars"] = int(wkp.sum())
    r["pre_weekend_bars_nonflat"] = int((wkp & ~(flat & (v <= 0))).sum())
    # outliers on real (non-padded) bars
    real = ~(flat & (v <= 0))
    cc = pd.Series(c[real], index=pre.index[real])
    ret = np.log(cc).diff().dropna()
    if len(ret) > 200:
        mad = ret.abs().rolling(1000, min_periods=200).median().shift(1) * 1.4826 / 0.6745 * 0.6745
        sig = (ret.abs().rolling(1000, min_periods=200).median().shift(1)) * 1.4826
        z = (ret / sig).replace([np.inf, -np.inf], np.nan)
        r["pre_outliers_gt8sigma"] = int((z.abs() > 8).sum())
        r["pre_outliers_gt15sigma"] = int((z.abs() > 15).sum())
        nxt = ret.shift(-1)
        spike = (z.abs() > 8) & (np.sign(nxt) == -np.sign(ret)) & (nxt.abs() > 0.8 * ret.abs())
        r["pre_spike_reversals"] = int(spike.sum())
        top = z.abs().sort_values(ascending=False).head(4)
        r["pre_top_outliers"] = [(str(k), round(float(z[k]), 1), round(float(ret[k]) * 100, 3)) for k in top.index]
        r["pre_max_abs_ret_pct"] = round(float(ret.abs().max()) * 100, 3)
    return r, pre


def cross_tf(pre_by_key: dict):
    """Daily-roll consistency among TFs of the same instrument, pre-seal bars only."""
    out = []
    syms = sorted({s for s, _ in pre_by_key})
    for s in syms:
        have = {tf: pre_by_key[(s, tf)] for (ss, tf) in pre_by_key if ss == s}
        for lo, hi, step in (("H4", "D1", "1D"), ("H1", "D1", "1D"), ("H1", "H4", "4h"), ("M15", "H1", "1h"), ("M5", "H1", "1h")):
            if lo in have and hi in have:
                a, b = have[lo], have[hi]
                lo_t = max(a.index.min(), b.index.min()).normalize() + pd.Timedelta(days=7)
                hi_t = min(a.index.max(), b.index.max()) - pd.Timedelta(days=7)
                a = a[(a.index >= lo_t) & (a.index <= hi_t)]
                b = b[(b.index >= lo_t) & (b.index <= hi_t)]
                if len(a) < 100 or len(b) < 50:
                    continue
                best = None
                if step == "1D":
                    for off in range(0, 24):
                        for sh in (-1, 0, 1):
                            agg = roll_aggregate(a, off, sh, "1D")
                            agg.index = agg.index.tz_convert("UTC") if agg.index.tz else agg.index
                            m = match_rate(agg, b)
                            if m and (best is None or m["close"] + m["open"] > best[2]["close"] + best[2]["open"]):
                                best = (off, sh, m)
                    out.append(dict(symbol=s, lo=lo, hi=hi, best_offset_hours=best[0], best_label_shift_days=best[1],
                                    **{k: (round(v, 4) if isinstance(v, float) else v) for k, v in best[2].items()}))
                else:
                    key = a.index.floor(step)
                    g = a.groupby(key)
                    agg = pd.DataFrame({"open": g["open"].first(), "high": g["high"].max(), "low": g["low"].min(),
                                        "close": g["close"].last()})
                    m = match_rate(agg, b)
                    if m:
                        out.append(dict(symbol=s, lo=lo, hi=hi, best_offset_hours=0, best_label_shift_days=0,
                                        **{k: (round(v, 4) if isinstance(v, float) else v) for k, v in m.items()}))
    return out


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    rows, pres = [], {}
    for store, d in STORES:
        for p in sorted(d.glob("*.parquet")):
            r, pre = audit_file(store, p)
            rows.append(r)
            if pre is not None:
                pres[(r["symbol"], r["tf"], store)] = pre
            print(store, p.name, r.get("rows"), r.get("first", "")[:10], r.get("last", "")[:10], flush=True)
    pk = {}
    for pri in ("MPTA_cache", "FRE_tier2", "FRE_intraday", "FETCHED_2026-11-20"):
        for (s_, tf_, st_), v in pres.items():
            if st_ == pri and (s_, tf_) not in pk:
                pk[(s_, tf_)] = v
    ct = cross_tf(pk)
    (OUT / "file_audit.json").write_text(json.dumps(rows, indent=1, default=str))
    (OUT / "cross_tf.json").write_text(json.dumps(ct, indent=1, default=str))
    print("done", len(rows), "files;", len(ct), "cross-tf comparisons")


if __name__ == "__main__":
    main()
