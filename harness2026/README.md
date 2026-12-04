# harness2026: the shared research harness (revision 4, 20 Nov 2026)

Demo and research only. No broker code, no network code, no orders. Written after Part 3 of the overhaul found that v1's backtest edge was a look-ahead. Every future strategy test goes through `run_study`; there is no path from a strategy to a report that skips the causality gate. Revision 2 answered the first GPT-5.6 Sol review (`.agent-reviews/2026-11-19_harness2026.md`); revision 3 answers round 2 (`.agent-reviews/2026-11-20_harness2026_round2_sol.txt`: data trust, burnt spans, cost fingerprint, family nulls, Exness spread table). Earlier outputs are kept in `outputs/archive_v0.1/`, `outputs/superseded_run1/` and `outputs/superseded_run2_trust_unchecked/`.

```bash
cd /Users/the1finix/Documents/GitHub/finance-research-experiments
.venv/bin/python -m pytest harness2026/tests -q                  # about 1 minute
.venv/bin/python harness2026/scripts/demo_pipeline.py            # about 10 minutes, writes outputs/ and the demo ledger
.venv/bin/python harness2026/scripts/crosscheck_real.py          # vectorbt and reference-scan checks on real data
.venv/bin/python harness2026/scripts/gate_power.py               # measured detection rate of the gate
```

## What is tested, and what is only argued

| Claim | Status |
| --- | --- |
| Arithmetic identities: `net = gross - spread - slippage + swap - commission` per trade; lots rounded down; refusal below minimum lot; hand-worked fills for every exit type | **Tested** (unit tests) |
| Trade P&L equals what an independent backtester (vectorbt) computes at the same fills; stop and target rules equal a second, numpy-based reference | **Cross-checked** on 6 real series, 0 mismatches (`outputs/crosscheck_real.out`). Same author, same reading of the rules: catches slips, not a wrong rule |
| The gate fails known leaks and passes causal code | **Tested** on five examples and on a bank of leak rates (`outputs/gate_power.out`). Detection is probabilistic, see "The gate" |
| Fill rules match MT5 | **Argued, not validated.** Short triggers on the ask follow MT5; no broker tester run was compared |
| Spread | **Exness demo bar spread field** (median by UTC hour, H1 2021-07 to 2024-12) for 7 instruments with a spec; a bar-level quote, not tick-level fills. Other symbols use the placeholder profile |
| Slippage, swap, commission, hours | **Placeholders.** Replace from the measured demo log and MT5 `symbol_info` |
| Deflated Sharpe and PBO formulas | `purgedcv`, checked against Bailey and Lopez de Prado in Part 2a; the harness only supplies N and the Sharpe variance |

## What is in it

| File | Job |
| --- | --- |
| `h2026/engine.py` | Bar-by-bar engine. A strategy gets one closed bar and returns orders for the next open. |
| `h2026/instruments.py` | `InstrumentSpec` (pip, tick value, contract, lot step and minimum, swap, hours), `lots_for_risk`, eight placeholder specs. |
| `h2026/costs.py` | Spread by instrument and hour, slippage, commission; `from_exness_csv` seeds the spread from the Exness bar field, `from_json` loads a measured table; `fingerprint` hashes the numbers that price a trade. |
| `h2026/causality.py` | The prefix-parity gate with stated, adaptive power. |
| `h2026/ledger.py` | Append-only, hash-chained JSONL trial ledger; N; comparable-group deflated Sharpe; PBO; one-time `open_seal`. |
| `h2026/data.py`, `config/` | Parquet and Exness-CSV loader: trust manifest, caveat rules, burnt and sealed-span guards (`seals.json`). |
| `h2026/controls.py` | Monkey, coin-flip (capped and uncapped) and shuffled-bars controls. |
| `h2026/crosscheck.py` | vectorbt P&L check and the reference stop and target scan. |
| `h2026/report.py`, `h2026/stats.py`, `h2026/pipeline.py` | Report object, bootstrap, and `run_study`. |
| `tests/fixtures/v1_zones.py` | The v1 zone detector copied read-only (commit `631016258a3c`) and a causal rewrite. |

## Fill model (the contract the tests pin)

Bars are BID. The ask is bid plus spread; the spread comes from the cost table by the hour of the bar (daily bars use the mean of the 24 hourly values).

- **Levels are anchored to the quote the order fills at**, so the stop is exactly `stop_distance` from the fill before slippage, on both sides. Long: buys at the ask `A = open + spread`, stop `A - d`, target `A + td`; stop and target trigger on the **bid** (candle low and high). Short: sells at the bid `B = open`, stop `B + d`, target `B - td`; stop and target trigger on the **ask** (candle high plus spread, low plus spread). This is what MT5 does.
- **Slippage** is charged against the trade on market entries, stop exits and market exits. Targets are limit orders: none, and no price improvement beyond a gap through the level.
- **Inside a bar** (the entry bar included), in the trigger quote: open beyond the stop exits at the open (gap); open beyond the target exits at the open; if the bar can reach both the **stop wins**; otherwise exit at the level.
- **One spread per round trip**: longs pay it at entry, shorts at exit (their exit is a buy at the ask). It is inside the fill-anchored stop, so a stop-out loses 1 R plus slippage. Gross R on a stop-out is therefore 1 R less the spread, and costs show up as gross minus net, never as a hidden shift.
- **Swap** per rollover crossed (22:00 UTC placeholder, triple on Wednesday for forex, every night for crypto). An exit inside a bar has no known time: `swap_usd` assumes the bar close (the upper bound on the charge), `swap_lo_usd` the bar open (the lower bound). **Every report prints net R at both bounds**; conclusions must hold across them. In the revision 1 demo swap was 0.027 of 0.038 R per trade, so this matters on daily bars.
- **Sizing** at the fill: `lots = floor(risk_usd / (stop_distance x value per price unit))` to the lot step, refused and logged (`rejected_min_lot`) if the minimum lot costs more than the budget. Orders are also refused while a position is open or the market is closed.
- `modify` levels are absolute prices in the trigger quote (bid for a long, ask for a short). One position at a time per run; a multi-instrument study runs one engine per instrument and pools the trades.

## The gate

`prefix_parity(factory, data, spec)` runs the strategy on the full series and on cuts of it and demands that the orders issued up to each cut are byte-identical. Two probes per cut: the **prefix** (the strategy is rebuilt on `data[:k]`) and the **perturbed future** (rebuilt on a series whose bars from `k` on are replaced by a shuffle of their own components). Cuts are evenly spaced and **anchored on orders**: for a random sample of orders issued at bar `j`, cuts at `j` and `j+1`.

**It is a blocking gate, not a guarantee.** Suppose a fraction `p` of the **order bars** (distinct bars at which at least one order was issued; the sample is by bar, not by individual order) depend on the future and the anchored cuts are a random sample of them. Then `k` samples miss the leak with probability `(1-p)^k`, so detection at power `q` needs `k >= ln(1-q) / ln(1-p)`:

| Leak rate p (share of order bars) | anchored samples for 99% detection |
| ---: | ---: |
| 17.5% | 24 (the revision 1 default) |
| 13% | 34 |
| 5% | **90 (the default now)** |
| 1% | 459 |

The default is adaptive: `target_leak_rate=0.05`, `power=0.99`; if the strategy issues no more than that many orders, **every order is anchored**. Every gate result states its own power (`power_statement()`), and the report prints it. The formula assumes independence between orders, which leaks do not guarantee. `scripts/gate_power.py` measures the real detection rate on synthetic leaks (20 series per rate); the table is in `outputs/gate_power.out`. To detect rarer leaks raise `target_leak_rate` resolution (for example `0.01`) at proportional cost. The gate fails fast at the first divergence.

### What the gate cannot see
- **Leaks that do not go through the data the factory receives**: a strategy that reads the future through a global, a closure or a file passes (`test_known_gap_global_handle_leak_is_invisible` pins this). A code-review item.
- Leaks that only **add** an order the full run does not issue are probed by the uniform cuts only, not the anchored ones.
- It does not test survivorship, bad data, parameter selection on the test span, or costs.
- Strategies with hidden randomness must be seeded.

## Trial ledger and validation

Each `run_study` appends one `trial` record: strategy id, parameters (and a hash), instrument set, timeframe, per-file span, row count and SHA-256, trust status, whether sealed bars were touched, the gate result, headline statistics, a **comparability group** and a pointer to the stored daily R series. The count N is the number of trial records in the scope; a run that fails the gate still counts.

**Deflated Sharpe uses comparable trials only.** A group is (timeframe, instrument set, data span, return frequency, cost contract = cost source and kind, stress multiplier, spec sources, risk per trade and a **fingerprint of the actual spread table, slippage, commission and instrument spec numbers** (two runs with the same label but different numbers fall in different groups)). N and the variance of the Sharpe ratios come from the trials in the same group of the same study. The whole-study figure (all groups pooled) is printed beside it as a **sensitivity**, labelled as such, and never replaces it. With no earlier trial in the group the note says so and N is 1. PBO (`purgedcv`, CSCV) uses the same group. Reports print N for the group and for the study.

The hash chain (`prev_hash`, `hash`) makes edits and deletions detectable by `Ledger.verify()`; it does not stop someone rewriting the whole file.

## Sealed spans, burnt spans and data trust

`load_bars` is the only door to price files. In order: (1) **guard files and overrides**; (2) the **trust manifest** (path, hash, verdict, and that the entry's symbol and timeframe equal the arguments), which raises before any price is read; (3) the file's **timestamps only**; (4) time-based caveat rules and the request range; (5) the **guards, on the requested bars, before any caveat can clip them**: sealed, burnt and forward; (6) only then the prices of the surviving rows are read (parquet: a row filter on the time bounds; the reader decodes the row group, but filtered rows are never returned) and the price-based caveat rules (`drop_flat_zero_volume`, `drop_zero_volume`) are applied.

**Fail closed.** If `data_trust.json` or `burnt_spans.json` cannot be found, or `$H2026_DATA_TRUST` / `$H2026_BURNT_SPANS` names a file that does not exist, `load_bars` raises `GuardConfigError`; it never falls back to "unchecked". A custom seal, a custom or absent manifest (`trust=`), or absent burnt spans (`burnt=`) are **test-only overrides**: outside the context manager `h2026.data.unguarded()` they raise `GuardConfigError`, in `load_bars` and in `run_study` alike. The test suite runs inside `unguarded()` (synthetic files) and tests the real behaviour with the `guarded` fixture.

**No silent clipping.** A request that reaches a sealed, burnt or forward span raises unless the caller says what it wants: `clip_sealed=True` (an explicit request to drop those bars; `run_study` defaults to False, so a DEV run that touches them raises), `validation_only=True` (burnt bars) or `final_test=True` (forward bars). The data-quality caveats (`usable_from`, `usable_to`, `clip_to`, `drop_*`) are the only rules applied silently, because they remove bad data, not guarded data.

**Trust manifest.** The data-audit manifest `data_trust.json` (schema version 1, `MANIFEST_SPEC.md`) is read from `config/`, else the repository root, or `$H2026_DATA_TRUST`. Entries are keyed by `path_rel` under `base_dir` and matched by **resolved path**, never by basename (`EURUSD_H4.parquet` exists in three stores, two of them QUARANTINED). A file loads only if it is listed, its `symbol` and `timeframe` match the call, `loadable` is true, the verdict is TRUSTED or TRUSTED-WITH-CAVEAT, and its SHA-256 equals the audited one. A `schema_version` above 1 is refused; unknown fields are ignored (spec rule 5); an unknown rule in the legacy `loader_rules` key fails closed. If no manifest exists, spans say `trust: unchecked` and reports print `DATA TRUST UNCHECKED`. Exness CSV exports load too (`time_server_raw` index, `tick_volume` as volume).

**Caveat rules** (applied to every file that has them): `usable_from`, `usable_to` (inclusive day), `clip_from` (exclusive, the forward span 2026-08-04), `drop_flat_zero_volume`, `drop_zero_volume`, `drop_off_grid`. The Exness hourly exports therefore lose their pre-2021-07-19 rows (daily bars stored as hourly), tested on the real file. `known_discontinuities` (split-sized jumps in stock CSVs) become `BarData.discontinuity_bars`: **the engine closes any open position at the open of that bar, refuses entries on it, and tells the strategy only when it arrives** (`ctx.last_gap_index`). `feed_mismatch_with_dukascopy` is carried to the report ("do not combine with the Dukascopy file of the same symbol"). TRUSTED-WITH-CAVEAT files print a caveat note (Dukascopy BID candles, personal research only).

**Seals.** `config/seals.json` lists sealed spans per file; the default is 2025-01-01 onward, and the manifest's per-file `seal.sealed_from` is added to it. A file's sealed set is the union of all of them, so a listing can only make a file stricter; `unseal_default: true` is the one explicit loosening. The seal file may be a date string, one span, several spans or a list of records, keyed by basename or `files_by_path`; the data-audit session's `proposed_seals.json` is merged in automatically by `SealConfig.load()` (tested against the real file). 

`load_bars` raises `SealedSpanError` if the request contains a sealed bar unless `clip_sealed=True` (drops sealed and burnt bars before anything is returned) or the ledger holds an `open_seal(study_id, files=[...], reason=...)`, once per study.

**Burnt spans** are validation-only. `burnt_from` is taken from every source at once and the earliest wins: the manifest entry's `seal.burnt_from`, the seal file (`proposed_seals.json`, merged automatically), and **`burnt_spans.json`**, the one file that says which symbols are burnt (EURUSD, GBPUSD, USDCAD, AUDUSD, NZDUSD, USDCHF from 2025-01-01; XAGUSD and USDJPY from 2023-01-01). A symbol's `burnt_from` applies to **every timeframe, file and feed of that symbol**, whatever the file is called, because the loader keys it on the `symbol` argument as well as on the file. A DEV request that touches a burnt span raises `BurntSpanError`, even if a seal has been opened; `validation_only=True` allows it (burnt bars inside the seal still need the `open_seal`); `clip_sealed=True` drops the burnt tail. The span record, the ledger trial (`validation_only`, `touched_burnt`) and the report say so: **such a run can inform a design but never serve as the final test**, and `final_test=True` on burnt data is refused outright.

**Forward final-test span** (`fwd_from`, 2026-08-04): the earliest of the manifest entry's `seal.fwd_from`, **its caveat `clip_from`** (the same boundary, which is therefore enforced here and not applied as a silent clip), and the seal file's per-file and top-level `forward_final_test_from`. A normal request that reaches it raises `ForwardSpanError`, even with the seal open; `clip_sealed=True` drops those bars; only `final_test=True` with an open seal loads them. `final_test=True` also refuses burnt data and refuses a request containing no forward bar ("nothing to test"), and `run_study` raises if a final test touched none, so a run cannot be labelled a final test without having touched the forward span. The ledger trial carries `final_test` and `touched_forward` (computed from the bars actually returned).

`SealConfig.load()` merges `config/seals.json` with the repository's `proposed_seals.json` automatically (`include_proposed=False` for the file alone); the merge can only add sealed, burnt and forward spans.

**Fail closed.** For a schema-versioned manifest an entry needs `loadable: true` **and** an audited `sha256`; either missing refuses the file. Older, unversioned shapes (used in tests) stay permissive.

The guards protect the harness, not the disk: `pandas.read_parquet` on the file bypasses all of them.

## Controls

Each returns the mean net R over runs, a 2.5 to 97.5 per cent interval of the run means, the strategy's own mean and `p_ge`.

- **Monkey** and **coin flip** reuse only the stop and target distances of the real trades (fixed when the trade is entered). They do **not** copy the real holding times, which are an outcome of the strategy's own exit rule. Two variants are reported separately: **uncapped** (exits by stop, target and the end of data only; trade counts can fall short for pure-stop strategies and are printed) and **capped** at a fixed maximum horizon that must be written in the pre-registration before the run (`control_horizon_bars`; not run when none is given). A test shows that changing every realised outcome leaves the controls untouched.
- **Shuffled bars** rebuild the price path from shuffled (gap, range, return) components, timestamps kept, volume moved with its bar, at block lengths 1, 5 and 20. **It is a null for one question only:** "does the rule need any serial dependence at all?" It is not a universal null.
- **Family-specific nulls** (`family_nulls={"name": hook}` or the built-in names): a hook is `(BarData, rng) -> BarData` with the same length and timestamps; the strategy is run on surrogate series and reported as `null[name]`. Built in: `sign_flip` (random blocks of bars flipped in direction, sizes and volatility clustering kept) and `vol_matched_shuffle` (volatility-standardised components shuffled, the original volatility path restored). Choose per family in the pre-registration:

| Strategy family | Plain shuffle (block 1) | Block shuffle (5, 20) | `sign_flip` | `vol_matched_shuffle` | Notes |
| --- | --- | --- | --- | --- | --- |
| Trend, momentum, breakout | valid, harsh (kills clustering too) | valid | **best null** | valid | read all three |
| Mean reversion | valid | valid | **not valid** (destroys signed reversals) | valid | keep the real volatility |
| Volatility timing, risk scaling | **not valid** (destroys the regimes) | weak | valid | **best null** | |
| Session, calendar, event-time rules | **not valid** (timestamps no longer match the behaviour) | **not valid** | **not valid** | **not valid** | need event-aligned permutation nulls (hook) |
| Cost-sensitive short-horizon rules | spread stays tied to the clock while volatility moves: biased | same | valid | **best null** (keeps volatility and clock aligned) | |
| Carry, value, any rule keyed to the sign or level of price | not valid | not valid | not valid | not valid | need a cross-sectional null (hook) |


## Report

Trades; gross and net mean R with 95 per cent moving-block bootstrap intervals (block 10 trades; the pre-registration should set it by holding period); sd and t; hit rate; break-even win rate gross and net; average win and loss; profit factor; closed-trade drawdown; years positive; cost per trade in R by component; the swap timing bound; refusals; deflated Sharpe (comparable group) with the programme sensitivity; PBO; the gate summary with its power; cost-table source; data spans, hashes and trust; N.

## Placeholders to replace and what is not built
1. Costs: spread by hour, slippage, swap, commission, hours and the 22:00 UTC rollover (no daylight saving). 2. Account currency is USD; non-USD-quote cross pairs use a fixed conversion.
Not built: tick or M1 intrabar paths (a same-bar tie always goes to the stop); portfolio-level risk and multiple positions; pending limit and stop entries; mark-to-market equity (drawdown is on closed trades); a filesystem or hook guard for sealed and untrusted files; `open_seal` does not read the pre-registration it cites.
