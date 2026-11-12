# Intraday cache added 28 Oct 2026 (Claude Code, trading-ops)

Source: Dukascopy public datafeed (BID candles), fetched with [fetch_dukascopy_candles.py](/Users/the1finix/Documents/GitHub/finance-research-experiments/scripts/fetch_dukascopy_candles.py) over plain HTTP. Same source as the existing cache: on GBPUSD H1 1 Oct to 31 Dec 2021 every shared bar has identical OHLCV (max abs difference 0.0), after dropping Dukascopy's zero-volume closed-market candles, which the existing cache also omits. Files here are NEW; nothing in `multi-pair-trading-agent/data/parquet` was changed. UTC index named `time`; columns open, high, low, close, volume.

| File | Rows | First bar | Last bar | Check |
| --- | --- | --- | --- | --- |
| GBPUSD_H1_2022-01-01_2025-01-01.parquet | 18,713 | 2022-01-02 22:00 | 2024-12-31 21:00 | H1 resampled to H4 matches the existing GBPUSD H4 cache on 4,836 of 4,836 bars (close equal on 99.94%, high on 99.96%; mean abs close difference 3.7e-7); no duplicates; no zero-volume rows |
| USDCAD_H1_2015-01-01_2025-01-01.parquet | 62,346 | 2015-01-01 22:00 | 2024-12-31 21:00 | H1 to H4 matches the existing USDCAD H4 cache on 16,114 of 16,114 bars (close equal on 99.82%, high on 99.96%; mean abs close difference 2.8e-7); largest gap 73 hours (a weekend plus holiday) |
| EURUSD_H1_2026-06-10_2026-10-29.parquet | 1,944 | 2026-06-10 00:00 | 2026-09-30 23:00 | the refresh: bars after the last bar of the old cache (2026-06-12 02:00) overlap by a few days, so de-duplicate on `time` when joining; the feed had no bars after 30 Sep at fetch time |

M15 files (GBPUSD 2022 to 2024, USDCAD 2015 to 2024) are built from Dukascopy M1 daily files resampled to 15 minutes; they are fetched in the background and listed in `m15_fetch.log` when done.

## What was deliberately NOT fetched
- **Sealed span:** nothing for GBPUSD or USDCAD from 2025-01-01 onward (the script refuses it), and no EURUSD before 2026-06-10, so the E005 sealed span (EURUSD 2025-01-01 to 2026-06-09) and the GBPUSD and USDCAD 2025 onward windows are untouched and unseen by this task.
- Anything not needed by the S3 session-conditioning study: no new pairs, no tick data.

## Coverage after this addition
GBPUSD H1: 2015-01 to 2021-12 (old cache) plus 2022-01 to 2024-12 (new) = continuous to 2024-12-31; USDCAD H1: 2015-01 to 2024-12 (new, was absent); EURUSD H1: to 2026-06-12 (old) plus 2026-06-10 to 2026-09-30 (new). Bars are BID only: no ask, no spread series, so costs stay modelled.

## Ledger
`DATA_LEDGER.md` row status for the new slices: `pristine` (cached, no experiment has used them). Add to the ledger when a study first uses them.
