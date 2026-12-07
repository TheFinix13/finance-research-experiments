# H6 amendment 1 (4 Dec 2026, before any return, signal or P&L was computed)

Reason: cost data inspected after PROTOCOL.md was frozen (sha256 in `PROTOCOL.sha256`) showed that Exness index spreads are not constant across time. The registered c1 comes from the last six months of M1 data, of which Oct-Dec 2026 is the tightest period on record in the lab's exports.

Median entry-hour spread in basis points, Exness H1 export (Squad terminal), by era (`out/data_checks.json`):

| Instrument | Jul 2023 - Dec 2024 | 2025 | Jan-May 2026 | c1 as registered (Jun-Dec 2026 M1) |
|---|---|---|---|---|
| US500 | 3.08 | 0.91 | 0.94 | 0.56 |
| USTEC | 2.79 | 0.82 | 0.78 | 0.43 |
| US30 | 1.88 | 0.56 | 0.40 | 0.20 |
| DE40 | 2.99 | 3.01 | 0.65 | 0.28 |

Changes (reporting only; no gate, test, rule or split changes):
1. Two extra cost scenarios are reported next to c0, c1, c2: c_mid = the 2025 column above (a typical recent year), c_wide = the Jul 2023 - Dec 2024 column (the widest era on record). Cost is still a constant in basis points per instrument per trade.
2. Gates G1 to G5 are unchanged and use c1 and c2 exactly as registered. The tradeability judgement is now stated at c1, c_mid and c_wide, not at c1 alone, because c1 is the best case.
3. The price used for spread-to-basis-point conversion in c_mid and c_wide is the H1 bar open at the entry hour.

Nothing else is amended. Splits, rules, definitions, statistics and the primary hypothesis stay as registered.
