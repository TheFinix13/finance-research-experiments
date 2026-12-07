# H6 amendment 2 (4 Dec 2026, still before any return, signal or P&L was computed)

## What went wrong with the data plan

The public Dukascopy daily-candle feed started answering HTTP 429 ("Too Many Requests", with a pointer to a new requester-pays S3 bucket) after a burst of about 1,200 requests across 3 attempts, the worst of them 32 parallel threads. The block persisted past 15 minutes even after all workers were stopped. The 12,448-file plan (4 instruments x 3,112 sessions) cannot be completed at the rate the feed tolerates, and the S3 route needs an AWS account that bills the requester; that is the owner's decision, not mine, so I did not use it. Nothing was circumvented: the fetcher now backs off on 429 and uses at most 3 threads.

## Changes (all made before a single return was computed)

1. **Study A (Dukascopy M1, long history).** Instrument set cut to US500 only. The fetch order is chronological from 2015-01-01, so the screen is covered first. The primary hypothesis becomes **US500-R1** (Gao's own instrument class, SPY/S&P 500) in place of US3-R1. G1 to G5, splits, rules, statistics and cost scenarios are otherwise exactly as registered, with US500 in place of the US3 portfolio. A stage is run only if US500 has valid signals on at least 95% of that stage's sessions; otherwise that stage is reported as data-blocked and nothing is substituted. USTEC, US30 and DE40 on Dukascopy are run only if fetching completes, and then only as exploratory leads.
2. **Study B (new): Exness-native M15, four instruments, 2023-06-26 to 2026-12-03.** This is the feed that would actually be traded, with the broker's own bar-level spread. Source: read-only export from terminal `MT5-EXPLORE` (demo, Exness-MT5Trial10), symbols US500m, USTECm, US30m, DE30m, M15 bars, UTC (alignment confirmed in `out/data_checks.json`). The terminal's history stops at 2023-06-26 for M15, so this study cannot reach back before then.
   - Same rules R1 to R4 and the same definitions, with price at T = close of the M15 bar stamped T minus 15 minutes (staleness limit 16 minutes). First half hour is two M15 bars, the last half hour is two M15 bars.
   - Cost is the actual per-session spread, direction-specific because the series is BID: a long pays the spread at the bar stamped C-30m (entry), a short pays the spread at the bar stamped C-15m (the last bar before the close). Points times the symbol's point size, divided by the BID entry price, in basis points. No constant-cost assumption in this study.
   - Splits: **B-dev** 2023-06-26 to 2025-12-31 (with era rows: Jul 2023 to Dec 2024 wide-spread era, 2025), **B-sealed** 2026-01-01 to 2026-12-03, opened once.
   - Primary for B: US3-R1 (equal weight of US500m, USTECm, US30m). Gate B1: mean net after actual spread > 0 with one-sided NW p <= 0.05 on B-dev. Gate B2: mean net > 0 with one-sided p <= 0.10 on B-sealed. Exploratory: 16 cells (4 instruments x R1 to R4), BH-FDR q = 0.05 on B-dev. Half-year folds are reported.
   - No volatility or news conditioning in B (sample too short to split further).
3. **Order of opening.** Study A is run through screen, confirm and sealed before Study B is opened, because B's 2025 to 2026 sessions are the same market days as A's sealed span (different feed, same underlying moves). B must not be used to adjust A.
4. **Reference instrument for volatility terciles** in the conditional tests is the first instrument of the primary portfolio (US500).
5. Cost scenarios c_mid and c_wide from amendment 1 apply to Study A only. Study B uses actual spreads.

Nothing about rules, definitions, gates G1 to G5 or the primary's role in the verdict is loosened. The only thing that shrank is sample breadth (one instrument in A) and the verdict can therefore speak only for US500 on the Dukascopy feed, plus the 3.4-year Exness window for all four.
