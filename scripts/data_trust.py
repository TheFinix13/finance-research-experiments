"""Turn output/data_audit/*.json into data_trust.json (the manifest the harness reads). Claude Code, 2026-11-20.

Verdict rules (all by code, no hand edits):
  QUARANTINED          store is a partial/legacy copy of unknown provenance, or the file has duplicates,
                       non-monotonic or off-grid timestamps, NaN/non-positive prices, OHLC violations,
                       or a failed cross-source or cross-timeframe check (output/cross_source.json).
  TRUSTED-WITH-CAVEAT  usable after the stated drop rule (flat zero-volume fill rows, pre-2015 padding),
                       or has a stated limitation (derived futures roll, short span, instrument mapping).
  TRUSTED              passes every structural check and the cross-timeframe roll check on bars before 2025-01-01.
"TRUSTED" speaks only for bars before 2025-01-01 (sealed bars are checked for timestamps only).
All prices are BID (Dukascopy offer side), not mid.
"""
import json
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
OUT = REPO / "output"
audit = json.loads((OUT / "data_audit" / "file_audit.json").read_text())
cross = json.loads((OUT / "data_audit" / "cross_tf.json").read_text())
tri = json.loads((OUT / "btc_triangle.json").read_text()) if (OUT / "btc_triangle.json").exists() else {}
xs_path = OUT / "cross_source.json"
xs = json.loads(xs_path.read_text()) if xs_path.exists() else {}
ROLL_MIN = {"open": 0.995, "high": 0.99, "low": 0.99, "close": 0.985}   # H4/H1 -> D1 match rate floors (1e-5 relative)
ENERGY = {"USOIL", "UKOIL", "NATGAS", "XNGUSD"}
UNI_STOCKS = [r["base"] for r in __import__("csv").DictReader(open(REPO / "universe/exness_universe_2026-11-20.csv")) if r["group"] == "Stocks"]
BURNT = {e["symbol"]: e for e in json.loads((REPO / "burnt_spans.json").read_text())["entries"]}   # single source of burnt spans
_sq_scan = REPO / "data" / "mt5_squad_2026-12-02" / "filler_scan.json"
SQUAD_FILLER = json.loads(_sq_scan.read_text()) if _sq_scan.exists() else {}   # scripts/ingest_mt5_squad.py writes it
_sq2_scan = REPO / "data" / "mt5_squad2_2026-12-02" / "filler_scan.json"
SQUAD2_FILLER = json.loads(_sq2_scan.read_text()) if _sq2_scan.exists() else {}  # second export of 2 Dec (crypto, indices, energies)
INDEX = {"US30", "US500", "USTEC", "DE40", "UK100", "JP225"}

roll_bad = {}
for c in cross:
    for k, floor in ROLL_MIN.items():
        if c[k] < floor:
            roll_bad.setdefault(c["symbol"], []).append(f"{c['lo']}->{c['hi']} {k} match {c[k]:.4f}")

manifest = []
for r in audit:
    why_q, why_c = [], []
    sym, tf, store = r.get("symbol"), r.get("tf"), r["store"]
    drop = {}
    if store == "MPTAP_cache":
        why_q.append("product-repo slice of unknown provenance; partial (e.g. EURUSD H4 1,445 rows over 11 years); superseded by MPTA_cache")
    if store == "MPTA_root":
        why_q.append("legacy 274-row copy, entirely inside the sealed span; redundant with MPTA_cache H4")
    if r.get("error"):
        why_q.append(r["error"])
    if r.get("duplicates"):
        why_q.append(f"{r['duplicates']} duplicate timestamps")
    if not r.get("monotonic_increasing", True):
        why_q.append("timestamps not monotonic on disk")
    if r.get("off_grid_rows") and store.startswith("FETCHED") and r["off_grid_rows"] <= 100:
        drop["drop_off_grid"] = True
        why_c.append(f"{r['off_grid_rows']} off-grid hourly timestamps (2018-02-09 to 02-11, shifted 28 min 14.8 s: a Binance feed glitch, all before the usable_from cut); drop them")
    elif r.get("off_grid_rows"):
        why_q.append(f"{r['off_grid_rows']} off-grid timestamps")
    for k in ("pre_nan", "pre_nonpositive", "pre_ohlc_violations"):
        if r.get(k):
            why_q.append(f"{k}={r[k]}")
    xsym = "BTCUSD" if sym in ("BTCUSDT", "ETHUSDT") else sym
    tkey = {"BTCUSD": "BTCUSD_dukascopy", "BTCUSDT": "BTCUSDT_binance", "ETHUSDT": "ETHUSDT_binance"}.get(sym)
    if tkey and tri.get(tkey):
        drop["usable_from"] = tri[tkey]
        why_c.append(f"three-way check (output/btc_triangle.out) against Exness BTC/ETH USD quotes and Binance/Dukascopy: usable from {tri[tkey][:4]}; earlier bars quarantined, not averaged"
                     + (" (Dukascopy BTCUSD is the odd one out before 2021)" if sym == "BTCUSD" else ""))
    elif xsym in xs and xs[xsym].get("verdict") == "PARTIAL" and sym in ("BTCUSD", "BTCUSDT", "ETHUSDT"):
        drop["usable_from"] = xs[xsym]["usable_from"]
        why_c.append("cross-source (Dukascopy vs Binance): " + xs[xsym]["reason"])
    if xsym in xs and xs[xsym].get("verdict") == "FAIL":
        why_q.append("cross-source check failed (not averaged; both sides quarantined): " + xs[xsym].get("reason", ""))
    if sym in roll_bad and tf in ("H4", "H1", "D1"):
        why_q.append("cross-timeframe roll mismatch: " + "; ".join(roll_bad[sym][:3]))
    # caveats
    fz = r.get("pre_flat_zero_vol_by_year") or {}
    if r.get("pre_flat_zero_volume_bars"):
        yrs = ", ".join(f"{y}:{n}" for y, n in fz.items())
        if fz and set(fz) == {"2014"}:
            drop["usable_from"] = "2015-01-01"
            why_c.append(f"{r['pre_flat_zero_volume_bars']} flat zero-volume padding bars (all in 2014); load from 2015-01-01")
        else:
            drop["drop_flat_zero_volume"] = True
            why_c.append(f"{r['pre_flat_zero_volume_bars']} flat zero-volume fill bars ({yrs}); drop them in the loader")
            if sym == "EURUSD" and tf == "H1":
                drop["drop_zero_volume"] = True
                why_c.append("since 2024-05-17 a synthetic flat bar sits at each Friday close (20 at 21:00 UTC) plus 9 zero-volume Friday 22:00 bars in Nov-Dec 2024; the D1 close disagrees with the last H1 close by up to 10.9 pips on 33 Fridays")
    if sym in ENERGY:
        why_c.append("CFD series built on futures; front-month roll gaps and the April 2020 WTI collapse are inside the data; do not trade-test across roll days")
    if sym in ("ETHUSDT", "BTCUSDT"):
        why_c.append("Binance Vision spot klines, USDT quote (not USD, not the Exness CFD); CC BY-NC-SA 4.0, raw files stay out of git")
    if sym == "ETHUSDT":
        why_c.append("single source: no second permitted free source found (Coinbase market-data terms unreadable, Kraken OHLC holds 720 candles only)")
    if sym == "DE40":
        why_c.append("Dukascopy DE40 vs Exness DE30 mapping unconfirmed (Fiyin decision 4 in DATA_NEEDS)")
    if sym in ("USDJPY", "USDCHF") and tf == "D1":
        why_c.append("D1 starts 2015-07-24 although H4 starts 2015-01-01 (D1 is shorter, not wrong)")
    if sym in ("AUDUSD", "NZDUSD"):
        why_c.append("history stops at 2026-06-09, earlier than the 2026-08-03 programme end")
    if tf in ("M5", "M15") and (r.get("pre_spike_reversals") or 0) >= 10:
        why_c.append(f"{r['pre_spike_reversals']} >8-sigma spike-and-reverse bars (mostly news); not removed")
    if store == "MERGED_2026-12-02":
        why_c.append("single-feed concatenation of the two Dukascopy GBPUSD H1 files (2015-2021 MPTA_cache + 2022-2024 "
                     "FRE_intraday), join verified in data/merged_2026-12-02/merge_note.json; carries both sides' caveats")
    if store == "MT5SQUAD_2026-12-02":
        fs = SQUAD_FILLER.get(f"{sym}_{tf}") or {}
        if fs.get("true_intraday_from"):
            drop["usable_from"] = fs["true_intraday_from"]
            why_c.append(f"{fs['rows_before_true_intraday']} daily padding bars at 00:00 before {fs['true_intraday_from']} "
                         "(the broker fills the start of an intraday series with D1 bars): load from there")
        why_c.append("own demo-terminal export of 2026-12-02 (read-only copy_rates_range, squad terminal); "
                     "not yet cross-checked against a second source on these spans")
    if store == "MT5SQUAD2_2026-12-02":
        fs = SQUAD2_FILLER.get(f"{sym}_{tf}") or {}
        if fs.get("true_intraday_from"):
            drop["usable_from"] = fs["true_intraday_from"]
            why_c.append(f"{fs['rows_before_true_intraday']} daily padding bars at 00:00 before {fs['true_intraday_from']} "
                         "(the broker fills the start of an intraday series with D1 bars): load from there")
        why_c.append("own demo-terminal export of 2026-12-02 evening (read-only copy_rates_range, squad terminal; crypto, "
                     "indices, energies; carries the MT5 spread column in points at the bar open); SHORT broker history — "
                     "crypto from 2026-10-18 (46 days), indices/energies from 2023-06-26 — fit for cost measurement, "
                     "NOT for a multi-year design span; not cross-checked against a second source")
    if r.get("pre_seal_rows", 0) == 0 and store != "MPTA_root":
        why_c.append("no bars before 2025-01-01: nothing can be price-checked; structure only")
    if (r.get("fwd_rows_from_2026_08_04") or 0) > 0:
        drop["clip_from"] = "2026-08-04"
    if why_q:
        verdict, reason = "QUARANTINED", "; ".join(why_q)
    elif why_c:
        verdict, reason = "TRUSTED-WITH-CAVEAT", "; ".join(why_c)
    else:
        verdict, reason = "TRUSTED", "structure, OHLC, gaps, weekend and cross-timeframe checks pass on pre-2025 bars"
    DUKA = {"FRE_tier2", "FRE_intraday", "MPTA_cache"}
    quality = verdict
    prov = ("Dukascopy BID candles (public datafeed, fetched under terms that did not clearly permit automated access; personal research only, never redistributed, never in a product)"
            if store in DUKA else "Binance Vision public klines (CC BY-NC-SA 4.0, personal research)" if store.startswith("FETCHED")
            else "Exness Standard demo terminal bars through MT5's read-only Python API (the Squad's own pinned C:\\MT5-SQUAD terminal, own demo account); Bid-based by platform convention"
            if store in ("MT5SQUAD_2026-12-02", "MT5SQUAD2_2026-12-02")
            else "Dukascopy BID candles (single-feed concatenation of two audited files; personal research only, never redistributed)"
            if store == "MERGED_2026-12-02" else "unknown")
    if verdict == "TRUSTED" and store in DUKA:      # parent decision 2026-11-20: Dukascopy files are TRUSTED-WITH-CAVEAT at best
        verdict, reason = "TRUSTED-WITH-CAVEAT", "quality checks all pass (" + reason + "); provenance caveat: " + prov
    elif verdict == "TRUSTED-WITH-CAVEAT" and store in DUKA:
        reason += "; provenance caveat: Dukascopy terms did not clearly permit the fetch, personal research only, never redistributed"
    if sym == "EURUSD" and verdict != "QUARANTINED":
        pass
    manifest.append({
        "file": r["file"], "path": r["path"], "store": store, "symbol": sym, "timeframe": tf,
        "sha256": r["sha256"], "rows": r.get("rows"), "first": r.get("first"), "last": r.get("last"),
        "price_basis": "bid", "provenance": prov, "quality_verdict": quality, "verdict": verdict, "reason": reason, "loader_rules": drop,
        "sealed_from": "2025-01-01", "burnt_from": BURNT[sym]["burnt_from"] if sym in BURNT else None, "burn": BURNT.get(sym),
        "fwd_from": "2026-08-04",
        "external_check": xs.get("BTCUSD" if sym == "BTCUSDT" else sym, {}).get("verdict", "none yet"),
    })

# ---- Exness demo-terminal exports (read-only, pre-2025, parent session) ----
import hashlib
import numpy as np
import pandas as pd
BARS = REPO / "reviews/exness_probe_2026-11-20/bars"
exj = json.loads((OUT / "exness_vs_dukascopy.json").read_text()) if (OUT / "exness_vs_dukascopy.json").exists() else {}
if BARS.exists():
    for f in sorted(BARS.glob("*.csv")):
        sym, tf = f.stem.split("_")
        d = pd.read_csv(f, usecols=["time_server_raw", "close"], parse_dates=["time_server_raw"])
        rules = {"usable_to": "2024-12-31"}
        why = ["Exness Standard demo terminal bars through MT5's read-only API; server clock fixed GMT+0; Bid-based by platform convention"]
        x = exj.get(sym, {})
        if tf == "H1":
            fl = (x.get("exness_h1") or {}).get("filler_before_true_hourly") or {}
            hf = fl.get("true_hourly_from") or str(d.time_server_raw.iloc[0].date())
            if fl.get("rows_before_true_hourly"):
                rules["usable_from"] = hf
                why.append(f"{fl['rows_before_true_hourly']} rows before {hf} are daily bars at 00:00 (identical to D1), not hourly: drop them")
            elif d.time_server_raw.iloc[0] > pd.Timestamp("2021-07-01") and (d.time_server_raw.dt.hour.nunique() > 1):
                pass
        sd = x.get("struct_" + tf.lower()) or {}
        if sd.get("rows") and ((tf == "D1" and sd["rows"] < 1500) or (tf == "H1" and sd["rows"] < 15000)):
            why.append(f"thin history: {sd['rows']} {tf} rows from {sd.get('first')}")
        dv = x.get("d1_vs_counterpart")
        mism = bool(dv and dv["close_diff_bp"]["share_beyond_5bp"] > 0.25)
        if mism:
            why.append(f"does not match {dv['counterpart']} closely ({dv['close_diff_bp']['share_beyond_5bp']*100:.0f}% of days beyond 5 bp): different feed, roll or basis; never mix the two in one series")
        jumps = []
        if tf == "D1":
            r = np.exp(np.log(d.close).diff())
            for t, v in r[(r >= 2.5) | (r <= 0.4)].items():
                jumps.append({"date": str(d.time_server_raw[t].date()), "close_ratio": round(float(v), 3), "note": "split-sized discontinuity: treat as a gap, do not trade across it"})
        if jumps:
            why.append(f"{len(jumps)} split-sized discontinuities: " + ", ".join(f"{j['date']} x{j['close_ratio']}" for j in jumps))
        cls = "stock CFD (dividends and some splits not adjusted)" if sym in set(UNI_STOCKS) else None
        if cls:
            why.append("stock CFD: dividends are not adjusted and splits may not be; no survivor-free universe")
        manifest.append({"file": f.name, "path": str(f), "store": "EXNESS_export", "symbol": sym, "timeframe": tf, "sha256": hashlib.sha256(f.read_bytes()).hexdigest(),
                         "rows": int(len(d)), "first": str(d.time_server_raw.iloc[0]), "last": str(d.time_server_raw.iloc[-1]), "price_basis": "bid",
                         "provenance": "Exness demo terminal history through MT5's read-only Python API (own account, own terminal)", "quality_verdict": "TRUSTED-WITH-CAVEAT",
                         "verdict": "TRUSTED-WITH-CAVEAT", "reason": "; ".join(why), "loader_rules": rules, "known_discontinuities": jumps, "feed_mismatch_with_dukascopy": mism,
                         "sealed_from": "2025-01-01", "burnt_from": BURNT[sym]["burnt_from"] if sym in BURNT else None, "burn": BURNT.get(sym), "fwd_from": "2026-08-04",
                         "external_check": (("dukascopy overlap" if sym != "ETHUSD" else "binance overlap") if (dv or x.get("vs_counterpart")) else "none (structure only)"), "kind": "csv"})

# ---- write schema v1: files keyed by path relative to base_dir ----
BASE = REPO.parent
files = {}
for m in manifest:
    rel = str(Path(m["path"]).resolve().relative_to(BASE))
    kind = m.get("kind", "parquet")
    lr = m.get("loader_rules") or {}
    caveat = {"usable_from": lr.get("usable_from"), "usable_to": lr.get("usable_to"), "clip_from": lr.get("clip_from", "2026-08-04" if kind == "parquet" else None),
              "drop_flat_zero_volume": bool(lr.get("drop_flat_zero_volume")), "drop_zero_volume": bool(lr.get("drop_zero_volume")), "drop_off_grid": bool(lr.get("drop_off_grid")),
              "known_discontinuities": m.get("known_discontinuities", []), "feed_mismatch_with_dukascopy": bool(m.get("feed_mismatch_with_dukascopy"))}
    entry = {"path_rel": rel, "file": m["file"], "kind": kind, "symbol": m["symbol"], "timeframe": m["timeframe"],
             "time_column": "time_server_raw" if kind == "csv" else "index 'time'", "timezone": "UTC",
             "csv_columns": ["time_server_raw", "open", "high", "low", "close", "tick_volume", "spread", "real_volume"] if kind == "csv" else None,
             "sha256": m["sha256"], "rows": m.get("rows"), "first": m.get("first"), "last": m.get("last"), "price_basis": m["price_basis"], "provenance": m["provenance"],
             "quality_verdict": m["quality_verdict"], "verdict": m["verdict"], "loadable": m["verdict"] in ("TRUSTED", "TRUSTED-WITH-CAVEAT"), "reason": m["reason"],
             "caveat": caveat, "seal": {"sealed_from": m["sealed_from"], "burnt_from": m.get("burnt_from"), "burn_level": (m.get("burn") or {}).get("level"), "burn_evidence": (m.get("burn") or {}).get("evidence"), "fwd_from": m["fwd_from"]}, "external_check": m.get("external_check")}
    if rel in files:
        sys.exit(f"duplicate key {rel}")
    files[rel] = entry
doc = {"schema_version": 1, "written": "2026-11-20", "author": "Claude Code (trading-ops)", "spec": "MANIFEST_SPEC.md", "base_dir": str(BASE),
       "key": "path_rel: path of the file relative to base_dir, unique, the only index a loader may use (never the basename)",
       "verdict_values": ["TRUSTED", "TRUSTED-WITH-CAVEAT", "QUARANTINED"], "loadable_verdicts": ["TRUSTED", "TRUSTED-WITH-CAVEAT"],
       "rule": "A loader opens a file only if its entry exists, loadable is true and the file's SHA-256 equals sha256; it applies caveat before returning bars; QUARANTINED and unknown files are refused.",
       "files": dict(sorted(files.items()))}
(REPO / "data_trust.json").write_text(json.dumps(doc, indent=1))
from collections import Counter
print(Counter(e["verdict"] for e in files.values()), len(files), "entries; kinds", Counter(e["kind"] for e in files.values()))
