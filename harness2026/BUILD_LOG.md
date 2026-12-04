# BUILD_LOG: harness2026 (Claude Code, trading-ops side session, 19 Nov 2026)

Task: build the shared research harness every future strategy test must pass through. Demo and research only. `multi-pair-trading-agent` was only read (`git show`, `sed`); the VM, MT5 and live agents were not touched; nothing is committed. The author does not review: see `REVIEW_REQUEST.md`.

## Read first
`00_MASTER_PLAN.md`, `part3/KEEP_SCRAP_REBUILD.md`, `part3/V1_EVIDENCE.md` (opening), `part4/MASTER_ARCHITECTURE.md` (sections 2, 4, 6), `part2/INSTALL_LOG.md`, `reviews/2026-11-19_price_data_inventory.md`, `part1/EXNESS_INSTRUMENTS.md`, `multi-pair-trading-agent` `agent/detectors/zones.py` lines 256 to 330 and 544 to 626 at `main` HEAD `631016258a3c` (the file itself has no uncommitted change), and from the `product` branch `tests/test_causal_zones.py` and `reviews/audits/2026-08-04-prefix-parity/FINDINGS.md`.

## Timeline
1. Instrument spec, sizing, hours, swap (`instruments.py`), cost model, loader with seal guard, engine, strategies, gate. Smoke run on EURUSD D1: clean breakout passes (36 cuts), t+1 leak and whole-series z-score fail.
2. Ledger, controls, stats, report, pipeline. First end-to-end run (three pairs, D1, 30 control runs, 14 s). Milestone 1 sync row written.
3. Tests: 78 in six files. Milestone 2 sync row written.
4. Demo (`scripts/demo_pipeline.py`, 326 s): sections and numbers below. README written.

## Design decisions (and why)
- **Strategy factory takes the data.** `factory(data) -> Strategy`. A precomputing strategy (the v1 pattern) is rebuilt on each prefix, so the gate tests what it would have known. An incremental strategy ignores the argument.
- **Order-anchored cuts.** Random cuts missed a one-bar leak in a test (`test_leak_only_visible_at_anchored_cuts`); cuts at `j` and `j+1` for sampled orders at bar `j` make that deterministic. Default `n_anchored` 24 after the real-data zone run showed only 19 of 140 probes diverging at 10.
- **Levels are bid-chart levels; both sides trigger on the chart.** MT5 triggers short stops on the ask, which fires a spread earlier. I chose chart triggers so each round trip pays exactly one spread, and the identity `net = gross - spread - slippage + swap - commission` holds to 1e-9 per trade. This is a deliberate simplification (see "Known weaknesses").
- **R is anchored at the chart stop,** so a stop-out loses 1 R plus costs rather than the spread shrinking the stop. This matches how Part 3 reported "cost per R".
- **Controls cap every trade's holding period** at the real trade's, because pure-stop strategies otherwise produce monkey runs with a third of the trades (first draft: 114 trades per run against 310).
- **DSR scope is the study.** N counts every `trial` record of the study including gate failures; the run being evaluated is counted before it is written, so the DSR stored with the trial already includes it.

## Defects found by my own checks while building (fixed)
- The perturbed-future probe first rescaled the future by a random factor, which keeps every bar's sign, so a leak that reads only direction survived it. Replaced by a shuffle of the future's components (`test_perturb_mode_alone_catches_t_plus_1`).
- A zone-fixture test had an off-by-one (cut 248 instead of 249), so both visible sets were empty and the assertion compared nothing meaningful. Fixed; the v1 gate test now asserts `status == "fail"` so a vacuous result cannot satisfy it.
- A report test used `... or True`; replaced by real assertions.
- Date handling: pandas 3 keeps second, millisecond or microsecond units, so `astype("datetime64[s]")` on a tz-aware index fails. Fixed with `_epoch_seconds`.
- At 10 USD risk the daily breakout was refused on 303 of 328 entry orders in the first smoke run on EURUSD (2 x ATR is 100 to 150 pips; 0.01 lot at 140 pips already risks about 14 USD). The demo therefore uses 100 USD (1 per cent of a notional 10,000 USD account). That is the v1 minimum-lot problem reproduced.

## Demo results (all from `outputs/demo_pipeline.out`; placeholder costs; spans previously consumed by v1 studies, so no claim of evidence)
Data: EURUSD, GBPUSD, USDCAD from `multi-pair-trading-agent/data/parquet/` (read-only), clipped by the seal guard to before 2025-01-01.

| Item | Result |
| --- | --- |
| Whole-file load of EURUSD D1 | `SealedSpanError`, 497 sealed bars |
| Clean 20-day breakout, EURUSD D1 | **GATE PASS**, 65 cuts x 2 probes, 163 orders byte-identical |
| Leaky strategy reading bar t+1 | **GATE FAIL**, 50 of 140 probes diverge, first at cut 4 |
| Leaky whole-series z-score | **GATE FAIL**, 106 of 112 probes diverge |
| v1 zone detector (copied) on real EURUSD H4 2018 to 2024 | **GATE FAIL**, 19 of 140 probes diverge. 110 of 850 orders (12.9 per cent) were issued before the impulse candle had printed (Part 3's 39 per cent is for the real v1 tape and entry rule, not this simplified rule) |
| Causal rewrite of the detector | **GATE PASS**, 70 cuts x 2 probes, 917 orders |
| Pipeline: 20-day breakout, D1, three pairs, N = 6 | 310 trades; gross -0.116 R, net **-0.154 R** [-0.315, -0.052], t -2.17; hit rate 29.7 per cent against 36.7 per cent break-even net; 3 of 11 years positive; DSR 0.024; PBO 0.91 over 6 lookbacks; monkey -0.059 [-0.154, 0.059], coin flip -0.073 [-0.184, 0.027], shuffled -0.050 [-0.201, 0.127] |
| Pipeline: 120-bar breakout, H4, three pairs, N = 9 | 503 trades; net **-0.169 R** [-0.418, 0.048]; DSR 0.016; controls bracket zero |
| Leaky strategy through `run_study` | `CausalityError`; trial written as `gate_failed`; ledger chain verifies (10 trials) |

The harness says this trivial rule has no edge on these three pairs, before and after (placeholder) costs, and that the strategy sits at or below its controls. That is the intended behaviour, not a finding about trend-following.

## Known weaknesses (mine, for the reviewers)
1. Short-side trigger convention differs from MT5 (stops fire a spread earlier there); effect on stop-out probability not measured.
2. Swap for in-bar exits uses the bar close, which over-counts by up to a day on daily bars; swap is 0.027 R of the 0.038 R cost per trade in the D1 demo, so this matters.
3. Daily Sharpe uses calendar days with zeros, so its level depends on span; only the comparison across trials in one study is meaningful.
4. A study mixes timeframes: the H4 runs are deflated by the D1 trials too (conservative).
5. PBO over 3 or 6 configurations is a weak statistic; the demo shows the plumbing, not a measurement.
6. Gate power is probabilistic for rare leaks (formula in `causality.py`), and blind to leaks through globals (pinned by a test).
7. The ledger chain is tamper-evident, not tamper-proof. The seal guard is a library guard, not a filesystem guard.
8. Default specs, spread table, swap and hours are placeholders from public descriptions, not MT5 values.
9. `H4` file for EURUSD, GBPUSD and USDCAD starts 2014-01-01 (the cache holds a year before 2015); the demo uses it as is.

## Not done
Measured costs; MT5 `symbol_info` import; mark-to-market equity; multi-position and portfolio risk in the engine; pending limit orders; a filesystem or hook guard for sealed files; reading a pre-registration file inside `open_seal`; porting the product branch's `prefix_parity_audit.py` against the real agent alphas (it needs the agent package and was out of scope for a folder I may not edit).

## Files
Listed with hashes in `REVIEW_REQUEST.md`. Outputs: `outputs/demo_pipeline.out`, `report_*.json`, `trades_*.csv`, ledger `ledger/demo_ledger.jsonl` and its `demo_ledger_returns/` series.

---
# Revision 2 (20 Nov 2026): answering GPT-5.6 Sol's review
Started after `.agent-reviews/2026-11-19_harness2026.md` (verdict MIXED). The v0.1 demo outputs, ledger and docs are archived untouched in `outputs/archive_v0.1/` and `ledger/archive_v0.1/` (the reviewer re-derived their numbers). Progress is written here as each item lands.
- [ ] 1 short triggers on ask  - [ ] 2 gate power + adaptive samples  - [ ] 3 DSR groups  - [ ] 4 monkey horizon  - [ ] 5 shuffle block sensitivity  - [ ] 6 swap timing bound  - [ ] vectorbt cross-check  - [ ] data_trust / seal formats  - [ ] README wording  - [ ] demo re-run, hashes

## Revision 2 progress (20 Nov)
- Done: 1 short stops and targets now trigger on the ask (bid + spread), levels anchored to the quote the order fills at, spread charged once per round trip (22 engine tests incl. mirror-image and ask-trigger cases). 6 swap bound: every trade stores `swap_usd` (exit in bar assumed at close) and `swap_lo_usd` (at open).
- Done: 2 gate power: stated formula, adaptive anchored samples (default 5 per cent leak at 99 per cent = 90, exhaustive when fewer orders), fail-fast, power statement in every gate summary, 20 per cent leak caught on 5 seeds.
- Done: 3 DSR groups (timeframe, universe, span, return frequency, cost contract); programme-level DSR shown only as sensitivity. 4 monkey and coin-flip no longer read realised holding time; capped (pre-registered fixed horizon) and uncapped reported separately. 5 shuffled block lengths 1, 5, 20, volume moves with its bar.
- Pending: vectorbt and reference cross-check, data_trust.json and seal-format loaders, report line for swap bound, README wording, demo re-run, hashes.

## Revision 2 completed (20 Nov 2026; details in REVIEW_RESPONSE.md)
All six objections of the GPT-5.6 Sol review are answered there with what changed and what stays open. Additional items done: vectorbt and reference-scan cross-checks (`outputs/crosscheck_real.out`: 752 trades compared with vectorbt, max difference 6e-5 USD; 474 stop and target exits and 303 strategy exits agree with the reference scan; 0 mismatches), a measured gate power table (`outputs/gate_power.out`), `data_trust.json` guard (format assumed, file not yet present), tolerant sealed-span loader (union with default, several spans, `unseal_default`).

Defects found by my own checks this round:
- The first gate-power generator used a hash whose low digits made the leak rate zero for p = 0.01 (reported 0/20 for a strategy that had no leaks); replaced by a full 32-bit multiplicative hash, and the table now states the share of leaking orders by count.
- vectorbt cannot represent a trade that enters and exits on the same bar (the two orders cancel); those trades are excluded from the vectorbt comparison and counted, not hidden.
- With the new default the demo takes about 34 minutes (the gate runs about 750 prefix runs per instrument and trial); `target_leak_rate` can be relaxed for sweeps, but the demo uses the default.
- The report first labelled the group N as "this study"; it now prints the group, study and ledger counts separately.
- Uncapped monkey and coin-flip controls make far fewer trades than the strategy on pure-stop strategies (H4 monkey: 37 against 505 per run, mean +4.9 R from end-of-data marks); the report now flags such rows as not like for like.

Test count: 112 pytest tests (revision 2) (see REVIEW_REQUEST.md). Demo re-run with the final code: `outputs/demo_pipeline.out`; the first complete run is kept in `outputs/superseded_run1/` because its report labels differed.

## 20 Nov 2026 (Claude Code, trading-ops, NOT the harness author): trust loader adapted to data_trust.json schema_version 1
The harness author's session was stopped by a usage limit, so the parent made this minimal change (review it as a change by a different hand):
- `h2026/data.py`: new `TrustConfig._from_schema1` reads the manifest keyed by `path_rel` (resolved against `base_dir`), maps `caveat` to loader rules (`usable_from`, `usable_to` to `clip_to`, `clip_from`, the three `drop_*` flags), takes `seal.burnt_from`, records feed-mismatch and discontinuity notes in the reason, and refuses a newer `schema_version`. Before this change the real manifest parsed but its caveat rules were silently ignored (the manifest uses `caveat`, the loader read `loader_rules`) and entries had no path, so lookups fell back to basenames.
- `tests/test_trust_schema1.py`: 7 new tests against the real manifest (unique full-path keys, quarantined refused, unknown file refused, caveat parsed, burnt span, newer schema refused, SHA mismatch refused). Full suite: 127 passed.
- SHA-256: data.py 19325a858429b4eadb904c02eca7842b83569d85256f86266418cc454e7aeb6c ; test_trust_schema1.py 3be72bef573e2e0c1afbe23b1e6d1208290bb3a8d5e7a4cd90b16b218d301db3.
Open (still the author's): proposed_seals.json is not loaded by the guard; shuffled-bar null family hook; cost table from output/exness_spread_by_hour.csv.

## Revision 3 (20 Nov 2026): round 2 of the GPT-5.6 Sol review
Answers in `REVIEW_RESPONSE.md` (round 2 section). New since revision 2: schema v1 trust manifest by `path_rel` with caveat rules, discontinuities, feed-mismatch flag and CSV exports; burnt spans with `validation_only`; manifest and seal-file `seal` blocks enforced; cost fingerprint in the comparability group; family-null hooks with `sign_flip` and `vol_matched_shuffle`; Exness bar-spread table; order-bar wording. 144 tests (was 112). The demo re-run uses the real manifest, the Exness spread table and the sign-flip null; the earlier runs are in `outputs/superseded_run1/` and `outputs/superseded_run2_trust_unchecked/`.

Defects found by my own checks this round:
- A caveat rule on a bar after the data (a pre-cutoff hourly row, or `usable_to`) is dropped before the seal check, so a request for sealed bars can return fewer bars instead of raising when the caveat already removed them; the test now says so rather than expecting an error.
- The vol-matched null first appeared to fail its test because the synthetic series had constant volatility, so there was nothing to preserve; the test now uses calm and wild regimes and also shows that a plain shuffle loses them.
- With the real manifest in place the demo's first line is now a `BurntSpanError` (EURUSD burnt from 2025), not a `SealedSpanError`: stricter, and correct.

Parent-session change: the dead duplicate `TrustConfig._from_schema1` (its schema-1 parser) was removed after my `from_dict` was shown to cover schema version 1; `tests/test_trust_schema1.py` (7 tests against the real manifest) is kept and passes. Added `concat_bars` and `FeedMismatchError` (feed-mismatch files cannot be joined to another feed). The final demo: `outputs/demo_pipeline.out`, 1,654 s; numbers in `REVIEW_RESPONSE.md` ("Final demo numbers").

## Revision 3b (20 Nov 2026): burnt spans by symbol, forward span, fail-closed manifest
`BurntSpans` (`burnt_spans.json`), symbol-level burnt in the seal file and the manifest, automatic merge of `proposed_seals.json`, `fwd_from` enforcement (`ForwardSpanError`, `final_test`), strict manifest entries (`loadable` true and sha256 required), `run_study(..., final_test=, burnt=)`. Tests in `test_seal_ledger.py` (real files included). Defects found while building: a monotone synthetic ramp makes the breakout strategy issue no orders, so the gate correctly failed the first pipeline test as vacuous (replaced by a random walk); an edit that added fields to `BarData` landed on `TrustEntry` first (caught by reading the diff, fixed). The demo was not re-run: its data, costs and trades are unchanged (EURUSD, GBPUSD, USDCAD are burnt only from 2025 and the demo clips there); a one-trial smoke run on the real EURUSD daily file with the real manifest, seal and burnt files gave 107 trades, TRUSTED-WITH-CAVEAT, burnt_from 2025-01-01, last bar 2024-12-31, and refused the unclipped request with `BurntSpanError`.

## Revision 4 (20 Nov 2026): Sol round 3
See `REVIEW_RESPONSE.md` (round 4). Forward span enforced before caveat clipping (`clip_from` is the forward boundary), final-test loads forward bars and must touch them, fail-closed guard files and `unguarded()` for test-only overrides, `run_study` clip default False, manifest symbol and timeframe checks, timestamps-first reading with a row filter. Tests: the suite now runs inside `unguarded()` with a `guarded` fixture for the real behaviour. Defects found by my own checks: the first version kept the pipeline's own `seal = seal or SealConfig.load()`, which would itself have tripped the new override guard (removed); the missing-manifest test failed on `seals.json` first because `CONFIG_DIR` was patched (test fixed); an assertion in the no-silent-clip test was a tautology (replaced). The demo was re-run on the new code with every guard on and no override; earlier demo outputs are in `outputs/superseded_run3_pre_round3/`.
