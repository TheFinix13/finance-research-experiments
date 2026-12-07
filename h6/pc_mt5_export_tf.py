"""Read-only MT5 export (never logs in, never reads account info, never touches orders or positions). Attaches to an ALREADY RUNNING demo terminal.
usage: python pc_mt5_export_tf.py TERMINAL_PATH OUTDIR TF(M15|M30|M5|H1) YYYY-MM-DD SYMBOL [SYMBOL ...]
"""
import csv
import datetime as dt
import os
import sys

import MetaTrader5 as mt5

term, out, tfname, start = sys.argv[1:5]
symbols = sys.argv[5:]
tf = {"M5": mt5.TIMEFRAME_M5, "M15": mt5.TIMEFRAME_M15, "M30": mt5.TIMEFRAME_M30, "H1": mt5.TIMEFRAME_H1}[tfname]
os.makedirs(out, exist_ok=True)
if not mt5.initialize(path=term):
    print("init failed", mt5.last_error())
    sys.exit(1)
print("terminal", mt5.terminal_info().path)
t0 = dt.datetime.fromisoformat(start).replace(tzinfo=dt.timezone.utc)
t1 = dt.datetime.now(dt.timezone.utc)
for s in symbols:
    info = mt5.symbol_info(s)
    if info is None:
        print(s, "no such symbol")
        continue
    rows, cur = [], t0
    while cur < t1:
        nxt = min(cur + dt.timedelta(days=180), t1)
        r = mt5.copy_rates_range(s, tf, cur, nxt)
        if r is not None and len(r):
            rows.extend(r.tolist())
        cur = nxt
    seen, uniq = set(), []
    for r in rows:
        if r[0] not in seen:
            seen.add(r[0]); uniq.append(r)
    print(s, tfname, "digits", info.digits, "point", info.point, "rows", len(uniq),
          dt.datetime.fromtimestamp(uniq[0][0], dt.timezone.utc), dt.datetime.fromtimestamp(uniq[-1][0], dt.timezone.utc))
    with open(os.path.join(out, f"{s}_{tfname}.csv"), "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["time", "open", "high", "low", "close", "tick_volume", "spread", "real_volume"])
        w.writerows(uniq)
mt5.shutdown()
