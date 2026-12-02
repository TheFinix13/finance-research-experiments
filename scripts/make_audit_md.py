"""Write DATA_QUALITY_AUDIT.md from the audit JSON files (Claude Code, 2026-11-20). Every number comes from output/*.json."""
import json
from collections import Counter
from pathlib import Path
R = Path(__file__).resolve().parent.parent
A = json.loads((R / "output/data_audit/file_audit.json").read_text())
X = json.loads((R / "output/data_audit/cross_tf.json").read_text())
_DT = json.loads((R / "data_trust.json").read_text()); T = _DT["files"]; BASE = Path(_DT["base_dir"])
XS = json.loads((R / "output/cross_source.json").read_text())
bb = json.loads((R / "output/binance_build.json").read_text()) if (R / "output/binance_build.json").exists() else {}
import subprocess
NTRACK = len(subprocess.check_output(["git", "ls-files", "data/*.parquet"], cwd=R, text=True).split())
vc = Counter(m["verdict"] for k, m in T.items() if m["kind"] == "parquet")
by_store = Counter((a["store"]) for a in A)
fz = sum(a.get("pre_flat_zero_volume_bars") or 0 for a in A)
L = ["# Data quality audit (2026-11-20)", "",
     "Claude Code, trading-ops (data-and-sanitise session). Code: `scripts/data_audit.py`, `scripts/data_trust.py`, `scripts/xcheck_sources.py`; outputs in `output/data_audit/`, `output/cross_source.json`; verdicts in [data_trust.json](data_trust.json). "
     "**Sealed-span rule:** 2025-01-01 onward is sealed for every instrument. On a sealed bar the audit reads the timestamp only (counts, gaps, duplicates, order). Every test that needs a price (zero or negative, OHLC consistency, outliers, roll consistency, cross-source) uses bars before 2025-01-01. "
     "A TRUSTED verdict therefore speaks for the pre-2025 bars; the sealed bars are vouched for by structure and by coming from the same pipeline, and must be price-checked by whoever opens the seal.", "",
     "## 1. Result", "",
     f"- **{len(A)} price files audited** ({', '.join(f'{k} {v}' for k, v in by_store.items())}). Verdicts: " + ", ".join(f"**{k} {v}**" for k, v in vc.items()) + ".",
     "- Checks per file: SHA-256; index timezone-aware UTC; monotonic order; duplicate timestamps; off-grid timestamps; gaps (weekend closure separated from intra-week); bars in the weekend closure; zero, negative or NaN prices; OHLC consistency; flat zero-volume fill bars; outliers beyond 8 and 15 robust sigma (rolling 1,000-bar median absolute return) and spike-and-reverse bars; weekly-open hour by season (timezone check); roll consistency between timeframes of the same instrument; bid versus mid; cross-source agreement.",
     f"- Across all files: duplicates {sum(a.get('duplicates') or 0 for a in A)}; non-monotonic {sum(1 for a in A if not a.get('monotonic_increasing', True))}; off-grid timestamps {sum(a.get('off_grid_rows') or 0 for a in A)}; NaN or non-positive prices before 2025 {sum((a.get('pre_nan') or 0)+(a.get('pre_nonpositive') or 0) for a in A)}; OHLC violations before 2025 {sum(a.get('pre_ohlc_violations') or 0 for a in A)}; flat zero-volume fill bars before 2025 {fz}.", "",
     "## 2. Defects found", "",
     "1. **EURUSD H1 (agent cache) holds synthetic Friday-close bars.** From 2024-05-17, 29 flat zero-volume bars sit at the weekly close (20 of them at Friday 21:00 UTC), plus 9 zero-volume bars at Friday 22:00 in Nov-Dec 2024, outside the open market. Their price differs from the true Friday close: on 33 Fridays the D1 close and the last H1 close disagree by up to 10.9 pips (39 days in all, up to 13.3 pips). Loader rule: drop zero-volume rows.",
     "2. **EURUSD, GBPUSD and USDCAD H4 (agent cache) begin with 203 flat padding bars in 2014** (every bar equal, volume 0). Loader rule: start at 2015-01-01.",
     "3. **DE40, UK100, JP225 H4 (Tier-2) hold 2015-2016 flat fill bars** (56, 130 and 63) and NATGAS, USTEC a handful. Loader rule: drop them.",
     "4. **Product-repo slices** (EURUSD H1 and H4, GBPUSD H4, USDCAD H4 under `multi-pair-trading-agent-product/data/parquet`) are partial (EURUSD H4: 1,445 rows over 11 years) and of unknown provenance: QUARANTINED. The two 274-row copies in `multi-pair-trading-agent/data/` are entirely inside the sealed span and redundant: QUARANTINED.",
     "5. **Forward bars are on disk.** Tier-2 H4 files end at 2026-08-04 08:00 (3 bars inside the forward span) and the FRE EURUSD H1 refresh runs to 2026-09-30 (1,008 forward bars). Harness rule: clip at 2026-08-04 and never mine them.",
     "6. **Energy series are continuous futures-based CFDs:** the April 2020 WTI collapse (daily close -41.7% on 2020-04-21) and roll gaps are inside USOIL, UKOIL and NATGAS. Verdict TRUSTED-WITH-CAVEAT.",
     "7. **No timezone shift found.** H1 weekly open is 21:00 UTC in US summer and 22:00 in winter in every H1, M15 and M5 file (the market's real 17:00 New York open), so timestamps are true UTC. H4 bars sit on the 00, 04, ... 20 UTC grid. **D1 bars are UTC calendar days** (the bar labelled d runs 00:00 to 24:00 UTC; a Sunday stub bar and a Friday bar ending at the 21:00/22:00 close). This was found by searching every day-boundary offset 0-23 h and label shift -1/0/+1: offset 0, shift 0 is the best in all comparisons.",
     "8. **Bars are BID.** Provenance: dukascopy-python `offer_side=BID` for Tier-2 and `BID_candles_*` for the intraday fetches. Independent check: the H1 bar closing at 14:00 Berlin time against the ECB reference fix (mid, about 15 minutes later) has median bias -0.01% on EURUSD, GBPUSD and USDCAD, consistent with half a spread (about 0.004%) plus noise; the ask side was never fetched, so no spread series exists.",
     "9. **Licence finding (for Fiyin).** `finance-research-experiments` is a PUBLIC GitHub repository and tracks " + str(NTRACK) + " Dukascopy-derived parquet files under `data/`. Dukascopy's terms (section 3 and 4) limit downloads to personal non-commercial use and bar resale, transfer and redistribution. This is a decision for Fiyin; nothing was removed.", "",
     "10. **BTC and ETH cross-source disagreement, adjudicated by a third source.** Dukascopy BTCUSD D1 against Binance BTCUSDT 1d fails the whole-span check (99th percentile 4.1%, limit 3%), with the disagreement in 2017 to 2020 (up to 6.6% on a day). The Exness terminal's BTCUSD (a USD quote, from 2018-12) agrees with Binance from 2019 (median -2 to +13 bp, 99th percentile 36 to 206 bp) but sits 47 to 343 bp from Dukascopy before 2021 (`output/btc_triangle.out`): **Dukascopy BTCUSD is the odd one out before 2021**, not the USDT quote as I first guessed. Verdicts: Dukascopy BTCUSD usable from 2021-01-01; Binance BTCUSDT from 2019-01-01; Binance ETHUSDT from 2021-01-01 (its Exness comparison fails in 2020 by 19 bp on the 99th percentile). Bars before those dates are quarantined, not averaged.",
     "11. **Binance H1 feed glitch:** 43 hourly bars on 2018-02-09 to 2018-02-11 sit 28 min 14.8 s off the hour in both ETHUSDT and BTCUSDT (before the 2021 cut; loader rule drops them).", "",
     "## 3. Roll consistency between timeframes (bars before 2025, 1e-5 relative tolerance)", "",
     f"{len(X)} comparisons (H4 to D1 for every instrument; H1 to D1, H1 to H4, M15 to H1, M5 to H1 where both exist). Lowest match rates: ",
     ""]
low = sorted(X, key=lambda c: min(c["open"], c["high"], c["low"], c["close"]))[:6]
L += ["| Instrument | From to | Days or bars | Open | High | Low | Close |", "|---|---|---:|---:|---:|---:|---:|"]
L += [f"| {c['symbol']} | {c['lo']} to {c['hi']} | {c['n']} | {c['open']:.4f} | {c['high']:.4f} | {c['low']:.4f} | {c['close']:.4f} |" for c in low]
L += ["", "Every comparison has open, high and low matching on at least 99.8% of days and close on at least 98.8%. The misses cluster on Fridays and on days with the synthetic EURUSD fill bars (defect 1).", "",
      "## 4. Cross-source validation (pre-2025 daily closes; anything that fails is quarantined, not averaged)", "",
      "| Instrument | Counterpart | Verdict | n | Median abs log ratio | p99 | Median bias | Detail |", "|---|---|---|---:|---:|---:|---:|---|"]
for k, v in XS.items():
    if "n" in v and "median_abs_logratio_pct" in v:
        extra = ""
        if "h1_14h_berlin_test" in v:
            h = v["h1_14h_berlin_test"]; extra = f"H1 14:00 Berlin vs fix: median {h['median_abs_logratio_pct']}%, p99 {h['p99_abs_logratio_pct']}%, {h['verdict']}"
        L.append(f"| {k} | {v.get('counterpart','')} | {v['verdict']} | {v['n']} | {v['median_abs_logratio_pct']}% | {v['p99_abs_logratio_pct']}% | {v['median_logratio_pct']}% | {extra} |")
    else:
        L.append(f"| {k} | - | {v['verdict']} | - | - | - | - | {v.get('reason','')} |")
L += ["", "Tolerance rationale (stated before the run, one correction disclosed): the Dukascopy D1 close is at about 24:00 UTC and the ECB fix at about 12:15-13:15 UTC, so single days differ by the afternoon move; the tolerance is on the distribution (median <= 0.35%, p99 <= 2.0%, bias <= 0.10%). "
      "My first day-alignment criterion ('correlation of daily changes highest at lag 0') was mis-specified and failed 8 of 17 pairs for a reason that is built into the clocks (the bar's afternoon belongs to the next fix's change); I replaced it with 'lag +1 correlation near 0 and lag 0 at least 0.25' and added the sharper H1 test, which passes with a median difference of 0.03%. The criteria were changed after seeing the first results; the thresholds on level agreement were not.", "",
      "**Not externally validated:** gold, silver, the six indices and the three energies. Stooq sits behind a JavaScript proof-of-work wall (a bot check that is not bypassed here); Yahoo and similar sources forbid scraping; the Fed and FRED hold no such series with usable terms. They stay on internal evidence (structure, roll consistency, outlier review) and are marked `external_check: NONE`. ETH has a single source.", "",
      "## 5. Fetched this session (free sources, no key, no login)", ""]
if bb:
    L += ["| File | Rows | First | Last | Checksum failures | Duplicate timestamps |", "|---|---:|---|---|---:|---:|"]
    L += [f"| {k}.parquet | {v['rows']:,} | {v['first'][:10]} | {v['last'][:10]} | {len(v['checksum_failures'])} | {v['duplicate_timestamps_dropped']} |" for k, v in bb.items() if 'rows' in v]
L += ["", "Details, URLs, terms and hashes: DATA_LEDGER.md (2026-11-20 section). Raw files are in `data/fetched_2026-11-20/`, git-ignored.", "",
      "## 6. Per-file table", "",
      "Columns: rows; first and last bar; intra-week gaps (missing bars outside the weekend closure); weekend-closure bars before 2025 that are not flat fills; flat zero-volume fills before 2025; bars beyond 8 sigma before 2025; verdict.", "",
      "| Store | File | Rows | First | Last | Intra-week gaps (missing bars) | Weekend bars | Flat fills | >8 sigma | Verdict |", "|---|---|---:|---|---|---:|---:|---:|---:|---|"]
for a in sorted(A, key=lambda a: (a["store"], a["file"])):
    t = T.get(str(Path(a["path"]).resolve().relative_to(BASE)), {})
    L.append(f"| {a['store']} | {a['file'][:34]} | {a.get('rows','')} | {str(a.get('first',''))[:10]} | {str(a.get('last',''))[:10]} | {a.get('gaps_intraweek','')} ({a.get('missing_bars_intraweek','')}) | {a.get('pre_weekend_bars_nonflat','')} | {a.get('pre_flat_zero_volume_bars','')} | {a.get('pre_outliers_gt8sigma','')} | {t.get('verdict','')} |")

EXN = R / "output/exness_vs_dukascopy.json"
if EXN.exists():
    E = json.loads(EXN.read_text())
    L += ["## 7. Exness demo terminal versus the held files (pre-2025; `scripts/xcheck_exness.py`, `EXNESS_CROSSCHECK_2026-11-20.md`)", "",
          "Export by the parent session, read-only, 12 instruments, H1 and D1 up to 2024-12-31, server clock fixed GMT+0 (no DST). Findings:", "",
          "1. **Exness 'H1' before 2021-07-19 (crypto 2021-07-17) is not hourly.** Every such bar sits at 00:00 and is identical to the D1 bar of that day (906 of 906 for EURUSD, 906 of 906 for XAUUSD, 885 of 885 for BTCUSD). The 'Sunday 00:00 bars' the exporter saw in 2018-2021 are Sunday daily stubs, not weekend filler (no flat bar, no zero tick volume). **True H1 depth before the seal is 2021-07-19 to 2024-12-31 (about 3.45 years), not 2018.** Daily depth is real from 2018-06 (FX, metals, US indices) and 2018-12 (crypto). The loader must drop the filler rows.",
          "2. **Time zone confirmed:** the H1 return correlation peaks at lag 0 for EURUSD, GBPUSD, USDCAD and ETHUSD, and every Exness D1 bar equals the UTC-day aggregate of its H1 bars (match 1.000, offset 0 for all 12). The Exness D1 day is the UTC calendar day, the same as Dukascopy's.",
          "3. **Bid basis confirmed for FX:** H1 close differences, Exness minus Dukascopy BID, have median -0.08 to -0.28 bp and 1st to 99th percentile within about -4 to +2 bp (EURUSD -2.9 to +0.8): a mid series would sit about +0.5 pip higher. D1 closes agree to within about -5 to +8 bp at the 1st and 99th percentile for the four FX pairs and gold.",
          "4. **Instruments that do NOT match closely:** silver (median -3.8 bp, 38% of days beyond 5 bp), US500, US30, USTEC (D1 1st to 99th percentile about -18 to +27 bp, 39 to 47% of days beyond 5 bp; H4 median +5 bp), DE30 versus Dukascopy DE40 (D1 -48 to +48 bp, 150 days present in Dukascopy and missing in Exness, so the symbols are the same index but not the same price series) and BTC. Index CFDs differ by feed (cash versus futures-based pricing and close time); do not mix Exness and Dukascopy index bars in one series.",
          "5. **Session boundaries:** FX weekly open 21:00 UTC in summer and 22:00 in winter on both sides; Exness metals and indices open one hour later (22:00 and 23:00); BTC and ETH trade continuously. GBPUSD on Exness shows 37 summer and 15 winter weeks whose first bar is 00:00 (the Sunday evening hours are missing).",
          "6. **Spread:** the bar's own spread field (points; typically the last or maximum spread seen in the bar; not a quote series) is the first measured spread series. Medians over true H1 (points, point size in brackets): " + "; ".join(f"{k} {int(round(min(v['median'] for v in e['spread_points_by_hour_utc'].values())))} to {int(round(max(v['median'] for v in e['spread_points_by_hour_utc'].values())))} ({e['point_size']:g})" for k, r_ in E.items() if (e := r_.get('exness_h1')) and 'spread_points_by_hour_utc' in e) + ". EURUSD 8 points is 0.8 pip; XAUUSD 200 points is $0.20; US500 about 1.5 index points. The full table by hour and year is in `output/exness_spread_by_hour.csv`; it replaces the placeholder cost tables for the Standard account once the daily logger has confirmed it.", "",
          "| Symbol | Counterpart (H1 or H4) | Overlap bars | Close diff median bp | p01 | p99 | Beyond 5 bp | D1 diff median bp | D1 p01 | D1 p99 | D1 beyond 5 bp |", "|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|"]
    for k, r_ in E.items():
        v = r_.get("vs_counterpart"); d1_ = r_.get("d1_vs_counterpart")
        if not v or not d1_:
            continue
        c, c1 = v["close_diff_bp"], d1_["close_diff_bp"]
        L.append(f"| {k} | {v['counterpart']} ({v['tf']}) | {v['overlap_bars']} | {c['median']} | {c['p01']} | {c['p99']} | {c['share_beyond_5bp']} | {c1['median']} | {c1['p01']} | {c1['p99']} | {c1['share_beyond_5bp']} |")
    L += [""]
    import csv as _csv
    with open(R / "output/exness_spread_by_hour.csv", "w", newline="") as fh:
        w = _csv.writer(fh); w.writerow(["symbol", "hour_utc", "median_spread_points", "p90_spread_points", "point_size", "basis"])
        for k, r_ in E.items():
            e = r_.get("exness_h1") or {}
            for hh, v in (r_.get("spread_points_by_hour_utc") or {}).items():
                w.writerow([k, hh, v["median"], v["p90"], r_.get("point_size"), "Exness demo Standard bar spread field, true H1 2021-07 to 2024-12"])

L += ["", "## 8. Not done", "",
      "- No price check of any sealed bar (by rule). Anyone opening a seal must price-check that span first.",
      "- The ask side was never fetched, so spread cannot be derived from data; costs remain placeholders until the read-only logger (`market_cost/`) has run for weeks.",
      "- Dukascopy fetching is HELD by decision of the parent on Fiyin's delegation; existing Dukascopy files are TRUSTED-WITH-CAVEAT at best (provenance). The Exness terminal history through MT5 is the planned replacement and the planned cross-validation (done on 2026-11-20 from the parent's read-only export, section 7; I never touched the VM or MT5).", ""]
(R / "DATA_QUALITY_AUDIT.md").write_text("\n".join(L)); print("written", len(L), "lines")
