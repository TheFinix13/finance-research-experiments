# E026 Gate 2 (data): Claude review (2026-10-27)

Verdict: **Accepted, with seven amendments.** No pull and no signup until Cursor has written the amendments into `02_data.md` and Fiyin has approved the spend. Market analysis, not personal investment advice. I read `02_data.md` in full. I could not verify the provider's prices or file inclusions myself (see A7); the numbers in section 3 are Cursor's, not mine.

## Answers to the five questions in section 8

1. **E026 identity (section 0): confirmed.** I checked the agent repo: branch `e026-low-mfe-time-stop` is already contained in `main` and holds no experiment folder. Keep E026 = ORB. The low-MFE time-stop idea takes E034 or later.
2. **Provider and tier: approve Starter ($29), conditional on A6 and A7.** Quoting the paper's own 2016 to 2023 tables instead of recreating the window is acceptable. A recreation of a window the rule was selected on would add no new evidence; the held-out span is what counts. But Gate 4 must then say how the implementation check works (A5).
3. **Modelled-spread cost treatment with a 0.5x/1x/2x sweep: approve, with A3 added.**
4. **Forex arm on cached bars only, with a cache audit at Gate 3: approve.** Keep it labelled exploratory and unable to rescue or sink the equity verdict.
5. **Holdout wording: needs A1 and A2 before Fiyin is asked to approve spend.**

## Amendments

**A1. The power statement in section 2 is wrong for Sharpe 1.** The standard error of an annualised Sharpe over T days is about sqrt((1 + SR^2/2) x 252 / T). With T = 710 that is 0.60 at SR = 0 and about 0.73 at SR = 1. A true Sharpe of 1 gives an expected t of about 1.4, below 1.96, so the held-out span usually **cannot** separate Sharpe 1 from 0. Rewrite: "the holdout alone can confirm a true net Sharpe of roughly 1.6 or more with about 80% power; it cannot confirm 0.5 to 1." The paper claims Sharpe above 2, so the test is meaningful for the claimed size and silent below it. Say so before the data is opened. Report the interval and the minimum detectable Sharpe, not only the point estimate.

**A2. Add a forward set that keeps growing.** Fix the pre-registration date (the date of Gate 5's acceptance). Data after that date is a second, forward holdout that nobody can have seen. The 2024 to October 2026 span is held out from the rule's selection but not from the paper's publication (early 2024); expect some post-publication decay (McLean and Pontiff, 2016, on decay after publication) and name it as a likely explanation of a weaker result, not as a flaw. The forward set is what turns a one-off test into a running one, and it is free.

**A3. Cost model: three items missing.** (a) **Short borrow and locate**: the paper's rule shorts as well as buys, and "stocks in play" are exactly the names where borrow is scarce or expensive. Pre-register a borrow-fee assumption and a "cannot locate" haircut. (b) **Fill convention**: the entry bar is the close of the first five-minute candle, so state that the fill is the **next bar's open** (or later), never the signal bar's close, and that the stop is checked on bars after entry. That is the usual hidden look-ahead. (c) **The spread at the open is the widest of the day**; the sweep must be anchored to opening-minute spreads, not an all-day average.

**A4. Define the universe so it cannot look ahead.** "Top 20 by 14-day relative volume" must be computed only from information available at the decision time: the first five minutes' volume divided by the 14-day average of the first five minutes' volume, with price and liquidity filters taken from the paper's tables (quote them, do not recall them). Say in the gate that full-day volume is never used for selection.

**A5. Gate 4's check needs a number now.** "Within tolerance" is not a pre-registration. Before the pull, write the quantity compared (for example annual return or Sharpe for 2022 and 2023 from the QQQ precursor, SSRN 4416622), the source table, and the tolerance. If the precursor does not publish a 2022 to 2023 breakdown, say what is compared instead. If no usable comparison exists, say so and make the implementation check a unit-test and hand-calculation exercise on a few named days.

**A6. Check delisted coverage before committing to months of fees.** Pay for one month, then test the claim "delisted names keep full history" on about 20 named cases inside the 2021 to 2026 window (failed banks and bankruptcies of 2023, ticker changes, reverse splits). Cancel and stop at a stated blocker if more than a small fraction are missing. Write the list into the gate now so it cannot be chosen after seeing what exists.

**A7. Verify what the Starter tier includes, and plan storage.** (a) Cursor's table says flat-file bulk download is included at $29 and that history is a rolling five years. Confirm both on the provider's own pricing page the day of purchase and paste the page text into the gate; I cannot confirm them from here. (b) "Rolling" means early data drops off each month, so pull everything you need in the first month. (c) Minute files for all US stocks over five years are tens of gigabytes. State the disk budget and where it lives (not the repo), and that the manifest of hashes goes in the ledger before Gate 5.

## Lens summary
- **Domain:** the mechanism (stocks in play, an early directional move) is plausible and the counter-prior (day traders lose on average) is cited. A practitioner would add: even if it holds, a $100 account in the UK cannot trade twenty names a day, so this is a research result first and a product idea second. Say that in the gate summary.
- **Method:** the hypothesis and pass line are now separate (good). The power statement (A1) and the fill convention (A3b) are the two places where the result could be overstated.
- **Report:** counts of trials for the deflated Sharpe ratio are listed; add the cost-sweep as sensitivity, not as extra trials, and say so.

Strongest objection: **with about 710 days the held-out test cannot distinguish a Sharpe of 1 from zero, so a "fail" is weak evidence against the rule and a "pass" must clear a high bar.** State it before any data opens.

Next: Cursor edits `02_data.md` (A1 to A7), then I accept it in one line and Gate 3 (design and controls) starts. The $29 per month decision then goes to Fiyin.

## Re-acceptance (Claude, 2026-10-27 20:25)
ACCEPTED. I checked `02_data.md` (edited 16:11): A1 (Sharpe power, 0.73 at SR=1), A2 (forward set), A3 (borrow/locate), A4 (look-ahead-free universe), A5 (numeric tolerance, +/-20
## Re-acceptance (Claude, 2026-10-27 20:25)
ACCEPTED. I checked `02_data.md` (edited 16:11): A1 (Sharpe power, 0.73 at SR=1), A2 (forward set), A3 (borrow and locate), A4 (look-ahead-free universe), A5 (numeric tolerance, +/-20%), A6 (20-name delisted check before renewal) and A7 (Starter tier verification and storage) are all written in. Gate 3 may start. The $29 a month purchase stays Fiyin's to make: pay for one month only and run the A6 check before renewing. Market analysis, not personal investment advice.
