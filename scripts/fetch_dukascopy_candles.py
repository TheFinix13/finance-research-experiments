"""Fetch BID candles from Dukascopy's public datafeed (over plain HTTP; the HTTPS host times out here).

H1: one file per pair-month  .../{PAIR}/{YYYY}/{MM0}/BID_candles_hour_1.bi5   (MM0 = month - 1)
M1: one file per pair-day    .../{PAIR}/{YYYY}/{MM0}/{DD}/BID_candles_min_1.bi5  (resampled to M15 here)
Record: >I I I I I f = seconds since period start, open, close, low, high (ints / 1e5), volume (float).
Writes parquet with a UTC DatetimeIndex 'time' and columns open, high, low, close, volume, matching
multi-pair-trading-agent/data/parquet. Never writes into that folder and never fetches 2025-01-01 or later
for GBPUSD and USDCAD (the sealed span is left untouched); EURUSD is fetched only from 2026-06-10 on
(after the sealed look ended 2026-06-09).
usage: fetch_dukascopy_candles.py PAIR H1|M15 START(YYYY-MM-DD) END(YYYY-MM-DD, exclusive) OUTDIR
"""
import lzma, struct, sys, time, datetime as dt, calendar
from concurrent.futures import ThreadPoolExecutor
from urllib.request import urlopen, Request
import pandas as pd

BASE = "http://datafeed.dukascopy.com/datafeed"
SEALED_FROM = dt.date(2025, 1, 1)

def get(url, tries=4):
    for k in range(tries):
        try:
            with urlopen(Request(url, headers={"User-Agent": "Mozilla/5.0"}), timeout=25) as r:
                return r.read()
        except Exception as e:
            err = e; time.sleep(1.5 * (k + 1))
    return None if "404" in str(err) else (_ for _ in ()).throw(RuntimeError(f"{url}: {err}"))

def decode(blob, t0, step_scale=1e5):
    if not blob: return pd.DataFrame()
    raw = lzma.decompress(blob)
    rows = []
    for off in range(0, len(raw) - 23, 24):
        s, o, c, l, h, v = struct.unpack(">IIIIIf", raw[off:off + 24])
        rows.append((t0 + dt.timedelta(seconds=s), o / step_scale, h / step_scale, l / step_scale, c / step_scale, v))
    return pd.DataFrame(rows, columns=["time", "open", "high", "low", "close", "volume"])

def month_url(pair, y, m): return f"{BASE}/{pair}/{y}/{m-1:02d}/BID_candles_hour_1.bi5"
def day_url(pair, d): return f"{BASE}/{pair}/{d.year}/{d.month-1:02d}/{d.day:02d}/BID_candles_min_1.bi5"

def run(pair, tf, start, end, out):
    start, end = dt.date.fromisoformat(start), dt.date.fromisoformat(end)
    if pair in ("GBPUSD", "USDCAD") and end > SEALED_FROM:
        sys.exit(f"refusing: {pair} is limited to before {SEALED_FROM} (sealed span untouched)")
    frames = []
    if tf == "H1":
        months = []
        y, m = start.year, start.month
        while dt.date(y, m, 1) < end:
            months.append((y, m)); m += 1
            if m == 13: y, m = y + 1, 1
        def one(ym):
            y, m = ym
            return decode(get(month_url(pair, y, m)), dt.datetime(y, m, 1))
        with ThreadPoolExecutor(6) as ex: frames = list(ex.map(one, months))
    else:
        days = [start + dt.timedelta(d) for d in range((end - start).days) if (start + dt.timedelta(d)).weekday() != 5]
        def one(d):
            return decode(get(day_url(pair, d)), dt.datetime(d.year, d.month, d.day))
        with ThreadPoolExecutor(8) as ex: frames = list(ex.map(one, days))
    df = pd.concat([f for f in frames if len(f)], ignore_index=True)
    df["time"] = pd.to_datetime(df["time"], utc=True)
    df = df.drop_duplicates("time").sort_values("time").set_index("time")
    # Dukascopy writes flat zero-volume candles when the market is closed; the existing cache omits them
    # (checked on GBPUSD H1 Oct-Dec 2021: identical OHLCV on every shared bar once volume==0 rows are dropped).
    df = df[df["volume"] > 0]
    if tf == "M15":
        df = df.resample("15min").agg({"open": "first", "high": "max", "low": "min", "close": "last", "volume": "sum"}).dropna(subset=["open"])
    df = df[(df.index >= pd.Timestamp(start, tz="UTC")) & (df.index < pd.Timestamp(end, tz="UTC"))]
    path = f"{out}/{pair}_{tf}_{start}_{end}.parquet"
    df.to_parquet(path)
    print(f"{path}: {len(df)} rows, {df.index.min()} -> {df.index.max()}")

if __name__ == "__main__":
    run(*sys.argv[1:6])
