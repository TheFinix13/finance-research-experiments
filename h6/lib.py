"""H6 last-30-minute index momentum: data, signals, statistics. Frozen by h6/PROTOCOL.md (sha256 in h6/PROTOCOL.sha256)."""
from __future__ import annotations

import datetime as dt
import lzma
import math
import struct
from pathlib import Path

import numpy as np
import pandas as pd

H6 = Path(__file__).resolve().parent
CACHE = H6 / "cache"
DATA = H6 / "data"
REPO_MAIN = Path("/Users/the1finix/Documents/GitHub/finance-research-experiments")

INSTRUMENTS = {
    "US500": dict(duka="USA500IDXUSD", cal="XNYS", mt5="US500m", point=0.01, us=True),
    "USTEC": dict(duka="USATECHIDXUSD", cal="XNYS", mt5="USTECm", point=0.01, us=True),
    "US30": dict(duka="USA30IDXUSD", cal="XNYS", mt5="US30m", point=0.1, us=True),
    "DE40": dict(duka="DEUIDXEUR", cal="XETR", mt5="DE30m", point=0.1, us=False),
}
DIVISOR = 1000.0
START, END = "2015-01-01", "2026-12-03"
SPLITS = {  # Study A after amendment 3 (the registered 2022-2026 split names are superseded)
    "screen": ("2015-01-01", "2019-12-31"),
    "confirm": ("2020-01-01", "2023-06-25"),
    "partial": ("2015-01-01", "2018-08-13"),  # amendment 5
}
FOLDS = [("2015-01-01", "2016-12-31"), ("2017-01-01", "2018-12-31"), ("2019-01-01", "2020-12-31"),
         ("2021-01-01", "2022-12-31"), ("2023-01-01", "2023-06-25")]
RULES = ["R1", "R2", "R3", "R4"]
STALE = pd.Timedelta(minutes=6)  # a bar stamped T-6min closes at T-5min: price at most 5 minutes old
M30 = pd.Timedelta(minutes=30)


def decode_day(blob: bytes, day: dt.date) -> pd.DataFrame:
    if not blob:
        return pd.DataFrame()
    raw = lzma.decompress(blob)
    n = len(raw) // 24
    if n == 0:
        return pd.DataFrame()
    arr = np.frombuffer(raw[: n * 24], dtype=np.dtype([("s", ">u4"), ("o", ">u4"), ("c", ">u4"), ("l", ">u4"), ("h", ">u4"), ("v", ">f4")]))
    t0 = pd.Timestamp(day, tz="UTC")
    return pd.DataFrame({
        "time": t0 + pd.to_timedelta(arr["s"].astype("int64"), unit="s"),
        "open": arr["o"] / DIVISOR, "high": arr["h"] / DIVISOR, "low": arr["l"] / DIVISOR,
        "close": arr["c"] / DIVISOR, "volume": arr["v"].astype("float64"),
    })


def build_m1(name: str) -> pd.DataFrame:
    """Decode every cached day file for one instrument into one UTC-indexed M1 frame (cached as parquet)."""
    out = DATA / f"{name}_M1.parquet"
    folder = CACHE / INSTRUMENTS[name]["duka"]
    files = sorted(folder.glob("*.bi5"))
    if out.exists() and out.stat().st_mtime > max(f.stat().st_mtime for f in files):
        return pd.read_parquet(out)
    frames, empty = [], []
    for f in files:
        d = dt.date.fromisoformat(f.stem)
        df = decode_day(f.read_bytes(), d)
        (frames if len(df) else empty).append(df if len(df) else d)
    m1 = pd.concat(frames).drop_duplicates("time").sort_values("time").set_index("time")
    DATA.mkdir(exist_ok=True)
    m1.to_parquet(out)
    return m1


def sessions(name: str, start: str, end: str) -> pd.DataFrame:
    """Full sessions only (no holidays, no early closes), with UTC open/close and previous session close."""
    import exchange_calendars as xc
    cal = xc.get_calendar(INSTRUMENTS[name]["cal"])
    sch = cal.schedule
    early = set(cal.early_closes)
    sch = sch.loc[(sch.index >= pd.Timestamp(start)) & (sch.index <= pd.Timestamp(end))]
    full = sch.loc[[d for d in sch.index if d not in early]].copy()
    prev_close = {}
    for d in full.index:
        prev_close[d] = cal.schedule.loc[cal.previous_session(d), "close"]
    full["prev_close"] = pd.Series(prev_close)
    # Dukascopy day files start at 00:00 UTC; the open/close columns are already tz-aware UTC
    full["open"] = pd.to_datetime(full["open"], utc=True)
    full["close"] = pd.to_datetime(full["close"], utc=True)
    full["prev_close"] = pd.to_datetime(full["prev_close"], utc=True)
    return full[["open", "close", "prev_close"]]


def price_at(m1: pd.DataFrame, T: pd.Series | pd.DatetimeIndex, stale: pd.Timedelta = STALE) -> np.ndarray:
    """Last known BID at time T: close of the latest M1 bar stamped before T, NaN if that bar is more than 6 minutes before T."""
    times = m1.index.values.astype("datetime64[ns]")
    closes = m1["close"].to_numpy()
    Tn = pd.DatetimeIndex(T).tz_convert("UTC").tz_localize(None).values.astype("datetime64[ns]")
    idx = np.searchsorted(times, Tn, side="left") - 1
    ok = idx >= 0
    idx = np.clip(idx, 0, len(times) - 1)
    lag = Tn - times[idx]
    ok &= lag <= stale.to_timedelta64()
    return np.where(ok, closes[idx], np.nan)


def signals(name: str, start: str, end: str, m1: pd.DataFrame | None = None, with_vol: bool = True, stale: pd.Timedelta = STALE) -> pd.DataFrame:
    """One row per full session in [start, end]. r_* in log returns. Uses only prices at or before each anchor."""
    m1 = build_m1(name) if m1 is None else m1
    s = sessions(name, start, end)
    O, C, Cp = s["open"], s["close"], s["prev_close"]
    P = {
        "prev": price_at(m1, Cp, stale), "open": price_at(m1, O, stale), "o30": price_at(m1, O + M30, stale),
        "c60": price_at(m1, C - 2 * M30, stale), "c30": price_at(m1, C - M30, stale), "close": price_at(m1, C, stale),
    }
    df = pd.DataFrame(index=s.index)
    df["r_first"] = np.log(P["o30"] / P["prev"])
    df["r_first_intraday"] = np.log(P["o30"] / P["open"])
    df["r_pre"] = np.log(P["c30"] / P["c60"])
    df["r_body"] = np.log(P["c30"] / P["o30"])
    df["r_last"] = np.log(P["close"] / P["c30"])
    df["p_entry"] = P["c30"]
    df["p_exit"] = P["close"]
    df["entry_utc"] = C - M30
    if with_vol:
        n = int(round((C.iloc[0] - M30 - O.iloc[0]) / pd.Timedelta(minutes=5)))
        rv = np.full(len(s), np.nan)
        for i, (o, c) in enumerate(zip(O, C)):
            n_i = int(round((c - M30 - o) / pd.Timedelta(minutes=5)))
            grid = o + pd.to_timedelta(np.arange(n_i + 1) * 5, unit="m")
            p = price_at(m1, grid, stale)
            if np.isnan(p).any():
                continue
            rv[i] = math.sqrt(np.sum(np.diff(np.log(p)) ** 2))
        df["rv"] = rv
    return df


def vol_tercile(rv: pd.Series, window: int = 250, min_obs: int = 120) -> pd.Series:
    """Causal tercile of today's RV against the previous `window` sessions' RV (today excluded): 0 low, 1 mid, 2 high."""
    out = pd.Series(np.nan, index=rv.index)
    vals = rv.to_numpy()
    for i in range(len(vals)):
        hist = vals[max(0, i - window):i]
        hist = hist[~np.isnan(hist)]
        if len(hist) < min_obs or np.isnan(vals[i]):
            continue
        rank = (hist < vals[i]).mean()
        out.iloc[i] = 2 if rank > 2 / 3 else (0 if rank < 1 / 3 else 1)
    return out


def direction(df: pd.DataFrame, rule: str) -> pd.Series:
    if rule == "R1":
        return np.sign(df["r_first"])
    if rule == "R2":
        return np.sign(df["r_pre"])
    if rule == "R3":
        a, b = np.sign(df["r_first"]), np.sign(df["r_pre"])
        out = a.where(a == b, 0.0)
        return out.where(a.notna() & b.notna())
    if rule == "R4":
        return np.sign(df["r_body"])
    raise ValueError(rule)


def gross_bp(df: pd.DataFrame, rule: str) -> pd.Series:
    d = direction(df, rule)
    g = d * df["r_last"] * 1e4
    return g.where(df["r_last"].notna() & d.notna() & df["r_first"].notna() & df["r_pre"].notna() & df["r_body"].notna())


# ---------- statistics ----------

def _norm_sf(z: float) -> float:
    return 0.5 * math.erfc(z / math.sqrt(2))


def nw_test(x: np.ndarray, lags: int = 5) -> dict:
    x = np.asarray(x, dtype=float)
    x = x[~np.isnan(x)]
    n = len(x)
    if n < 20:
        return dict(n=n, mean=float("nan"), t=float("nan"), p_one=float("nan"))
    m = x.mean()
    e = x - m
    v = e @ e / n
    for k in range(1, lags + 1):
        w = 1 - k / (lags + 1)
        v += 2 * w * (e[k:] @ e[:-k]) / n
    se = math.sqrt(max(v, 1e-18) / n)
    t = m / se
    return dict(n=n, mean=m, t=t, p_one=_norm_sf(t))


def welch(a: np.ndarray, b: np.ndarray) -> dict:
    a = np.asarray(a, float); a = a[~np.isnan(a)]
    b = np.asarray(b, float); b = b[~np.isnan(b)]
    if len(a) < 20 or len(b) < 20:
        return dict(na=len(a), nb=len(b), diff=float("nan"), t=float("nan"), p_one=float("nan"))
    d = a.mean() - b.mean()
    se = math.sqrt(a.var(ddof=1) / len(a) + b.var(ddof=1) / len(b))
    t = d / se
    return dict(na=len(a), nb=len(b), mean_a=a.mean(), mean_b=b.mean(), diff=d, t=t, p_one=_norm_sf(t))


def stationary_bootstrap_ci(x: np.ndarray, reps: int = 10000, mean_block: int = 10, seed: int = 20261204) -> tuple[float, float, float]:
    x = np.asarray(x, float); x = x[~np.isnan(x)]
    n = len(x)
    rng = np.random.default_rng(seed)
    p = 1.0 / mean_block
    means = np.empty(reps)
    for r in range(reps):
        idx = np.empty(n, dtype=np.int64)
        idx[0] = rng.integers(n)
        starts = rng.random(n) < p
        jumps = rng.integers(n, size=n)
        for i in range(1, n):
            idx[i] = jumps[i] if starts[i] else (idx[i - 1] + 1) % n
        means[r] = x[idx].mean()
    return float(np.percentile(means, 2.5)), float(np.percentile(means, 97.5)), float((means <= 0).mean())


def bh_fdr(p: list[float], q: float = 0.05) -> list[bool]:
    p = np.asarray(p, float)
    order = np.argsort(p)
    m = len(p)
    passed = np.zeros(m, bool)
    thresh = -1
    for rank, i in enumerate(order, 1):
        if p[i] <= q * rank / m:
            thresh = rank
    for rank, i in enumerate(order, 1):
        if rank <= thresh:
            passed[i] = True
    return passed.tolist()


def bh_qvalues(p: list[float]) -> list[float]:
    p = np.asarray(p, float)
    m = len(p)
    order = np.argsort(p)
    q = np.empty(m)
    prev = 1.0
    for rank in range(m, 0, -1):
        i = order[rank - 1]
        prev = min(prev, p[i] * m / rank)
        q[i] = prev
    return q.tolist()


def sharpe(x: np.ndarray, per_year: int = 252) -> float:
    x = np.asarray(x, float); x = x[~np.isnan(x)]
    if len(x) < 20 or x.std(ddof=1) == 0:
        return float("nan")
    return float(x.mean() / x.std(ddof=1) * math.sqrt(per_year))


def max_dd(x: np.ndarray) -> float:
    x = np.nan_to_num(np.asarray(x, float))
    c = np.cumsum(x)
    peak = np.maximum.accumulate(np.concatenate([[0.0], c]))[1:]
    return float((c - peak).min())


# ---------- costs from the Exness MT5 export ----------

def exness_cost_bp(name: str) -> dict:
    """c1 in bp per instrument: median over MT5 M1 sessions of mean(entry-minute spread, exit-minute spread) / price, constant in bp."""
    meta = INSTRUMENTS[name]
    f = H6 / "mt5_exness" / f"{meta['mt5']}_M1.csv"
    d = pd.read_csv(f).drop_duplicates("time")
    d["t"] = pd.to_datetime(d["time"], unit="s", utc=True)
    d = d.set_index("t").sort_index()
    s = sessions(name, d.index[0].normalize().strftime("%Y-%m-%d"), END)
    rows = []
    for day, r in s.iterrows():
        te, tx = r["close"] - M30, r["close"] - pd.Timedelta(minutes=1)
        if te in d.index and tx in d.index:
            se, sx = d.at[te, "spread"] * meta["point"], d.at[tx, "spread"] * meta["point"]
            pe, px = d.at[te, "open"], d.at[tx, "close"]
            rows.append(dict(day=day, s_entry=se, s_exit=sx, bp=(se / pe + sx / px) / 2 * 1e4, pts=(se + sx) / 2))
    t = pd.DataFrame(rows)
    return dict(n=len(t), c1_bp=float(t["bp"].median()), p90_bp=float(t["bp"].quantile(0.9)), max_bp=float(t["bp"].max()),
                median_pts=float(t["pts"].median()), entry_pts_med=float(t["s_entry"].median()), exit_pts_med=float(t["s_exit"].median()),
                first=str(t["day"].iloc[0].date()), last=str(t["day"].iloc[-1].date()))


def exness_cost_h1_bp(name: str, start: str, end: str) -> dict:
    """Amendment 1 (written before any return was computed): stress cost c3 from the Exness H1 export on the Squad terminal.
    Median over sessions in [start, end] of the spread at the open of the H1 bar that contains the entry minute, in bp of that bar's open."""
    meta = INSTRUMENTS[name]
    sym = "DE30" if name == "DE40" else name
    d = pd.read_csv(REPO_MAIN / "data" / "mt5_squad2_2026-12-02" / "raw_csv" / f"{sym}_H1.csv")
    d["t"] = pd.to_datetime(d["time"], unit="s", utc=True)
    d = d.drop_duplicates("t").set_index("t").sort_index()
    digits = {"US500": 2, "USTEC": 2, "US30": 1, "DE40": 1}[name]
    s = sessions(name, start, end)
    bp = []
    for _, r in s.iterrows():
        te = (r["close"] - M30).floor("h")
        if te in d.index:
            bp.append(d.at[te, "spread"] / 10 ** digits / d.at[te, "open"] * 1e4)
    x = pd.Series(bp)
    return dict(n=len(x), c3_bp=float(x.median()), p90_bp=float(x.quantile(0.9)), start=start, end=end)


def news_dates() -> dict[str, set]:
    cal = REPO_MAIN / "data" / "calendars_2026-11-21"
    out = {}
    for key, fn, col in [("NFP", "nfp_release_dates.csv", "release_date"), ("CPI", "cpi_release_dates.csv", "release_date")]:
        d = pd.read_csv(cal / fn)
        d = d[d["status"].astype(str).str.startswith("released")]
        out[key] = set(pd.to_datetime(d[col]).dt.date)
    f = pd.read_csv(cal / "fomc_meetings.csv")
    f = f[(f["kind"] == "scheduled") & f["status"].astype(str).str.startswith("held")]
    out["FOMC"] = set(pd.to_datetime(f["decision_date"]).dt.date)
    return out
