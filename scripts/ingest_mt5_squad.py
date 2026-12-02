"""Convert the Squad-terminal CSV export (data/mt5_squad_2026-12-02/raw_csv/) into the parquet store the audit reads.

One parquet per SYMBOL_TF with the same schema as every other store (UTC index named ``time``; float64 open/high/low/close/volume,
volume = MT5 tick_volume), raw fidelity: no row is dropped here. Exness pads the start of an intraday series with DAILY bars at
00:00 (the 2026-11-20 probe's finding); this script DETECTS where true intraday bars begin (first bar off the midnight grid) and
writes ``filler_scan.json`` next to the parquet, which scripts/data_trust.py turns into a loader ``usable_from`` rule.

usage: .venv/bin/python scripts/ingest_mt5_squad.py [--folder data/mt5_squad_2026-12-02]

The optional ``--folder`` (second export, 2 Dec 2026 evening: crypto, indices, energies) keeps each export's parquet and
filler scan in its OWN folder, so re-running one export can never overwrite another's padding records. When the CSV carries
the MT5 ``spread`` column (points at bar open) it is kept in the parquet: the round-2 cost scan reads it.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

import pandas as pd

REPO = Path(__file__).resolve().parent.parent
TF_SEC = {"H1": 3600, "H4": 14400, "D1": 86400}


def filler_cut(times: pd.Series, tf: str) -> dict:
    """Bars before the first off-midnight bar are the broker's daily padding, not intraday bars."""
    if tf == "D1":
        return {}
    off = times[times % 86400 != 0]
    if off.empty:                                      # the whole file sits on the midnight grid: it is daily padding end to end
        return {"rows_before_true_intraday": int(len(times)), "true_intraday_from": None}
    first_day = int(off.iloc[0] - (off.iloc[0] % 86400))
    n = int((times < first_day).sum())
    if n == 0:
        return {}
    return {"rows_before_true_intraday": n,
            "true_intraday_from": pd.Timestamp(first_day, unit="s", tz="UTC").date().isoformat()}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--folder", default="data/mt5_squad_2026-12-02", help="export folder under the repo root")
    a = ap.parse_args()
    src = REPO / a.folder / "raw_csv"
    dst = REPO / a.folder / "parquet"
    dst.mkdir(parents=True, exist_ok=True)
    scan = {}
    for f in sorted(src.glob("*_*.csv")):
        sym, tf = f.stem.split("_")
        d = pd.read_csv(f)
        assert d["time"].is_monotonic_increasing and not d["time"].duplicated().any(), f.name
        cols = {"open": d["open"], "high": d["high"], "low": d["low"], "close": d["close"],
                "volume": d["tick_volume"].astype("float64")}
        if "spread" in d.columns:
            cols["spread"] = d["spread"].astype("float64")             # MT5 spread in points at the bar open
        out = pd.DataFrame(cols)
        out.index = pd.DatetimeIndex(pd.to_datetime(d["time"], unit="s", utc=True), name="time")
        out.to_parquet(dst / f"{sym}_{tf}.parquet")
        cut = filler_cut(d["time"], tf)
        if cut:
            scan[f"{sym}_{tf}"] = cut
        print(f"{sym}_{tf}: {len(out)} rows  {out.index[0]} .. {out.index[-1]}"
              + (f"  (daily padding before {cut.get('true_intraday_from')}: {cut.get('rows_before_true_intraday')} rows)" if cut else ""))
    (dst.parent / "filler_scan.json").write_text(json.dumps(scan, indent=1, sort_keys=True))
    print(f"filler scan: {dst.parent / 'filler_scan.json'} ({len(scan)} file(s) with padding)")


if __name__ == "__main__":
    main()
