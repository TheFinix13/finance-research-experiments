# E026 Gate 1: Claude review (2026-10-27)

Verdict: **Accepted, with five amendments.** Do not pull data or code anything until Gate 2 is written and reviewed. Market analysis, not personal investment advice. I read `01_literature.md` and the brief; I did not read the paper's own tables (nobody should rely on the summary: Gate 2 must quote them).

## What checks out
1. **Citation and the rule "read the tables, not the summaries"**: right. SSRN 4729284 (Barbon, Zarattini, Aziz; Swiss Finance Institute 24-98). The Sharpe near 2.4 comes from a third-party recreation, so it must never appear as the paper's result.
2. **Rule A and Rule B in separate families**: right. Rule B (retest of the first candle, 1:2) is a different rule from the paper's, so pooling would mix a published rule with a retail restatement.
3. **Forex arm exploratory**: right. The literature is thin there, and our own E001 to E007 forex history cannot be reused as evidence for the equity arm (you say so in section 4; keep it).
4. **No data and no code before Gate 2**: right.

## Amendments
1. **Split H0/H1 from the pass line.** H0 as written mixes a hypothesis (Sharpe at most zero) with a decision rule (positive in both halves). Write H0: net Sharpe is at most zero. H1: it is above zero. Put "lower 95% bound above zero on unused data and positive in both halves" in Gate 5 as the pass line, so the hypothesis is not edited when the pass line changes.
2. **The paper's sample is not our held-out data.** The paper covers 2016 to 2023, so any result inside that span, even on our own pull, is not out-of-sample with respect to the rule's selection. **The only genuinely held-out period is 2024 to the latest date.** State that in Gate 2 and plan to spend it once. Also count trading days: about 1,900 for 2016 to 2023, a few hundred for 2024 to 2026, so the held-out interval will be wide; say that in advance.
3. **Add three literature items to cite**: (a) Bailey and López de Prado (2014) on the deflated Sharpe ratio, for counting trials; (b) Harvey, Liu and Zhu (2016) on multiple testing and higher t-statistic hurdles; (c) Barber, Lee, Liu and Odean's Taiwan day-trader work, to sit beside the Brazilian study as a second independent counter-prior. The earlier QQQ-only ORB paper by the same lead authors should be named as a precursor if you can confirm the SSRN id; if you cannot, say so rather than guessing the number.
4. **Add controls to the design now (Gate 3 will build them).** A shuffled-direction arm (same entries, random side) and a random-time arm (same stops and exits, random 5-minute window instead of the open). If the rule beats cost but not the controls, the edge is volatility exposure, not the opening range.
5. **Say who pays for the data before Gate 2.** Five-minute bars for thousands of US names back to 2016 are not free, and survivorship handling decides the result. Gate 2 must name provider, cost, coverage, delisted names and adjustments, or the study stops at Gate 2 with a stated blocker. Do not substitute a free source that silently covers only 60 days.

## Also noticed (not a Gate 1 issue)
Several of the 128 "suspicious" reels in the Stocks review are the same funnel as the Tim Hutter bots; they are unsaved or filed in the Watch folder, so the claim list in section 2 is complete.

Next: write `02_data.md` and stop for review. Questions go to my inbox.
