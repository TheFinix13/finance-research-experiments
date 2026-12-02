# E034 report — news moves EURUSD hard, and the first move says nothing about the next

Stage 1 ran on 2 Dec 2026 against the locked protocol (pre-registered at `2a1ea03`, run the same day).
Verdict: **`characterised`**. H1 and H2 survive with very large effects; H3 fails everywhere, so
**E035 does not open** under section 6. All 349 events were usable: none failed data coverage and
none was control-starved (248 events got the full 20 matched controls; the minimum was 12).

## 1. The violence is real and large (H1, H2)

Realised volatility in the 30 minutes after a release is **25.5 times** the matched-control baseline
(bootstrap 95% CI 22.0 to 29.5; median ratio 13.2; n=349). The bar range is 4.1 times baseline
(CI 3.9 to 4.4) and 4-sigma jump bars are 10.7 times more frequent (CI 9.6 to 11.9). All pass
Benjamini-Hochberg at 0.10 within the five-primary family.

The excursion table — the number this study was run to bank — says what a stop faces inside the
window. Within 30 minutes of a release, measured from the release-bar open (downside direction;
the upside table in `results.json` is close to symmetric):

| Stop | Event windows hit | Control windows hit | Ratio |
| --- | --- | --- | --- |
| 10 pips | 62.5% | 26.5% | 2.4x |
| 15 pips | 52.1% | 13.9% | 3.8x |
| 20 pips | 46.7% | 7.1% | 6.6x |
| 30 pips | 29.2% | 2.6% | 11.1x |
| 45 pips | 20.1% | 0.8% | 26.1x |
| 60 pips | 11.5% | 0.3% | 44.0x |

Every stop in the grid, both directions, passes BH with ratio above 1 (H2 holds in full). A
30-pip stop — the middle of the deployed fade cell's observed SL distribution — is hit in 29 per
cent of event windows against 2.6 per cent of matched controls. This is the input a future
size-down design needs, and that design requires its own pre-registration before it touches
anything.

Per event type, the RV ratio is 25.2 (NFP, n=131), 15.2 (CPI, n=131) and 41.4 (FOMC, n=87).
Per year it ranges 10.9 to 42.4 and never approaches 1 — the effect is stable across all eleven
years, strongest in 2024-2025.

## 2. The first move carries no information (H3 — the gate)

The Spearman correlation between the first 5-minute return and the following 25 minutes is
+0.041 pooled (CI -0.073 to +0.155, p=0.48); to 60 minutes it is +0.030 (CI spans zero). Per
event type, all six combinations (three types, two horizons) have CIs spanning zero and none
passes BH: NFP -0.085/-0.136, CPI +0.108/+0.126, FOMC +0.157/+0.155. The signs do not even
agree across types.

So the protocol's own warning in section 6 is the result: the move is large and unpredictable —
a reason to size down, not to trade. Section 7's gate condition fails and **the E035 tradability
study stays closed**. Because E034 was a declared look at EURUSD M5 2015-2025, that population
is also burnt as a confirm set for any future news design (data-ledger row of 2026-12-02).

## 3. Placebo and limits

The pre-window placebo ([-60, -5] RV ratio) is 1.29 (CI 1.06 to 1.59, median 0.84). It is
statistically above 1 but 20 times smaller than the post-release effect, consistent with mild
pre-positioning in the hour before scheduled releases rather than contaminated controls; the
median below 1 says the typical pre-window is quiet. Recorded, not explained away.

The cached parquet is OHLCV with no spread or tick data (section 5), so every number here is an
upper bound on tradability: retail spreads widen severalfold around these releases and nothing
in this study measures that. No statement of exploitability is made, by construction.

## 4. Implementation notes (data handling, disclosed per protocol)

Windows take M5 bars by open time in [t0+a, t0+b); the release bar must exist and [0,+30) must
be complete; the pre-window needs 9 of 11 bars, [0,+60) 10 of 12, [0,+240) 38 of 48. RV chains
log returns from the window's first open through its closes. Controls were selected
deterministically (nearest week offset first, earlier on ties, first 20 usable). Bootstrap:
5,000 resamples of events, seed 42; one-sided add-one p for ratios, two-sided for correlations.
The five-primary BH used, for the excursion metric, the smallest p across its own
separately-BH'd stop grid; the index-unit fix (the parquet stores milliseconds) is in
`analysis.py` and changed no metric. One event can list up to 21 found control candidates in the
diagnostics because both week signs are tested before the count check; measurement always used
the first 20.

## 5. What happens downstream

- The excursion table is banked for a future size-down card (its own pre-registration).
- E035 stays closed; the news thread continues only if a different, pre-registered estimand or
  population is brought (not EURUSD M5 as confirm).
- For the v2 programme (product repo `docs/v2-revival/10_ROUND2_BENCH.md`): the round-2 news
  lane is now answered at this resolution — violence without persistence. The bench moves to its
  next candidates (carry family gates, realised-cost re-costing).
