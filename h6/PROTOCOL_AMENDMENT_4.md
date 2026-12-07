# H6 amendment 4 (4 Dec 2026, after Study B dev and sealed were run, before Study A or any conditional cut was run)

What has been seen at this point: Study B dev (2023-06-26 to 2025-12-31) and Study B sealed (2026) results for R1 to R4 on all four instruments, with actual Exness spreads. Study A (Dukascopy, 2015 to 2023-06-25) has NOT been run and no Dukascopy return has been computed.

Disclosures about Study B (these are facts about what happened, not edits):
- Exness M15 history is not continuous before April 2024 (only the 22:00-23:59 UTC hours exist from Jun 2023 to Mar 2024). The usable sessions are 437 of 625 in B-dev and 171 of 231 in B-sealed. So B-dev is in practice 2024-04 to 2025-12, and the "wide-spread era 2023H2-2024" label in the code really means Apr-Dec 2024. 2026 has gaps too (171 of 231 sessions).
- A bug in rule R3 was found after the first B-dev print: sessions with a missing signal were treated as flat (zero P&L) instead of missing, which diluted R3's pooled mean. It was fixed and a unit test added; R1, R2 and R4 were not affected. The numbers reported are from the fixed code.

Pre-declared before A is opened:

1. **Lead L1 (post-hoc, generated from Study B).** In B, R4 (follow the body of the session into the close) has a negative gross mean in both periods. The contrarian version (fade the sign of r_body in the last half hour) was not registered. It is tested as a lead only, on Study A's whole window 2015-01-01 to 2023-06-25 (a sample the lead did not come from), US500, one-sided, net at c1 and c2, with the registered statistics. It carries no weight in the verdict unless it also holds there with NW p <= 0.05. Because it was found by looking at 16 cells x 2 signs in B, a pass in A is a lead that still needs a forward test, not a finding.
2. **Descriptive conditional cuts in B** (the brief asked for volatility and news behaviour, and A may not finish). Definitions are those of PROTOCOL.md section 7, with RV computed on the 15-minute grid from O to C-30m. Pooled B-dev and B-sealed (US3 equal weight, R1, gross and net at actual spread). No gate, no test counts toward the verdict. Run once.
3. Two-sided t-statistics for R1 to R4 are reported next to the registered one-sided p so that a reader can see a reversal. The registered one-sided p alone decides the gates.

Nothing else is changed.
