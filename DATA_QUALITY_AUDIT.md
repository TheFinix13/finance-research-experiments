# Data quality audit (2026-11-20)

Claude Code, trading-ops (data-and-sanitise session). Code: `scripts/data_audit.py`, `scripts/data_trust.py`, `scripts/xcheck_sources.py`; outputs in `output/data_audit/`, `output/cross_source.json`; verdicts in [data_trust.json](data_trust.json). **Sealed-span rule:** 2025-01-01 onward is sealed for every instrument. On a sealed bar the audit reads the timestamp only (counts, gaps, duplicates, order). Every test that needs a price (zero or negative, OHLC consistency, outliers, roll consistency, cross-source) uses bars before 2025-01-01. A TRUSTED verdict therefore speaks for the pre-2025 bars; the sealed bars are vouched for by structure and by coming from the same pipeline, and must be price-checked by whoever opens the seal.

## 1. Result

- **112 price files audited** (FRE_tier2 44, FRE_intraday 3, MPTA_cache 19, MPTA_root 2, MPTAP_cache 4, FETCHED_2026-11-20 6, MT5SQUAD_2026-12-02 33, MERGED_2026-12-02 1). Verdicts: **TRUSTED-WITH-CAVEAT 106**, **QUARANTINED 6**.
- Checks per file: SHA-256; index timezone-aware UTC; monotonic order; duplicate timestamps; off-grid timestamps; gaps (weekend closure separated from intra-week); bars in the weekend closure; zero, negative or NaN prices; OHLC consistency; flat zero-volume fill bars; outliers beyond 8 and 15 robust sigma (rolling 1,000-bar median absolute return) and spike-and-reverse bars; weekly-open hour by season (timezone check); roll consistency between timeframes of the same instrument; bid versus mid; cross-source agreement.
- Across all files: duplicates 0; non-monotonic 0; off-grid timestamps 86; NaN or non-positive prices before 2025 0; OHLC violations before 2025 0; flat zero-volume fill bars before 2025 907.

## 2. Defects found

1. **EURUSD H1 (agent cache) holds synthetic Friday-close bars.** From 2024-05-17, 29 flat zero-volume bars sit at the weekly close (20 of them at Friday 21:00 UTC), plus 9 zero-volume bars at Friday 22:00 in Nov-Dec 2024, outside the open market. Their price differs from the true Friday close: on 33 Fridays the D1 close and the last H1 close disagree by up to 10.9 pips (39 days in all, up to 13.3 pips). Loader rule: drop zero-volume rows.
2. **EURUSD, GBPUSD and USDCAD H4 (agent cache) begin with 203 flat padding bars in 2014** (every bar equal, volume 0). Loader rule: start at 2015-01-01.
3. **DE40, UK100, JP225 H4 (Tier-2) hold 2015-2016 flat fill bars** (56, 130 and 63) and NATGAS, USTEC a handful. Loader rule: drop them.
4. **Product-repo slices** (EURUSD H1 and H4, GBPUSD H4, USDCAD H4 under `multi-pair-trading-agent-product/data/parquet`) are partial (EURUSD H4: 1,445 rows over 11 years) and of unknown provenance: QUARANTINED. The two 274-row copies in `multi-pair-trading-agent/data/` are entirely inside the sealed span and redundant: QUARANTINED.
5. **Forward bars are on disk.** Tier-2 H4 files end at 2026-08-04 08:00 (3 bars inside the forward span) and the FRE EURUSD H1 refresh runs to 2026-09-30 (1,008 forward bars). Harness rule: clip at 2026-08-04 and never mine them.
6. **Energy series are continuous futures-based CFDs:** the April 2020 WTI collapse (daily close -41.7% on 2020-04-21) and roll gaps are inside USOIL, UKOIL and NATGAS. Verdict TRUSTED-WITH-CAVEAT.
7. **No timezone shift found.** H1 weekly open is 21:00 UTC in US summer and 22:00 in winter in every H1, M15 and M5 file (the market's real 17:00 New York open), so timestamps are true UTC. H4 bars sit on the 00, 04, ... 20 UTC grid. **D1 bars are UTC calendar days** (the bar labelled d runs 00:00 to 24:00 UTC; a Sunday stub bar and a Friday bar ending at the 21:00/22:00 close). This was found by searching every day-boundary offset 0-23 h and label shift -1/0/+1: offset 0, shift 0 is the best in all comparisons.
8. **Bars are BID.** Provenance: dukascopy-python `offer_side=BID` for Tier-2 and `BID_candles_*` for the intraday fetches. Independent check: the H1 bar closing at 14:00 Berlin time against the ECB reference fix (mid, about 15 minutes later) has median bias -0.01% on EURUSD, GBPUSD and USDCAD, consistent with half a spread (about 0.004%) plus noise; the ask side was never fetched, so no spread series exists.
9. **Licence finding (for Fiyin).** `finance-research-experiments` is a PUBLIC GitHub repository and tracks 47 Dukascopy-derived parquet files under `data/`. Dukascopy's terms (section 3 and 4) limit downloads to personal non-commercial use and bar resale, transfer and redistribution. This is a decision for Fiyin; nothing was removed.

10. **BTC and ETH cross-source disagreement, adjudicated by a third source.** Dukascopy BTCUSD D1 against Binance BTCUSDT 1d fails the whole-span check (99th percentile 4.1%, limit 3%), with the disagreement in 2017 to 2020 (up to 6.6% on a day). The Exness terminal's BTCUSD (a USD quote, from 2018-12) agrees with Binance from 2019 (median -2 to +13 bp, 99th percentile 36 to 206 bp) but sits 47 to 343 bp from Dukascopy before 2021 (`output/btc_triangle.out`): **Dukascopy BTCUSD is the odd one out before 2021**, not the USDT quote as I first guessed. Verdicts: Dukascopy BTCUSD usable from 2021-01-01; Binance BTCUSDT from 2019-01-01; Binance ETHUSDT from 2021-01-01 (its Exness comparison fails in 2020 by 19 bp on the 99th percentile). Bars before those dates are quarantined, not averaged.
11. **Binance H1 feed glitch:** 43 hourly bars on 2018-02-09 to 2018-02-11 sit 28 min 14.8 s off the hour in both ETHUSDT and BTCUSDT (before the 2021 cut; loader rule drops them).

## 3. Roll consistency between timeframes (bars before 2025, 1e-5 relative tolerance)

44 comparisons (H4 to D1 for every instrument; H1 to D1, H1 to H4, M15 to H1, M5 to H1 where both exist). Lowest match rates: 

| Instrument | From to | Days or bars | Open | High | Low | Close |
|---|---|---:|---:|---:|---:|---:|
| EURUSD | H1 to D1 | 3115 | 0.9994 | 0.9981 | 0.9987 | 0.9878 |
| USDCAD | H1 to D1 | 3115 | 0.9997 | 0.9987 | 0.9994 | 0.9920 |
| BTCUSD | H4 to D1 | 2688 | 0.9993 | 0.9989 | 0.9996 | 0.9926 |
| NATGAS | H4 to D1 | 3092 | 0.9994 | 0.9994 | 0.9990 | 0.9974 |
| XAGUSD | H4 to D1 | 3096 | 0.9994 | 0.9994 | 0.9987 | 0.9974 |
| XAUUSD | H4 to D1 | 3096 | 0.9994 | 0.9990 | 0.9987 | 0.9974 |

Every comparison has open, high and low matching on at least 99.8% of days and close on at least 98.8%. The misses cluster on Fridays and on days with the synthetic EURUSD fill bars (defect 1).

## 4. Cross-source validation (pre-2025 daily closes; anything that fails is quarantined, not averaged)

| Instrument | Counterpart | Verdict | n | Median abs log ratio | p99 | Median bias | Detail |
|---|---|---|---:|---:|---:|---:|---|
| EURUSD | ECB euro reference fix | PASS | 2561 | 0.188% | 1.252% | 0.005% | H1 14:00 Berlin vs fix: median 0.033%, p99 0.192%, PASS |
| GBPUSD | ECB euro reference fix (derived cross) | PASS | 2561 | 0.214% | 1.317% | -0.01% | H1 14:00 Berlin vs fix: median 0.038%, p99 0.204%, PASS |
| USDCAD | ECB euro reference fix (derived cross) | PASS | 2561 | 0.215% | 1.146% | -0.015% | H1 14:00 Berlin vs fix: median 0.03%, p99 0.191%, PASS |
| AUDUSD | ECB euro reference fix (derived cross) | PASS | 2561 | 0.244% | 1.516% | -0.023% |  |
| NZDUSD | ECB euro reference fix (derived cross) | PASS | 2561 | 0.252% | 1.552% | -0.027% |  |
| USDJPY | ECB euro reference fix (derived cross) | PASS | 2419 | 0.188% | 1.336% | 0.008% |  |
| USDCHF | ECB euro reference fix (derived cross) | PASS | 2419 | 0.19% | 1.123% | -0.023% |  |
| EURGBP | ECB euro reference fix | PASS | 2561 | 0.164% | 1.036% | -0.014% |  |
| EURJPY | ECB euro reference fix | PASS | 2561 | 0.191% | 1.134% | 0.008% |  |
| GBPJPY | ECB euro reference fix (derived cross) | PASS | 2561 | 0.225% | 1.554% | 0.003% |  |
| EURCHF | ECB euro reference fix | PASS | 2561 | 0.127% | 0.786% | -0.016% |  |
| EURAUD | ECB euro reference fix | PASS | 2561 | 0.185% | 1.179% | -0.004% |  |
| AUDJPY | ECB euro reference fix (derived cross) | PASS | 2561 | 0.237% | 1.555% | -0.005% |  |
| CADJPY | ECB euro reference fix (derived cross) | PASS | 2561 | 0.262% | 1.475% | -0.001% |  |
| AUDNZD | ECB euro reference fix (derived cross) | PASS | 2561 | 0.124% | 0.802% | -0.021% |  |
| GBPCHF | ECB euro reference fix (derived cross) | PASS | 2561 | 0.191% | 1.161% | -0.017% |  |
| NZDJPY | ECB euro reference fix (derived cross) | PASS | 2561 | 0.244% | 1.508% | -0.024% |  |
| BTCUSD | Binance spot BTCUSDT 1d | PARTIAL | 2614 | 0.165% | 4.102% | -0.143% |  |
| XAUUSD | - | NONE | - | - | - | - | no free source with usable terms found; internal checks only |
| XAGUSD | - | NONE | - | - | - | - | no free source with usable terms found; internal checks only |
| US30 | - | NONE | - | - | - | - | no free source with usable terms found; internal checks only |
| US500 | - | NONE | - | - | - | - | no free source with usable terms found; internal checks only |
| USTEC | - | NONE | - | - | - | - | no free source with usable terms found; internal checks only |
| DE40 | - | NONE | - | - | - | - | no free source with usable terms found; internal checks only |
| UK100 | - | NONE | - | - | - | - | no free source with usable terms found; internal checks only |
| JP225 | - | NONE | - | - | - | - | no free source with usable terms found; internal checks only |
| USOIL | - | NONE | - | - | - | - | no free source with usable terms found; internal checks only |
| UKOIL | - | NONE | - | - | - | - | no free source with usable terms found; internal checks only |
| NATGAS | - | NONE | - | - | - | - | no free source with usable terms found; internal checks only |

Tolerance rationale (stated before the run, one correction disclosed): the Dukascopy D1 close is at about 24:00 UTC and the ECB fix at about 12:15-13:15 UTC, so single days differ by the afternoon move; the tolerance is on the distribution (median <= 0.35%, p99 <= 2.0%, bias <= 0.10%). My first day-alignment criterion ('correlation of daily changes highest at lag 0') was mis-specified and failed 8 of 17 pairs for a reason that is built into the clocks (the bar's afternoon belongs to the next fix's change); I replaced it with 'lag +1 correlation near 0 and lag 0 at least 0.25' and added the sharper H1 test, which passes with a median difference of 0.03%. The criteria were changed after seeing the first results; the thresholds on level agreement were not.

**Not externally validated:** gold, silver, the six indices and the three energies. Stooq sits behind a JavaScript proof-of-work wall (a bot check that is not bypassed here); Yahoo and similar sources forbid scraping; the Fed and FRED hold no such series with usable terms. They stay on internal evidence (structure, roll consistency, outlier review) and are marked `external_check: NONE`. ETH has a single source.

## 5. Fetched this session (free sources, no key, no login)

| File | Rows | First | Last | Checksum failures | Duplicate timestamps |
|---|---:|---|---|---:|---:|
| ETHUSDT_D1.parquet | 3,271 | 2017-08-17 | 2026-07-31 | 0 | 0 |
| ETHUSDT_H4.parquet | 19,608 | 2017-08-17 | 2026-07-31 | 0 | 0 |
| ETHUSDT_H1.parquet | 78,373 | 2017-08-17 | 2026-07-31 | 0 | 0 |
| BTCUSDT_D1.parquet | 3,271 | 2017-08-17 | 2026-07-31 | 0 | 0 |
| BTCUSDT_H4.parquet | 19,608 | 2017-08-17 | 2026-07-31 | 0 | 0 |
| BTCUSDT_H1.parquet | 78,373 | 2017-08-17 | 2026-07-31 | 0 | 0 |

Details, URLs, terms and hashes: DATA_LEDGER.md (2026-11-20 section). Raw files are in `data/fetched_2026-11-20/`, git-ignored.

## 6. Per-file table

Columns: rows; first and last bar; intra-week gaps (missing bars outside the weekend closure); weekend-closure bars before 2025 that are not flat fills; flat zero-volume fills before 2025; bars beyond 8 sigma before 2025; verdict.

| Store | File | Rows | First | Last | Intra-week gaps (missing bars) | Weekend bars | Flat fills | >8 sigma | Verdict |
|---|---|---:|---|---|---:|---:|---:|---:|---|
| FETCHED_2026-11-20 | BTCUSDT_D1.parquet | 3271 | 2017-08-17 | 2026-07-31 | 0 (0) | 0 | 0 | 2 | TRUSTED-WITH-CAVEAT |
| FETCHED_2026-11-20 | BTCUSDT_H1.parquet | 78373 | 2017-08-17 | 2026-07-31 | 28 (127) | 0 | 4 | 411 | TRUSTED-WITH-CAVEAT |
| FETCHED_2026-11-20 | BTCUSDT_H4.parquet | 19608 | 2017-08-17 | 2026-07-31 | 9 (17) | 0 | 0 | 89 | TRUSTED-WITH-CAVEAT |
| FETCHED_2026-11-20 | ETHUSDT_D1.parquet | 3271 | 2017-08-17 | 2026-07-31 | 0 (0) | 0 | 0 | 2 | TRUSTED-WITH-CAVEAT |
| FETCHED_2026-11-20 | ETHUSDT_H1.parquet | 78373 | 2017-08-17 | 2026-07-31 | 28 (127) | 0 | 6 | 324 | TRUSTED-WITH-CAVEAT |
| FETCHED_2026-11-20 | ETHUSDT_H4.parquet | 19608 | 2017-08-17 | 2026-07-31 | 9 (17) | 0 | 0 | 56 | TRUSTED-WITH-CAVEAT |
| FRE_intraday | EURUSD_H1_2026-06-10_2026-10-29.pa | 1944 | 2026-06-10 | 2026-09-30 | 0 (0) |  |  |  | TRUSTED-WITH-CAVEAT |
| FRE_intraday | GBPUSD_H1_2022-01-01_2025-01-01.pa | 18713 | 2022-01-02 | 2024-12-31 | 2 (28) | 0 | 0 | 57 | TRUSTED-WITH-CAVEAT |
| FRE_intraday | USDCAD_H1_2015-01-01_2025-01-01.pa | 62346 | 2015-01-01 | 2024-12-31 | 7 (118) | 0 | 0 | 158 | TRUSTED-WITH-CAVEAT |
| FRE_tier2 | AUDJPY_D1.parquet | 3623 | 2015-01-01 | 2026-08-03 | 0 (0) | 0 | 0 | 1 | TRUSTED-WITH-CAVEAT |
| FRE_tier2 | AUDJPY_H4.parquet | 18670 | 2015-01-01 | 2026-08-04 | 10 (38) | 0 | 0 | 34 | TRUSTED-WITH-CAVEAT |
| FRE_tier2 | AUDNZD_D1.parquet | 3624 | 2015-01-01 | 2026-08-03 | 0 (0) | 0 | 0 | 0 | TRUSTED-WITH-CAVEAT |
| FRE_tier2 | AUDNZD_H4.parquet | 18671 | 2015-01-01 | 2026-08-04 | 10 (38) | 0 | 0 | 19 | TRUSTED-WITH-CAVEAT |
| FRE_tier2 | BTCUSD_D1.parquet | 3281 | 2017-05-07 | 2026-08-03 | 89 (95) | 0 | 0 | 1 | TRUSTED-WITH-CAVEAT |
| FRE_tier2 | BTCUSD_H4.parquet | 19112 | 2017-05-07 | 2026-08-04 | 171 (1142) | 0 | 0 | 96 | TRUSTED-WITH-CAVEAT |
| FRE_tier2 | CADJPY_D1.parquet | 3623 | 2015-01-01 | 2026-08-03 | 0 (0) | 0 | 0 | 1 | TRUSTED-WITH-CAVEAT |
| FRE_tier2 | CADJPY_H4.parquet | 18670 | 2015-01-01 | 2026-08-04 | 10 (38) | 0 | 0 | 40 | TRUSTED-WITH-CAVEAT |
| FRE_tier2 | DE40_D1.parquet | 3416 | 2015-01-01 | 2026-08-03 | 1 (1) | 0 | 0 | 10 | TRUSTED-WITH-CAVEAT |
| FRE_tier2 | DE40_H4.parquet | 17213 | 2015-01-01 | 2026-08-04 | 645 (862) | 0 | 56 | 73 | TRUSTED-WITH-CAVEAT |
| FRE_tier2 | EURAUD_D1.parquet | 3624 | 2015-01-01 | 2026-08-03 | 0 (0) | 0 | 0 | 0 | TRUSTED-WITH-CAVEAT |
| FRE_tier2 | EURAUD_H4.parquet | 18671 | 2015-01-01 | 2026-08-04 | 10 (38) | 0 | 0 | 24 | TRUSTED-WITH-CAVEAT |
| FRE_tier2 | EURCHF_D1.parquet | 3624 | 2015-01-01 | 2026-08-03 | 0 (0) | 0 | 0 | 1 | TRUSTED-WITH-CAVEAT |
| FRE_tier2 | EURCHF_H4.parquet | 18671 | 2015-01-01 | 2026-08-04 | 10 (38) | 0 | 0 | 23 | TRUSTED-WITH-CAVEAT |
| FRE_tier2 | EURGBP_D1.parquet | 3624 | 2015-01-01 | 2026-08-03 | 0 (0) | 0 | 0 | 2 | TRUSTED-WITH-CAVEAT |
| FRE_tier2 | EURGBP_H4.parquet | 18671 | 2015-01-01 | 2026-08-04 | 10 (38) | 0 | 0 | 36 | TRUSTED-WITH-CAVEAT |
| FRE_tier2 | EURJPY_D1.parquet | 3624 | 2015-01-01 | 2026-08-03 | 0 (0) | 0 | 0 | 3 | TRUSTED-WITH-CAVEAT |
| FRE_tier2 | EURJPY_H4.parquet | 18671 | 2015-01-01 | 2026-08-04 | 10 (38) | 0 | 0 | 39 | TRUSTED-WITH-CAVEAT |
| FRE_tier2 | GBPCHF_D1.parquet | 3621 | 2015-01-01 | 2026-08-03 | 0 (0) | 0 | 0 | 3 | TRUSTED-WITH-CAVEAT |
| FRE_tier2 | GBPCHF_H4.parquet | 18666 | 2015-01-01 | 2026-08-04 | 9 (34) | 0 | 0 | 35 | TRUSTED-WITH-CAVEAT |
| FRE_tier2 | GBPJPY_D1.parquet | 3623 | 2015-01-01 | 2026-08-03 | 0 (0) | 0 | 0 | 3 | TRUSTED-WITH-CAVEAT |
| FRE_tier2 | GBPJPY_H4.parquet | 18670 | 2015-01-01 | 2026-08-04 | 10 (38) | 0 | 0 | 39 | TRUSTED-WITH-CAVEAT |
| FRE_tier2 | JP225_D1.parquet | 3438 | 2015-01-02 | 2026-08-03 | 0 (0) | 0 | 0 | 5 | TRUSTED-WITH-CAVEAT |
| FRE_tier2 | JP225_H4.parquet | 17972 | 2015-01-02 | 2026-08-04 | 297 (360) | 0 | 63 | 72 | TRUSTED-WITH-CAVEAT |
| FRE_tier2 | NATGAS_D1.parquet | 3599 | 2015-01-02 | 2026-08-03 | 2 (2) | 0 | 1 | 3 | TRUSTED-WITH-CAVEAT |
| FRE_tier2 | NATGAS_H4.parquet | 18515 | 2015-01-02 | 2026-08-04 | 12 (57) | 0 | 6 | 114 | TRUSTED-WITH-CAVEAT |
| FRE_tier2 | NZDJPY_D1.parquet | 3622 | 2015-01-01 | 2026-08-03 | 0 (0) | 0 | 0 | 2 | TRUSTED-WITH-CAVEAT |
| FRE_tier2 | NZDJPY_H4.parquet | 18669 | 2015-01-01 | 2026-08-04 | 10 (38) | 0 | 0 | 34 | TRUSTED-WITH-CAVEAT |
| FRE_tier2 | UK100_D1.parquet | 3406 | 2015-01-01 | 2026-08-03 | 3 (3) | 0 | 0 | 7 | TRUSTED-WITH-CAVEAT |
| FRE_tier2 | UK100_H4.parquet | 17154 | 2015-01-01 | 2026-08-04 | 648 (861) | 0 | 130 | 55 | TRUSTED-WITH-CAVEAT |
| FRE_tier2 | UKOIL_D1.parquet | 2998 | 2015-01-02 | 2026-08-03 | 6 (6) | 0 | 0 | 9 | TRUSTED-WITH-CAVEAT |
| FRE_tier2 | UKOIL_H4.parquet | 17813 | 2015-01-02 | 2026-08-04 | 111 (161) | 0 | 0 | 59 | TRUSTED-WITH-CAVEAT |
| FRE_tier2 | US30_D1.parquet | 3447 | 2015-01-02 | 2026-08-03 | 0 (0) | 0 | 0 | 22 | TRUSTED-WITH-CAVEAT |
| FRE_tier2 | US30_H4.parquet | 17502 | 2015-01-02 | 2026-08-04 | 629 (747) | 0 | 0 | 125 | TRUSTED-WITH-CAVEAT |
| FRE_tier2 | US500_D1.parquet | 3445 | 2015-01-02 | 2026-08-03 | 0 (0) | 0 | 0 | 20 | TRUSTED-WITH-CAVEAT |
| FRE_tier2 | US500_H4.parquet | 17496 | 2015-01-02 | 2026-08-04 | 633 (753) | 0 | 0 | 118 | TRUSTED-WITH-CAVEAT |
| FRE_tier2 | USOIL_D1.parquet | 3573 | 2015-01-02 | 2026-08-03 | 0 (0) | 0 | 0 | 19 | TRUSTED-WITH-CAVEAT |
| FRE_tier2 | USOIL_H4.parquet | 18491 | 2015-01-02 | 2026-08-04 | 14 (51) | 0 | 0 | 101 | TRUSTED-WITH-CAVEAT |
| FRE_tier2 | USTEC_D1.parquet | 3447 | 2015-01-02 | 2026-08-03 | 0 (0) | 0 | 0 | 10 | TRUSTED-WITH-CAVEAT |
| FRE_tier2 | USTEC_H4.parquet | 17502 | 2015-01-02 | 2026-08-04 | 630 (748) | 0 | 1 | 100 | TRUSTED-WITH-CAVEAT |
| FRE_tier2 | XAGUSD_D1.parquet | 3603 | 2015-01-01 | 2026-08-03 | 0 (0) | 0 | 0 | 17 | TRUSTED-WITH-CAVEAT |
| FRE_tier2 | XAGUSD_H4.parquet | 18529 | 2015-01-01 | 2026-08-04 | 8 (44) | 0 | 0 | 54 | TRUSTED-WITH-CAVEAT |
| FRE_tier2 | XAUUSD_D1.parquet | 3603 | 2015-01-01 | 2026-08-03 | 0 (0) | 0 | 0 | 5 | TRUSTED-WITH-CAVEAT |
| FRE_tier2 | XAUUSD_H4.parquet | 18529 | 2015-01-01 | 2026-08-04 | 8 (44) | 0 | 0 | 53 | TRUSTED-WITH-CAVEAT |
| MERGED_2026-12-02 | GBPUSD_H1.parquet | 62334 | 2015-01-01 | 2024-12-31 | 12 (123) | 2 | 0 | 200 | TRUSTED-WITH-CAVEAT |
| MPTAP_cache | EURUSD_H1.parquet | 3072 | 2025-06-04 | 2025-12-01 | 0 (0) |  |  |  | QUARANTINED |
| MPTAP_cache | EURUSD_H4.parquet | 1445 | 2014-10-20 | 2025-12-01 | 2 (8) | 0 | 0 | 3 | QUARANTINED |
| MPTAP_cache | GBPUSD_H4.parquet | 921 | 2014-10-20 | 2015-05-15 | 2 (8) | 0 | 0 | 2 | QUARANTINED |
| MPTAP_cache | USDCAD_H4.parquet | 921 | 2014-10-20 | 2015-05-15 | 2 (8) | 0 | 0 | 3 | QUARANTINED |
| MPTA_cache | AUDUSD_D1.parquet | 3577 | 2015-01-01 | 2026-06-09 | 0 (0) | 0 | 0 | 2 | TRUSTED-WITH-CAVEAT |
| MPTA_cache | AUDUSD_H4.parquet | 18421 | 2015-01-01 | 2026-06-09 | 10 (38) | 0 | 0 | 28 | TRUSTED-WITH-CAVEAT |
| MPTA_cache | EURUSD_D1.parquet | 3625 | 2015-01-01 | 2026-08-03 | 0 (0) | 0 | 0 | 1 | TRUSTED-WITH-CAVEAT |
| MPTA_cache | EURUSD_H1.parquet | 71484 | 2015-01-01 | 2026-06-12 | 18 (168) | 7 | 29 | 198 | TRUSTED-WITH-CAVEAT |
| MPTA_cache | EURUSD_H4.parquet | 20488 | 2014-01-01 | 2026-08-03 | 13 (39) | 0 | 204 | 70 | TRUSTED-WITH-CAVEAT |
| MPTA_cache | EURUSD_M15.parquet | 284277 | 2015-01-01 | 2026-05-27 | 22 (738) | 6 | 0 | 679 | TRUSTED-WITH-CAVEAT |
| MPTA_cache | EURUSD_M5.parquet | 852437 | 2015-01-01 | 2026-05-26 | 135 (2369) | 6 | 1 | 1935 | TRUSTED-WITH-CAVEAT |
| MPTA_cache | GBPUSD_D1.parquet | 3623 | 2015-01-01 | 2026-08-03 | 0 (0) | 0 | 0 | 4 | TRUSTED-WITH-CAVEAT |
| MPTA_cache | GBPUSD_H1.parquet | 43621 | 2015-01-01 | 2021-12-31 | 10 (95) | 2 | 0 | 143 | TRUSTED-WITH-CAVEAT |
| MPTA_cache | GBPUSD_H4.parquet | 20480 | 2014-01-01 | 2026-08-03 | 12 (46) | 0 | 203 | 57 | TRUSTED-WITH-CAVEAT |
| MPTA_cache | GBPUSD_M15.parquet | 174443 | 2015-01-01 | 2021-12-31 | 9 (372) | 2 | 0 | 488 | TRUSTED-WITH-CAVEAT |
| MPTA_cache | NZDUSD_D1.parquet | 3574 | 2015-01-01 | 2026-06-09 | 0 (0) | 0 | 0 | 1 | TRUSTED-WITH-CAVEAT |
| MPTA_cache | NZDUSD_H4.parquet | 18418 | 2015-01-01 | 2026-06-09 | 10 (38) | 0 | 0 | 27 | TRUSTED-WITH-CAVEAT |
| MPTA_cache | USDCAD_D1.parquet | 3624 | 2015-01-01 | 2026-08-03 | 0 (0) | 0 | 0 | 0 | TRUSTED-WITH-CAVEAT |
| MPTA_cache | USDCAD_H4.parquet | 20489 | 2014-01-01 | 2026-08-03 | 10 (38) | 0 | 203 | 45 | TRUSTED-WITH-CAVEAT |
| MPTA_cache | USDCHF_D1.parquet | 3436 | 2015-07-24 | 2026-07-19 | 0 (0) | 0 | 0 | 2 | TRUSTED-WITH-CAVEAT |
| MPTA_cache | USDCHF_H4.parquet | 18604 | 2015-01-01 | 2026-07-20 | 10 (38) | 0 | 0 | 29 | TRUSTED-WITH-CAVEAT |
| MPTA_cache | USDJPY_D1.parquet | 3436 | 2015-07-24 | 2026-07-19 | 0 (0) | 0 | 0 | 4 | TRUSTED-WITH-CAVEAT |
| MPTA_cache | USDJPY_H4.parquet | 18604 | 2015-01-01 | 2026-07-20 | 10 (38) | 0 | 0 | 63 | TRUSTED-WITH-CAVEAT |
| MPTA_root | EURUSD_H4.parquet | 274 | 2026-05-01 | 2026-07-02 | 0 (0) |  |  |  | QUARANTINED |
| MPTA_root | GBPUSD_H4.parquet | 274 | 2026-05-01 | 2026-07-02 | 0 (0) |  |  |  | QUARANTINED |
| MT5SQUAD_2026-12-02 | AUDUSD_D1.parquet | 2628 | 2018-07-03 | 2026-12-02 | 4 (4) | 0 | 0 | 2 | TRUSTED-WITH-CAVEAT |
| MT5SQUAD_2026-12-02 | AUDUSD_H1.parquet | 34694 | 2018-07-03 | 2026-12-02 | 790 (18216) | 163 | 0 | 35 | TRUSTED-WITH-CAVEAT |
| MT5SQUAD_2026-12-02 | AUDUSD_H4.parquet | 9666 | 2018-07-03 | 2026-12-02 | 789 (3959) | 163 | 0 | 10 | TRUSTED-WITH-CAVEAT |
| MT5SQUAD_2026-12-02 | EURJPY_D1.parquet | 2628 | 2018-07-03 | 2026-12-02 | 4 (4) | 0 | 0 | 1 | TRUSTED-WITH-CAVEAT |
| MT5SQUAD_2026-12-02 | EURJPY_H1.parquet | 34694 | 2018-07-03 | 2026-12-02 | 790 (18216) | 163 | 0 | 61 | TRUSTED-WITH-CAVEAT |
| MT5SQUAD_2026-12-02 | EURJPY_H4.parquet | 9666 | 2018-07-03 | 2026-12-02 | 789 (3959) | 163 | 0 | 19 | TRUSTED-WITH-CAVEAT |
| MT5SQUAD_2026-12-02 | EURUSD_D1.parquet | 2628 | 2018-07-03 | 2026-12-02 | 4 (4) | 0 | 0 | 1 | TRUSTED-WITH-CAVEAT |
| MT5SQUAD_2026-12-02 | EURUSD_H1.parquet | 34694 | 2018-07-03 | 2026-12-02 | 790 (18216) | 163 | 0 | 60 | TRUSTED-WITH-CAVEAT |
| MT5SQUAD_2026-12-02 | EURUSD_H4.parquet | 9666 | 2018-07-03 | 2026-12-02 | 789 (3959) | 163 | 0 | 15 | TRUSTED-WITH-CAVEAT |
| MT5SQUAD_2026-12-02 | GBPJPY_D1.parquet | 8401 | 2000-01-02 | 2026-12-02 | 10 (10) | 1 | 0 | 14 | TRUSTED-WITH-CAVEAT |
| MT5SQUAD_2026-12-02 | GBPJPY_H1.parquet | 100369 | 2010-10-12 | 2026-12-02 | 191 (3843) | 163 | 0 | 211 | TRUSTED-WITH-CAVEAT |
| MT5SQUAD_2026-12-02 | GBPJPY_H4.parquet | 35384 | 2005-01-02 | 2026-12-02 | 186 (782) | 164 | 0 | 74 | TRUSTED-WITH-CAVEAT |
| MT5SQUAD_2026-12-02 | GBPUSD_D1.parquet | 2628 | 2018-07-03 | 2026-12-02 | 4 (4) | 0 | 0 | 2 | TRUSTED-WITH-CAVEAT |
| MT5SQUAD_2026-12-02 | GBPUSD_H1.parquet | 34694 | 2018-07-03 | 2026-12-02 | 790 (18216) | 163 | 0 | 54 | TRUSTED-WITH-CAVEAT |
| MT5SQUAD_2026-12-02 | GBPUSD_H4.parquet | 9666 | 2018-07-03 | 2026-12-02 | 789 (3959) | 163 | 0 | 17 | TRUSTED-WITH-CAVEAT |
| MT5SQUAD_2026-12-02 | NZDUSD_D1.parquet | 2628 | 2018-07-03 | 2026-12-02 | 4 (4) | 0 | 0 | 1 | TRUSTED-WITH-CAVEAT |
| MT5SQUAD_2026-12-02 | NZDUSD_H1.parquet | 34694 | 2018-07-03 | 2026-12-02 | 790 (18216) | 163 | 0 | 30 | TRUSTED-WITH-CAVEAT |
| MT5SQUAD_2026-12-02 | NZDUSD_H4.parquet | 9666 | 2018-07-03 | 2026-12-02 | 789 (3959) | 163 | 0 | 8 | TRUSTED-WITH-CAVEAT |
| MT5SQUAD_2026-12-02 | USDCAD_D1.parquet | 2628 | 2018-07-03 | 2026-12-02 | 4 (4) | 0 | 0 | 0 | TRUSTED-WITH-CAVEAT |
| MT5SQUAD_2026-12-02 | USDCAD_H1.parquet | 34694 | 2018-07-03 | 2026-12-02 | 790 (18216) | 163 | 0 | 28 | TRUSTED-WITH-CAVEAT |
| MT5SQUAD_2026-12-02 | USDCAD_H4.parquet | 9666 | 2018-07-03 | 2026-12-02 | 789 (3959) | 163 | 0 | 7 | TRUSTED-WITH-CAVEAT |
| MT5SQUAD_2026-12-02 | USDCHF_D1.parquet | 2628 | 2018-07-03 | 2026-12-02 | 4 (4) | 0 | 0 | 2 | TRUSTED-WITH-CAVEAT |
| MT5SQUAD_2026-12-02 | USDCHF_H1.parquet | 34693 | 2018-07-03 | 2026-12-02 | 790 (18216) | 163 | 0 | 59 | TRUSTED-WITH-CAVEAT |
| MT5SQUAD_2026-12-02 | USDCHF_H4.parquet | 9666 | 2018-07-03 | 2026-12-02 | 789 (3959) | 163 | 0 | 16 | TRUSTED-WITH-CAVEAT |
| MT5SQUAD_2026-12-02 | USDJPY_D1.parquet | 2628 | 2018-07-03 | 2026-12-02 | 4 (4) | 0 | 0 | 4 | TRUSTED-WITH-CAVEAT |
| MT5SQUAD_2026-12-02 | USDJPY_H1.parquet | 34694 | 2018-07-03 | 2026-12-02 | 790 (18216) | 163 | 0 | 95 | TRUSTED-WITH-CAVEAT |
| MT5SQUAD_2026-12-02 | USDJPY_H4.parquet | 9666 | 2018-07-03 | 2026-12-02 | 789 (3959) | 163 | 0 | 32 | TRUSTED-WITH-CAVEAT |
| MT5SQUAD_2026-12-02 | XAGUSD_D1.parquet | 2620 | 2018-06-28 | 2026-12-02 | 4 (4) | 0 | 0 | 16 | TRUSTED-WITH-CAVEAT |
| MT5SQUAD_2026-12-02 | XAGUSD_H1.parquet | 32974 | 2018-06-28 | 2026-12-02 | 1902 (19418) | 163 | 0 | 70 | TRUSTED-WITH-CAVEAT |
| MT5SQUAD_2026-12-02 | XAGUSD_H4.parquet | 9608 | 2018-06-28 | 2026-12-02 | 788 (3956) | 163 | 0 | 27 | TRUSTED-WITH-CAVEAT |
| MT5SQUAD_2026-12-02 | XAUUSD_D1.parquet | 3968 | 2014-01-14 | 2026-12-02 | 5 (5) | 0 | 0 | 5 | TRUSTED-WITH-CAVEAT |
| MT5SQUAD_2026-12-02 | XAUUSD_H1.parquet | 58695 | 2014-01-14 | 2026-12-02 | 2974 (24542) | 327 | 0 | 189 | TRUSTED-WITH-CAVEAT |
| MT5SQUAD_2026-12-02 | XAUUSD_H4.parquet | 16698 | 2014-01-14 | 2026-12-02 | 981 (4753) | 324 | 0 | 43 | TRUSTED-WITH-CAVEAT |
## 7. Exness demo terminal versus the held files (pre-2025; `scripts/xcheck_exness.py`, `EXNESS_CROSSCHECK_2026-11-20.md`)

Export by the parent session, read-only, 12 instruments, H1 and D1 up to 2024-12-31, server clock fixed GMT+0 (no DST). Findings:

1. **Exness 'H1' before 2021-07-19 (crypto 2021-07-17) is not hourly.** Every such bar sits at 00:00 and is identical to the D1 bar of that day (906 of 906 for EURUSD, 906 of 906 for XAUUSD, 885 of 885 for BTCUSD). The 'Sunday 00:00 bars' the exporter saw in 2018-2021 are Sunday daily stubs, not weekend filler (no flat bar, no zero tick volume). **True H1 depth before the seal is 2021-07-19 to 2024-12-31 (about 3.45 years), not 2018.** Daily depth is real from 2018-06 (FX, metals, US indices) and 2018-12 (crypto). The loader must drop the filler rows.
2. **Time zone confirmed:** the H1 return correlation peaks at lag 0 for EURUSD, GBPUSD, USDCAD and ETHUSD, and every Exness D1 bar equals the UTC-day aggregate of its H1 bars (match 1.000, offset 0 for all 12). The Exness D1 day is the UTC calendar day, the same as Dukascopy's.
3. **Bid basis confirmed for FX:** H1 close differences, Exness minus Dukascopy BID, have median -0.08 to -0.28 bp and 1st to 99th percentile within about -4 to +2 bp (EURUSD -2.9 to +0.8): a mid series would sit about +0.5 pip higher. D1 closes agree to within about -5 to +8 bp at the 1st and 99th percentile for the four FX pairs and gold.
4. **Instruments that do NOT match closely:** silver (median -3.8 bp, 38% of days beyond 5 bp), US500, US30, USTEC (D1 1st to 99th percentile about -18 to +27 bp, 39 to 47% of days beyond 5 bp; H4 median +5 bp), DE30 versus Dukascopy DE40 (D1 -48 to +48 bp, 150 days present in Dukascopy and missing in Exness, so the symbols are the same index but not the same price series) and BTC. Index CFDs differ by feed (cash versus futures-based pricing and close time); do not mix Exness and Dukascopy index bars in one series.
5. **Session boundaries:** FX weekly open 21:00 UTC in summer and 22:00 in winter on both sides; Exness metals and indices open one hour later (22:00 and 23:00); BTC and ETH trade continuously. GBPUSD on Exness shows 37 summer and 15 winter weeks whose first bar is 00:00 (the Sunday evening hours are missing).
6. **Spread:** the bar's own spread field (points; typically the last or maximum spread seen in the bar; not a quote series) is the first measured spread series. Medians over true H1 (points, point size in brackets): . EURUSD 8 points is 0.8 pip; XAUUSD 200 points is $0.20; US500 about 1.5 index points. The full table by hour and year is in `output/exness_spread_by_hour.csv`; it replaces the placeholder cost tables for the Standard account once the daily logger has confirmed it.

| Symbol | Counterpart (H1 or H4) | Overlap bars | Close diff median bp | p01 | p99 | Beyond 5 bp | D1 diff median bp | D1 p01 | D1 p99 | D1 beyond 5 bp |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| AUDJPY | Dukascopy BID (Tier-2) (H4) | 5573 | -0.703 | -3.45 | 4.65 | 0.0133 | -0.708 | -5.7 | 9.41 | 0.0572 |
| AUDNZD | Dukascopy BID (Tier-2) (H4) | 5573 | -0.096 | -4.62 | 4.32 | 0.0138 | -0.28 | -6.9 | 7.5 | 0.0523 |
| AUDUSD | Dukascopy BID (agent cache) (H4) | 5573 | -0.15 | -2.17 | 4.45 | 0.0108 | -0.279 | -4.92 | 7.91 | 0.0459 |
| BTCUSD | Dukascopy BID (Tier-2) (H4) | 7560 | 7.244 | -11.41 | 32.14 | 0.6713 | 10.751 | -16.8 | 294.31 | 0.7613 |
| CADJPY | Dukascopy BID (Tier-2) (H4) | 5573 | -1.051 | -4.4 | 4.83 | 0.0174 | -0.801 | -7.48 | 9.46 | 0.0607 |
| DE30 | Dukascopy BID (Tier-2) (H4) | 5353 | 0.668 | -11.78 | 30.81 | 0.3533 | 1.104 | -47.59 | 48.33 | 0.463 |
| ETHUSD | Binance ETHUSDT (H1) | 30317 | -2.257 | -21.96 | 16.07 | 0.4463 | -4.714 | -140.39 | 126.84 | 0.62 |
| EURAUD | Dukascopy BID (Tier-2) (H4) | 5573 | 0.0 | -2.68 | 4.13 | 0.0106 | -0.125 | -5.7 | 6.99 | 0.038 |
| EURCHF | Dukascopy BID (Tier-2) (H4) | 5573 | -0.832 | -3.94 | 3.9 | 0.0124 | -0.712 | -10.02 | 8.21 | 0.0503 |
| EURGBP | Dukascopy BID (Tier-2) (H4) | 5573 | -0.358 | -2.48 | 2.88 | 0.0061 | -0.454 | -4.03 | 5.78 | 0.0232 |
| EURJPY | Dukascopy BID (Tier-2) (H4) | 5573 | -0.37 | -2.32 | 2.09 | 0.0045 | -0.441 | -4.18 | 5.4 | 0.0202 |
| EURUSD | Dukascopy BID (agent cache) (H1) | 21564 | -0.281 | -2.93 | 0.76 | 0.0032 | -0.276 | -3.5 | 4.5 | 0.0128 |
| GBPCHF | Dukascopy BID (Tier-2) (H4) | 5572 | -0.321 | -6.0 | 3.61 | 0.0406 | -0.311 | -8.61 | 7.86 | 0.1747 |
| GBPJPY | Dukascopy BID (Tier-2) (H4) | 5573 | -0.103 | -3.47 | 2.88 | 0.0081 | -0.199 | -4.97 | 6.67 | 0.0291 |
| GBPUSD | Dukascopy BID (agent cache) (H1) | 21545 | -0.076 | -4.06 | 1.73 | 0.0085 | -0.078 | -3.49 | 8.15 | 0.037 |
| JP225 | Dukascopy BID (Tier-2) (H4) | 5362 | -0.981 | -15.92 | 13.21 | 0.1671 | -2.56 | -49.77 | 43.69 | 0.4272 |
| NZDJPY | Dukascopy BID (Tier-2) (H4) | 5572 | -1.54 | -6.59 | 6.41 | 0.0589 | -1.405 | -9.81 | 11.12 | 0.2058 |
| NZDUSD | Dukascopy BID (agent cache) (H4) | 5572 | -0.489 | -4.24 | 6.23 | 0.0206 | -0.605 | -6.29 | 10.54 | 0.0755 |
| UK100 | Dukascopy BID (Tier-2) (H4) | 5244 | 3.118 | -13.64 | 25.3 | 0.5294 | 2.434 | -35.35 | 53.79 | 0.5958 |
| UKOIL | Dukascopy BID (Tier-2) (H4) | 5324 | -35.634 | -335.15 | 23.91 | 0.9585 | -25.248 | -303.77 | 815.53 | 0.9213 |
| US30 | Dukascopy BID (Tier-2) (H4) | 5415 | 5.33 | -6.25 | 23.27 | 0.5416 | 2.65 | -22.01 | 26.4 | 0.4659 |
| US500 | Dukascopy BID (Tier-2) (H4) | 5415 | 4.662 | -7.19 | 22.41 | 0.5027 | 1.818 | -18.43 | 24.81 | 0.3882 |
| USDCAD | Dukascopy BID (FRE intraday) (H1) | 21562 | -0.156 | -2.35 | 1.89 | 0.0038 | -0.296 | -3.73 | 5.32 | 0.0192 |
| USDCHF | Dukascopy BID (agent cache) (H4) | 5573 | -0.113 | -3.03 | 6.01 | 0.0163 | -0.113 | -4.84 | 11.35 | 0.0553 |
| USDJPY | Dukascopy BID (agent cache) (H4) | 5573 | -0.206 | -2.9 | 2.99 | 0.0057 | -0.355 | -4.68 | 5.71 | 0.0202 |
| USOIL | Dukascopy BID (Tier-2) (H4) | 5533 | -25.794 | -237.12 | 29.96 | 0.8856 | -9.538 | -213.35 | 891.28 | 0.8671 |
| USTEC | Dukascopy BID (Tier-2) (H4) | 5415 | 5.196 | -8.08 | 22.64 | 0.538 | 2.871 | -21.63 | 24.79 | 0.4688 |
| XAGUSD | Dukascopy BID (Tier-2) (H4) | 5533 | -3.533 | -8.01 | 5.35 | 0.2257 | -3.77 | -11.2 | 21.04 | 0.3805 |
| XAUUSD | Dukascopy BID (Tier-2) (H4) | 5533 | 0.375 | -0.99 | 3.64 | 0.0069 | 0.355 | -3.04 | 6.83 | 0.0312 |


## 8. Not done

- No price check of any sealed bar (by rule). Anyone opening a seal must price-check that span first.
- The ask side was never fetched, so spread cannot be derived from data; costs remain placeholders until the read-only logger (`market_cost/`) has run for weeks.
- Dukascopy fetching is HELD by decision of the parent on Fiyin's delegation; existing Dukascopy files are TRUSTED-WITH-CAVEAT at best (provenance). The Exness terminal history through MT5 is the planned replacement and the planned cross-validation (done on 2026-11-20 from the parent's read-only export, section 7; I never touched the VM or MT5).
