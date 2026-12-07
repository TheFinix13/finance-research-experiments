# H6 amendment 5 (4 Dec 2026, before any Dukascopy return is computed)

The Dukascopy fetch for Study A was throttled to about 50 files per 25-minute window after the third rate-limit block, so the screen window of amendment 3 (2015-01-01 to 2019-12-31) cannot reach the 95% coverage rule. Study A as registered is therefore **data-blocked** and no G1 to G5 gate is claimed for it.

What is on disk is one contiguous block of US500 M1 days, 2015-01-01 to 2018-08-13, fetched in date order and chosen by nothing but the order in which the files arrived. This amendment fixes how that block is used, before it is opened:

- Window "partial": 2015-01-01 to 2018-08-13, US500 only, R1 to R4, costs c0, c1, c2 as registered. No parameter is changed.
- It is descriptive. The registered one-sided Newey-West p and the BH q (family of 4 rules, since one instrument) are shown, but the verdict for H6 rests on Study B, which has real Exness spreads and a sealed 2026 sample.
- Lead L1 (amendment 4) is tested here once: contrarian R4, net at c1 and c2.
- Volatility terciles and news-day cuts are computed once, on gross bp, as registered in PROTOCOL.md section 7. The tercile needs 120 prior sessions, so the first half-year has no tercile.
- Expanding R5 diagnostic is run with the first test year 2017.
- One run. If the code fails it is fixed and rerun, and the failure is disclosed.
