# V3 strategy factory

A framework that sits on top of the lab. It takes a rule the lab has already pre-registered, runs it
in shadow on new bars, counts every look in one multiple-testing family, tests it against random
entries, kills it on pre-declared rules, and hands survivors to V1 or V2 as a package. It trades
nothing. There is no model call, no network call and no broker call anywhere in the package.

Design note: `docs/v3-strategy-factory.md` in the project store.

## Flow

1. `intake`: check the spec against the lab (pre-registration hash, E-number, freeze time before the
   shadow start, rule code hash, cost fingerprint, earlier looks declared, power). A rejected spec is
   logged and costs no test.
2. `admit`: the lab causality gate (`prefix_parity`) on history, and the cost contract check.
3. `run`: replay the frozen rule on closed bars from a read-only mirror. The tape only grows. If a
   trade already on the tape changes when more bars arrive, the spec is killed (a causality leak).
4. Kill rules are checked each cycle: drawdown, sequential test, cost blow-up, rejections, idle, expiry.
5. At `n_gate` trades the gate is read once: net R, Benjamini-Hochberg q over the whole family,
   positive blocks, 2x cost, cost margin, random-entry null, instrument breadth, tape integrity.
6. Failed specs go to the graveyard with their reasons. Passed specs wait for `handoff`, which writes a
   package for V1 (`CandidateSpec` fields) or V2 (event rule). `approve` records Fiyin's decision.

## Commands

```
python -m strategy_factory --store DIR --lab-root LAB --costs costs.json --mirror bars.jsonl intake spec.json
python -m strategy_factory ... admit SF-001
python -m strategy_factory ... run [SF-001]
python -m strategy_factory ... status | graveyard | report | verify
python -m strategy_factory ... handoff SF-001
python -m strategy_factory ... approve SF-001 --by Fiyin --note "why"
python -m strategy_factory ... kill SF-001 --by Fiyin --reason "why"
python -m strategy_factory ... kill-all --reason "why"
python -m strategy_factory audit
```

Results live in `strategy_factory/state/` (git-ignored) or a folder outside the repo. Nothing here edits
`DATA_LEDGER.md`, `EXPERIMENTS.md` or `ai_context.md`; `report` writes draft rows for their owner.

## Tests

```
/path/to/lab/.venv/bin/python -m pytest strategy_factory -q
```
