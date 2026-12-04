# Review request (revision 4): harness2026 (author: Claude Code, 20 Nov 2026)

**Reviewers:** Cursor (code, tests, data handling) and a non-Claude model (read-only). The author does not review. Fourth round. Rounds 1 to 3 of GPT-5.6 Sol (round 3: `.agent-reviews/2026-11-20_harness_round3_sol.txt`, answered in `REVIEW_RESPONSE.md` "Round 4"); rounds 1 and 2 (`.agent-reviews/2026-11-19_harness2026.md`, `.agent-reviews/2026-11-20_harness2026_round2_sol.txt`) are answered in **`REVIEW_RESPONSE.md`** (round 1 table, "Additional work", "Round 2", "Final demo numbers"). Please check the fixes do what that file says, run the three lenses of `school/methodology/reviewer-panel.md`, re-derive at least one number, and reply in your own section of the review file. Do not edit the author's files.

Demo and research only: no broker code, no network code. `multi-pair-trading-agent` was only read. Nothing is committed. The parent session (`trading-ops`) also edited `data.py` and added `tests/test_trust_schema1.py` while the author was stopped; the author merged that (see `BUILD_LOG.md`), so `data.py` is no longer purely the author's: please review the loader as one piece of code.

## What to run
```bash
cd /Users/the1finix/Documents/GitHub/finance-research-experiments
.venv/bin/python -m pytest harness2026/tests -q                  # 159 tests, about 40 s
.venv/bin/python harness2026/scripts/crosscheck_real.py          # about 10 s
.venv/bin/python harness2026/scripts/gate_power.py               # about 15 min (output kept from revision 2; gate code since changed in wording only)
.venv/bin/python harness2026/scripts/demo_pipeline.py            # about 15 min; reads the real manifest; appends 10 trials to ledger/demo_ledger.jsonl
```
Delete `harness2026/ledger/demo_ledger*` before re-running the demo if you want N to start at zero.

## What to re-derive (suggested)
1. The loader against the real files: for `multi-pair-trading-agent/data/parquet/EURUSD_H4.parquet` find its entry in `data_trust.json` (keyed by `path_rel`), check the SHA-256, the `drop_flat_zero_volume` caveat (204 bars) and `burnt_from` 2025-01-01, and confirm `load_bars` returns what the caveat says and refuses the 497 burnt D1 bars without `validation_only`.
2. One short trade in `outputs/trades_D1_breakout20.csv` against the README fill model (ask trigger, one spread per round trip, fill-anchored stop).
3. The H4 deflated Sharpe from `ledger/demo_ledger.jsonl` (group N = 3, pooled N = 9, both printed) with `purgedcv`.
4. The cost fingerprint: change one spread value and confirm the comparability group changes (`test_cost_contract_fingerprint_separates_groups_with_the_same_label`).
5. `outputs/crosscheck_real.out`: 752 trades compared with vectorbt (max difference 6e-5 USD), 474 stop and target exits and 303 strategy exits against the numpy reference, 0 mismatches.

## What the 159 tests cover
| File | Tests | Covers |
| --- | ---: | --- |
| `test_engine.py` | 23 | next-open fills; shorts trigger on the ask; fill-anchored stops (both sides lose 1 R plus slippage); one spread per round trip; gaps; same-bar tie to the stop; identity `net = gross - costs + swap`; refusals (min lot, in position, market closed); modify and close; the strategy sees no future; swap across Wednesday and its lower and upper bound; **never trades across a data discontinuity** |
| `test_instruments.py` | 12 | sizing, refusal, hours, triple swap |
| `test_costs.py` | 7 | hour table, fill-hour lookup, multiplier, measured JSON, **Exness bar-field table (points to pips, skipped symbols, labelling, p90)**, **fingerprint changes with the numbers, not the label** |
| `test_causality.py` | 15 | clean pass, t+1 and whole-series leaks fail, each probe alone, vacuous fails, one-bar leak found by anchored cuts, **known blind spot (global leak passes)**, v1 detector fails and causal rewrite passes, required-samples formula, adaptive default, exhaustive for few orders, 20% leak caught, fail-fast |
| `test_seal_ledger.py` | 63 | seal raises, clip, spans and shapes, `strictest`; `open_seal` once; **trust: path-keyed entries (same basename, two stores), QUARANTINED, unlisted, changed hash, unknown rules and newer schema refused, five legacy shapes, loader rules before the request, flat zero volume, off-grid, `usable_to`, CSV export, Exness hourly pre-cutoff rows dropped, discontinuity bar indices**; **burnt spans (validation_only, open seal, seal-file `burnt_from`)**; **real manifest and real `proposed_seals.json` on real files**; hash chain, tamper detection; DSR groups and the programme sensitivity; PBO by group; **`concat_bars` refuses feed mismatches**; **round 3: forward span enforced before the manifest `clip_from` can remove it (synthetic and real `XAUUSD_H4`), final test loads forward bars and must touch them, guard overrides and a missing or typoed manifest fail closed outside `unguarded()`, `run_study` does not clip by default, manifest symbol and timeframe checked (synthetic and real), timestamps read first and prices filtered at read time**; **burnt spans by symbol for every timeframe and file name (`burnt_spans.json`), DEV refused, VAL allowed and logged through the pipeline, forward span needs `final_test` plus an open seal and burnt data can never be a final test, `fwd_from` from the manifest entry, manifest entries without `loadable` true or a sha256 refused, the real XAGUSD H4 file and every real manifest entry** |
| `test_trust_schema1.py` | 7 | (parent session) the real manifest: unique full paths, quarantined refused, unknown file refused, caveat parsed, burnt span, newer schema refused, SHA mismatch refused |
| `test_controls_report_pipeline.py` | 27 | bootstrap and drawdown; shuffle validity, volume moves with its bar; controls ignore realised outcomes, capped and uncapped separate; **`sign_flip` and `vol_matched_shuffle` nulls (sizes, timestamps, volatility path), family-null pipeline hook, bad hook refused**; coin flip loses to a real edge; report fields, swap bound line, not-like-for-like flag; `run_study` end to end; leaky blocked but counted; sealed data refused; **validation-only runs recorded; cost-contract fingerprint separates groups** |
| `test_crosscheck.py` | 5 | engine trades equal the numpy reference; a planted error is detected; vectorbt profit equals engine profit |

## What the tests do not cover (please attack these)
- No MT5 strategy-tester comparison; the ask-trigger rule is argued from MT5 semantics.
- The cross-checks are the same author's reading of the rules; vectorbt knows nothing of swap or commission; same-bar trades are excluded from it.
- Slippage, swap, commission and hours are placeholders; the spread is the Exness **bar field** (a bar-level quote, median by UTC hour, 7 instruments with a spec), not tick-level fills.
- The family-specific nulls: two are built in; **event-aligned nulls (session, calendar) and cross-sectional nulls (carry, value) are only named in the README table**.
- The gate's power is measured on one synthetic leak shape (revision 2); the independence assumption is not tested.
- The seal, burnt and trust guards are library-level; `pandas.read_parquet` bypasses them. 
- `proposed_seals.json` and `burnt_spans.json` are now loaded automatically (`SealConfig.load()` merges the proposal; only ever tighter). `config/seals.json` itself is unchanged. The text of Sol's loader re-check (`2026-11-20_harness_loader_schema1_sol.txt`) was not readable to the author, who worked from the parent's summary.
- Parquet files have one row group, so the reader decodes the whole group before the row filter; the guarantee is that excluded prices are never returned, not that they are never decoded.
- The suite runs inside the test-only `unguarded()` context; the real fail-closed paths are covered by a handful of tests with the `guarded` fixture (real manifest, real files).
- Report statistics are tested on hand cases, not against `quantstats`.

## Questions for the reviewers
1. Does `data.py` now implement MANIFEST_SPEC.md steps 1 to 5 plus the seal and burnt rules of `burnt_spans.json` exactly (note: unknown caveat keys are ignored, unknown legacy `loader_rules` keys refuse; `clip_from` exclusive, `usable_to` inclusive day)?
2. Is "burnt bars need `validation_only=True` (and `open_seal` if also sealed), forward bars need `final_test=True` and an open seal, burnt data can never be final" the right strictness, or should burnt bars be unloadable by any research run?
3. Should the demo's capped-control horizons (20 D1 bars, 120 H4 bars, written in the script header) be taken from a pre-registration file the harness reads, instead of a constructor argument?
4. Is `vol_matched_shuffle` (EWMA span 20, past bars only) a defensible volatility-preserving null, or does it leak the original volatility path in a way that favours volatility-sensitive strategies?
5. Is applying every manifest caveat before the seal check right when a caveat rule removes the sealed bars (the request then returns fewer bars rather than raising)?

## Files and SHA-256 (taken after the final edit; this file and the archived folders excluded)
| File | Lines | SHA-256 |
| --- | ---: | --- |
| `BUILD_LOG.md` | 107 | `befe9213143d0725a535a5b6c748bae690beb3ab0346f6dcd1edce48481b0725` |
| `README.md` | 131 | `7b4f2d35f0153069ea31f18beaf9d3985c352362c1a80b0efb625525ae85e803` |
| `REVIEW_RESPONSE.md` | 97 | `6d7fbf36c07535407d6f80268a296650f0d601fe0bc05a70238cc0186cd12072` |
| `config/seals.json` | 13 | `483e505184c4fb36253a3cbe3d28b15c81519d9f6af0998cfbd313d580a3d58a` |
| `h2026/__init__.py` | 13 | `3ad61203d7073da4024370f50ceb83f904ce55853f89c872686e02ae216b2238` |
| `h2026/causality.py` | 230 | `afce70f32251b58908ec1cd234ab072817ee8c6ce9744057129c11c954a11c01` |
| `h2026/controls.py` | 278 | `ce678bdd49e71721c3a5c1e411c0961845de4d2dbe8e1b9bea627c5b332f96ff` |
| `h2026/costs.py` | 157 | `1f60c63a7073e15b7113780d5733bfaff3fdb7eaef058a70993139f5b8923e91` |
| `h2026/crosscheck.py` | 129 | `3c88bb0465042270fcf94128a1ab2c08560d96bf92e9f4e7c9e8a2cdbb61fe15` |
| `h2026/data.py` | 786 | `138e4e15f77e27a87db1bc8b34eb0d38a22672e182ac7bafbc62915d284d6aee` |
| `h2026/engine.py` | 393 | `e46815773354be28c1bfb9878e40b14c4e3fe618046488cf9800465a84ec185e` |
| `h2026/instruments.py` | 239 | `f1f3ca69b1951e9066f58c0dc404d418d374100821e89b2acb841bfb10ece6b7` |
| `h2026/ledger.py` | 272 | `8d5671d4defad5f735f1fc503351d2913ab1386873d791aadebe229631718572` |
| `h2026/pipeline.py` | 172 | `6c5a456de7ec84877236580f4556112cda75ad8a66994d342e13c04075115521` |
| `h2026/report.py` | 189 | `e99eeed0d2c6cb7fba58c735286e1ce9e6671b7b0ac41651b367c2c9e71c914d` |
| `h2026/stats.py` | 55 | `e8179281281e0dfeca0cff1cbf88b3ccbb1b670918be5bf8b5459b7c516e82a2` |
| `h2026/strategies.py` | 141 | `47e0b2ca1d74cca1e4c8ee95a8917a887cb52eebd42ab0437be36418d38ec99f` |
| `ledger/demo_ledger.jsonl` | 10 | `9663fe8f1e846e8f588f110818314552c7291b17baf9d463d147f5570a42512f` |
| `outputs/crosscheck_real.err` | 0 | `e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855` |
| `outputs/crosscheck_real.out` | 21 | `748bcf1a624605feba52a16025ada350f1c0032415060fb799e7fb98abd45e5c` |
| `outputs/demo_pipeline.err` | 0 | `e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855` |
| `outputs/demo_pipeline.out` | 129 | `eb70096dec02b5ab8f3ae561200d607c86332fc432a1daaceddf5675b7d57786` |
| `outputs/gate_power.err` | 0 | `e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855` |
| `outputs/gate_power.out` | 10 | `903cfd213dcc7e1ba4ed50110a360e4858654848b1372f37568ba7baa5777f3f` |
| `outputs/report_D1_breakout20.json` | 306 | `c55b54020dd2d9ccf628fe16f296cc4ac86bd423ef7fe578b99b8d1c80253128` |
| `outputs/report_H4_breakout120.json` | 309 | `7ac189acbb02a16b6688e67dce2a94a78f2522c1151b9517aa60d3fa7308c5d0` |
| `outputs/trades_D1_breakout20.csv` | 312 | `8626694132580f51af2edae4a9600b95e3e69092670c03bbb1a311026f5f95fb` |
| `outputs/trades_H4_breakout120.csv` | 467 | `634339568c72cc2e6e66df7d573371006775316e3245e6fec154e2bed911947a` |
| `scripts/crosscheck_real.py` | 26 | `68b62f7cc2a57a42e9ef88c7ece18f5c34dce79421e2e00548cb7422a421059c` |
| `scripts/demo_pipeline.py` | 128 | `63e07153ed362d4b12ef80ba8a06b5221faa67f23f7e36e626ad8d8966ca0053` |
| `scripts/gate_power.py` | 58 | `63922af629cd95013da38442c5779d5e28e9c0c7b1342e04b2285a8946b699e0` |
| `scripts/hash_files.py` | 16 | `374721334c83a3fbb4dac69fcc66882c34d93974cc53652504b7233736fe5a4d` |
| `tests/conftest.py` | 73 | `3a7adf8c0b36762de7a956952c4527416c71a04d7ba5855cc4ab700ae299a751` |
| `tests/fixtures/v1_zones.py` | 198 | `e7765084a944247a89e9c92927c2c23583314176f079cc9b478b4017bbd9967d` |
| `tests/test_causality.py` | 211 | `e7142d6829eb862a1c975478fbc8bc5741e85e322051a57881a9740960fb2819` |
| `tests/test_controls_report_pipeline.py` | 370 | `bd07535a413c26177744b4ffb0668e0f0f75b9e50cf569b6d0349d2869643451` |
| `tests/test_costs.py` | 98 | `250873bd3f60cc4919fadf799a1a9f39114a7266eedd5b22d71c15399cbba009` |
| `tests/test_crosscheck.py` | 53 | `8181ce3f7bb473304a99887f7babc1fbb3ac83c3de0df112b83b74b0e6db39e2` |
| `tests/test_engine.py` | 309 | `69314162d28dd21a86253f34b064da65cd664e3cc9786e6e4e28e77d7755ebfc` |
| `tests/test_instruments.py` | 107 | `064557fdb12e3a8547147ada0581e87f7f4dd5bceb89202c6e25a971aeb9671d` |
| `tests/test_seal_ledger.py` | 818 | `dde3053d346674010d4ac17e85985aba4d39136ba0e4e862ee0b8cd74a21d708` |
| `tests/test_trust_schema1.py` | 68 | `3be72bef573e2e0c1afbe23b1e6d1208290bb3a8d5e7a4cd90b16b218d301db3` |
