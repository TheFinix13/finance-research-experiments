# H6 pre-registration: last-30-minute index momentum (written 4 Dec 2026, before any return was computed)

Status when written: Dukascopy M1 fetch in progress, nothing analysed. Only data-plumbing checks (session alignment, file counts, spreads) were looked at. No signal, return or P&L number has been computed for any instrument.
Lab discipline: `PROTOCOL_DISCIPLINE.md` (screen, confirm, sealed once, BH-FDR, costs at 1x and 2x, no edits after seeing results).

## 1. Hypothesis (from Gao, Han, Li, Zhou 2018, JFE)

Return in the first 30 minutes of the session (measured from the previous session close) and the return in the 30 minutes before the last half hour both predict the return in the last 30 minutes, same sign.
H6 as stated in `market-regimes-and-new-edges.md`: the effect survives spread and slippage on index CFDs and is stronger on high-volatility and macro-news days.

## 2. Instruments, data, sessions

| Name here | Dukascopy feed (BID, M1) | Local cash session (exchange calendar, DST-aware) | Exchange calendar |
|---|---|---|---|
| US500 | USA500IDXUSD | 09:30-16:00 America/New_York | XNYS |
| USTEC | USATECHIDXUSD | 09:30-16:00 America/New_York | XNYS |
| US30 | USA30IDXUSD | 09:30-16:00 America/New_York | XNYS |
| DE40 | DEUIDXEUR | 09:00-17:30 Europe/Berlin | XETR |

- Dukascopy file timestamps are UTC. Every anchor time is built per date from the exchange calendar's own open and close (`exchange_calendars` 4.x, converted to UTC), so DST and the US/EU DST mismatch weeks are handled by the calendar, not by a fixed UTC offset.
- Only full sessions are used. Holidays and early closes (US 13:00 closes, Xetra 24 and 31 December closures) are excluded by the calendar.
- Price at time T = close of the latest M1 bar stamped before T, if that bar is within 5 minutes of T; otherwise the day is dropped for that signal. This is the last known BID at T and uses no data from T or later.
- Window: sessions from 2015-01-01 to 2026-12-03 inclusive.
- "SPX" in the brief is US500. NAS100 is USTEC. Other indices (UK100, JP225) are not tested. Not testing them is a scope decision, not a result.
- Exness side: MT5 M1 bars with the broker `spread` field for US500m, USTECm, US30m, DE30m from terminal `MT5-EXPLORE` (demo, server Exness-MT5Trial10), read-only export on 4 Dec 2026. Depth is about 6 months (from 2 Jun 2026). It is used for costs and for a price cross-check only, never for the signal sample.

## 3. Definitions (all frozen)

For each market and each included session d, with session open O, close C (UTC times from the calendar), previous included-or-excluded session close C_prev (calendar's previous session close):

- r_first = ln P(O+30m) / P(C_prev)  (Gao's "first half hour", includes the overnight gap)
- r_pre   = ln P(C-30m) / P(C-60m)   (the half hour before the last)
- r_body  = ln P(C-30m) / P(O+30m)   (the body of the session, from the end of the first half hour to the start of the last)
- r_last  = ln P(C) / P(C-30m)       (target)

Rules (long or short from C-30m to C; one trade per day, unit notional, flat if the signal is exactly zero):

| Rule | Direction |
|---|---|
| R1 (literature rule) | sign(r_first) |
| R2 | sign(r_pre) |
| R3 | sign(r_first) when sign(r_first) = sign(r_pre), else flat |
| R4 (the brief's "midday" idea) | sign(r_body) |

Trade P&L in basis points of notional: gross = direction x r_last x 10^4. Net = gross minus cost c.
There is no overnight holding, so no swap. No stop is used.

Free parameters: none. Window lengths come from the paper, direction is the sign, entry and exit are fixed at C-30m and C. There is nothing to tune on any split.

## 4. Costs (frozen before returns are computed)

- Cost is one round-trip spread per trade (the BID series means a long pays the ask at entry, a short pays the ask at exit; either way one spread).
- c1 = per instrument, the median across the MT5 M1 sessions available (2 Jun to 3 Dec 2026) of the mean of the spread at the entry minute (C-30m) and at the exit minute (C-1m), in points, divided by the BID price at that minute, times 10^4. Held constant in basis points for all years.
- c2 = 2 x c1 (stress: wider spread plus slippage).
- c0 = 0 (gross).
- Also reported: break-even cost per instrument and split (the cost in basis points at which mean net = 0), so any other spread or account type can be compared directly.
- Not modelled: requotes, price improvement or worsening, commission (Exness Standard has none; Raw/Zero accounts trade a lower spread plus commission, not tested), CFD financing (zero for 30 minutes intraday).

## 5. Splits and tests

| Split | Period | Use |
|---|---|---|
| Screen | 2015-01-01 to 2021-12-31 | First look. Gate G1. BH-FDR family lives here. |
| Confirm | 2022-01-01 to 2024-12-31 | Frozen rules, no change. Gates G2, G3. |
| Sealed | 2025-01-01 to 2026-12-03 | Opened once, after screen and confirm are written to file. Gate G5. |

Walk-forward folds (frozen rules, so the fold is a stability check, not a refit): five two-year folds 2015-16, 2017-18, 2019-20, 2021-22, 2023-24, then 2025 and 2026 reported as separate sealed years.
R5 (diagnostic, not a gate): Gao's regression r_last on r_first and r_pre, refit by expanding window each 1 January on all earlier data from 2015, trade the sign of the forecast. Reported as out-of-sample R-squared against the expanding historical mean (Campbell-Thompson). Test years 2018 to 2026.

Statistics: one-sided test of mean net > 0. p from a Newey-West t-statistic with 5 lags on the daily series. Stationary block bootstrap (mean block 10 sessions, 10,000 draws, fixed seed 20261204) for confidence intervals on the primary only.

### Primary hypothesis (one test)

Equal-weight average of the three US indices' daily net return under R1 (call it US3-R1). All gates below apply to it. It is the only result that can carry the headline.

### Exploratory family

16 tests (4 instruments x R1-R4) on the screen at c1, BH-FDR at q = 0.05 across all 16. A cell is called "alive" only if it also passes G2 and G3 on Confirm. The primary is not counted a second time in this family. Anything alive in the family but not the primary is reported as a lead, not a result, and must still pass G5.

## 6. Gates for the primary (US3-R1)

| Gate | Condition | Where |
|---|---|---|
| G1 | mean net at c1 > 0, one-sided NW p <= 0.05 | Screen |
| G2 | mean net at c1 > 0, one-sided NW p <= 0.05 | Confirm |
| G3 | mean net at c2 >= 0 | Confirm (also reported on Screen) |
| G4 | at least 4 of 5 two-year folds have mean net at c1 > 0 | 2015-2024 |
| G5 | mean net at c1 > 0 and one-sided NW p <= 0.10 | Sealed |

Verdict: survives = G1 to G5 all pass. Marginal = G1 and G2 pass but G3, G4 or G5 fails. Dead = G1 or G2 fails.
If G1 fails, Confirm and Sealed are still computed and reported for transparency, but the verdict stays dead and they cannot rescue it.

Tradeable on Exness-style CFDs (separate from "survives"): break-even cost on Screen and Confirm at least 2 x c1, and the net Sharpe of the combined sealed-plus-confirm period positive. Failing the first condition means any realistic spread move erases it.

## 7. Conditional tests (pre-registered, not tuned)

Both are descriptive contrasts on the primary's daily gross return (basis points), one-sided, reported per split. They cannot create a new strategy unless the rule in the last row is met.

| Question | Definition (causal at entry) | Test |
|---|---|---|
| High volatility | RV = square root of the sum of squared 5-minute log returns from O to C-30m. Percentile rank of today's RV within the previous 250 included sessions of that instrument (needs at least 120 prior). Top tercile (rank above 2/3) = high, bottom tercile = low. The brief names VIX terciles; VIX is not in the offline data, so realised vol is the proxy. | mean gross, high minus low, Welch t |
| Macro-news day | Session date is an NFP release date, a CPI release date, or an FOMC statement date (calendars in `data/calendars*`, status released or held only). NFP and CPI print at 08:30 ET, FOMC at 14:00 ET. | mean gross, news minus other, Welch t |
| Conditional variant allowed | An unconditional fail may be reported as "works only on X" only if the conditional subset has positive mean net at c1 with NW p <= 0.05 on Screen AND Confirm AND positive mean net on Sealed. Two conditions are tried, so Bonferroni 0.025 applies on Screen and Confirm. | |

## 8. Data checks (pre-return, may not change any of the above)

1. Alignment: median absolute M1 return and tick volume by exchange-local minute of day, split into the two DST regimes, must peak at the local open (09:30 ET or 09:00 CET) in both. If not, timestamps are wrong and the study stops.
2. Dukascopy versus Exness: on the 2026-06-02 onward overlap, the correlation of 30-minute returns by bar and the median absolute close difference in basis points. Reported, not gated.
3. Futures roll: sensitivity run excluding roll weeks (Thursday before the third Friday of March, June, September and December through the following Monday). A second sensitivity replaces r_first with ln P(O+30m)/P(O) (no overnight). Both are reported next to R1. A material difference is stated, not tuned.
4. Missing minutes: number of days dropped per instrument and reason.

## 9. What this test cannot say

- Dukascopy index CFD feeds are not Exness feeds (the lab's own cross-check flags index feed mismatches). The signal sample is Dukascopy; only costs are from Exness.
- Exness M1 history is only about 6 months, so the cost model is a constant in basis points, not a time series. Spreads in 2015 to 2022 could have been higher or lower.
- Realised volatility replaces VIX.
- Four instruments, one family, so the multiplicity is small but not zero. Rules R1 to R4 are four related ways to say one idea.
- Results describe 2015 to 2026. The paper's own sample (1993 to 2013) is excluded, which makes this a post-publication test.
