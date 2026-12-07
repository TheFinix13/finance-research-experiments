"""Read-only MT5 probe for the H6 test. Attaches to an ALREADY RUNNING terminal, never logs in, never touches orders or positions.
Exports M1 bars (time, open, high, low, close, tick_volume, spread, real_volume) for the given symbols to a CSV folder.
usage: python pc_mt5_probe.py TERMINAL_PATH OUTDIR YYYY-MM-DD SYMBOL [SYMBOL ...]
"""
import csv
import datetime as dt
import os
import sys

import MetaTrader5 as mt5

term, out, start = sys.argv[1], sys.argv[2], sys.argv[3]
symbols = sys.argv[4:]
os.makedirs(out, exist_ok=True)
if not mt5.initialize(path=term):
    print("init failed", mt5.last_error())
    sys.exit(1)
print("terminal", mt5.terminal_info().path, "connected", mt5.terminal_info().connected)
for s in symbols:
    info = mt5.symbol_info(s)
    if info is None:
        print(s, "no such symbol", [x.name for x in (mt5.symbols_get(s[:4] + "*") or [])][:10])
        continue
    t0 = dt.datetime.fromisoformat(start).replace(tzinfo=dt.timezone.utc)
    t1 = dt.datetime.now(dt.timezone.utc)
    rows = []
    cur = t0
    while cur < t1:
        nxt = min(cur + dt.timedelta(days=30), t1)
        r = mt5.copy_rates_range(s, mt5.TIMEFRAME_M1, cur, nxt)
        if r is not None and len(r):
            rows.extend(r.tolist())
        cur = nxt
    print(s, "digits", info.digits, "point", info.point, "rows", len(rows),
          "first", dt.datetime.fromtimestamp(rows[0][0], dt.timezone.utc) if rows else None,
          "last", dt.datetime.fromtimestamp(rows[-1][0], dt.timezone.utc) if rows else None)
    with open(os.path.join(out, f"{s}_M1.csv"), "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["time", "open", "high", "low", "close", "tick_volume", "spread", "real_volume"])
        w.writerows(rows)
mt5.shutdown()
