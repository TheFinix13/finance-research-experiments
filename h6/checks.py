"""Pre-return data checks from PROTOCOL.md section 8 (alignment, Exness costs). Prints no signal or P&L numbers."""
import json
import sys

import numpy as np
import pandas as pd

import lib


def alignment_duka(name, tz, open_hhmm):
    m1 = lib.build_m1(name)
    r = np.log(m1["close"]).diff().abs()
    loc = m1.index.tz_convert(tz)
    df = pd.DataFrame({"r": r.values, "v": m1["volume"].values, "min": loc.hour * 60 + loc.minute,
                       "dst": [bool(t.dst()) for t in loc]}, index=m1.index)
    df = df[df["r"].notna() & (df["r"] < 0.05)]
    out = {}
    for dst, g in df.groupby("dst"):
        med = g.groupby("min")["r"].median()
        top = med.sort_values(ascending=False).head(3)
        out["DST" if dst else "STD"] = dict(days=int(g.index.normalize().nunique()),
                                            top_minutes=[f"{m // 60:02d}:{m % 60:02d}" for m in top.index],
                                            expected=open_hhmm)
    return out


def alignment_exness(name):
    meta = lib.INSTRUMENTS[name]
    d = pd.read_csv(lib.H6 / "mt5_exness" / f"{meta['mt5']}_M1.csv").drop_duplicates("time")
    d["t"] = pd.to_datetime(d["time"], unit="s", utc=True)
    d = d.set_index("t").sort_index()
    tz = "America/New_York" if meta["us"] else "Europe/Berlin"
    r = np.log(d["close"]).diff().abs()
    loc = d.index.tz_convert(tz)
    df = pd.DataFrame({"r": r.values, "min": loc.hour * 60 + loc.minute}, index=d.index)
    df = df[df["r"].notna() & (df["r"] < 0.05)]
    med = df.groupby("min")["r"].median().sort_values(ascending=False).head(3)
    return dict(rows=len(d), first=str(d.index[0]), top_minutes_local=[f"{m // 60:02d}:{m % 60:02d}" for m in med.index])


if __name__ == "__main__":
    res = {"alignment_dukascopy": {}, "alignment_exness_if_server_time_is_utc": {}, "exness_cost": {}}
    for name, meta in lib.INSTRUMENTS.items():
        tz = "America/New_York" if meta["us"] else "Europe/Berlin"
        res["alignment_dukascopy"][name] = alignment_duka(name, tz, "09:30" if meta["us"] else "09:00")
        res["alignment_exness_if_server_time_is_utc"][name] = alignment_exness(name)
        res["exness_cost"][name] = lib.exness_cost_bp(name)
    print(json.dumps(res, indent=1))
    (lib.H6 / "out").mkdir(exist_ok=True)
    (lib.H6 / "out" / "data_checks.json").write_text(json.dumps(res, indent=1))
