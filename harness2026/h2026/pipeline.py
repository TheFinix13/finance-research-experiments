"""The one door every strategy test goes through.

    run_study(...) :  load bars (seal guard)
                   -> prefix-parity gate (HARD: failure raises, but the attempt is
                      still written to the ledger and counts as a trial)
                   -> engine run with costs and sizing
                   -> deflated Sharpe with N from the ledger, PBO, controls
                   -> ledger entry (append-only) -> Report

There is no code path from a strategy to a Report that skips the gate.
"""
from __future__ import annotations

from pathlib import Path

import numpy as np

from .causality import CausalityError, GateResult, prefix_parity
from .controls import run_all_controls
from .costs import CostModel
from .data import BarData, ForwardSpanError, SealConfig, load_bars
from .engine import StrategyFactory, Trade, run_engine
from .instruments import InstrumentSpec, get_spec
from .ledger import Ledger
from .report import Report, build_report
from .stats import daily_series


def make_group(*, timeframe: str, symbols: list[str], spans: list[dict], costs: CostModel,
               specs: dict, risk_usd: float, return_frequency: str = "daily_R") -> dict:
    """What makes two trials comparable for deflation: same timeframe, universe, data span,
    return frequency and cost contract (cost source, measured flag, stress multiplier,
    spec sources, risk per trade)."""
    return dict(timeframe=timeframe, instruments=sorted(symbols),
                span=[min(s["first"] for s in spans), max(s["last"] for s in spans)],
                return_frequency=return_frequency,
                cost_contract=dict(source=costs.source, kind=costs.cost_kind, measured=costs.measured,
                                   multiplier=costs.cost_multiplier, risk_usd=risk_usd,
                                   spec_sources={k: v.source for k, v in sorted(specs.items())},
                                   fingerprint=costs.fingerprint(specs)))


def _span_record(d: BarData) -> dict:
    first, last = d.span
    return dict(symbol=d.symbol, file=d.source_file, sha256=d.file_sha256, first=first,
                last=last, n_bars=len(d), timeframe=d.timeframe, trust=d.trust,
                burnt_from=d.burnt_from, touched_burnt=d.touched_burnt,
                loader_rules=d.rules_applied, discontinuity_bars=list(d.discontinuity_bars),
                feed_mismatch=d.feed_mismatch)


def run_study(*, study_id: str, strategy_id: str, params: dict, factory: StrategyFactory,
              paths: dict[str, str | Path], timeframe: str, ledger: Ledger,
              seal: SealConfig | None = None, costs: CostModel | None = None,
              specs: dict[str, InstrumentSpec] | None = None,
              risk_usd: float = 10.0, start: str | None = None, end: str | None = None,
              clip_sealed: bool = False, trust="auto", run_controls: bool = True, n_control_runs: int = 200,
              gate_kwargs: dict | None = None, pbo_splits: int = 8, block: int = 10,
              control_horizon_bars: int | None = None, shuffle_blocks: tuple = (1, 5, 20),
              family_nulls: dict | None = None, validation_only: bool = False, final_test: bool = False, burnt="auto",
              note: str = "") -> Report:
    costs = costs or CostModel()
    symbols = sorted(paths)
    specs = {s: (specs or {}).get(s) or get_spec(s) for s in symbols}
    datas = {s: load_bars(paths[s], s, timeframe, seal=seal, ledger=ledger, study_id=study_id,
                          start=start, end=end, clip_sealed=clip_sealed, validation_only=validation_only,
                          final_test=final_test, trust=trust, burnt=burnt) for s in symbols}
    spans = [_span_record(d) for d in datas.values()]
    touched = any(d.touched_sealed for d in datas.values())
    touched_burnt = any(d.touched_burnt for d in datas.values())
    touched_fwd = any(d.touched_forward for d in datas.values())
    if final_test and not touched_fwd:
        raise ForwardSpanError("final_test=True but no forward-span bar was loaded: a final test "
                               "must actually touch the forward span")

    # ---- 1. hard causality gate, per instrument
    gates: dict[str, GateResult] = {}
    full_runs = {}
    for s, d in datas.items():
        full = run_engine(d, factory(d), specs[s], costs, risk_usd=risk_usd)
        full_runs[s] = full
        gates[s] = prefix_parity(factory, d, specs[s], costs, risk_usd=risk_usd, full=full,
                                 **(gate_kwargs or {}))
    passed = all(g.passed for g in gates.values())
    bad = [g for g in gates.values() if not g.passed]
    gate_dict = {"passed": passed,
                 "summary": "\n  ".join(f"[{s}] {g.summary()}" for s, g in gates.items()),
                 "per_symbol": {s: g.to_dict() for s, g in gates.items()}}
    if not passed:
        ledger.register_trial(study_id=study_id, strategy_id=strategy_id, params=params,
                              instruments=symbols, timeframe=timeframe, data_spans=spans,
                              touched_sealed=touched, gate=gate_dict, status="gate_failed",
                              validation_only=validation_only, touched_burnt=touched_burnt,
                              final_test=final_test, touched_forward=touched_fwd,
                              group=make_group(timeframe=timeframe, symbols=symbols, spans=spans,
                                               costs=costs, specs=specs, risk_usd=risk_usd),
                              note=note)
        err = CausalityError("; ".join(f"[{g.symbol}] {g.summary()}" for g in bad))
        err.gate = gate_dict
        raise err

    # ---- 2. results from the (already computed) full runs
    trades: list[Trade] = [t for r in full_runs.values() for t in r.trades]
    refusals: dict[str, int] = {}
    for r in full_runs.values():
        for k, v in r.rejection_counts().items():
            refusals[k] = refusals.get(k, 0) + v
    first = min(int(d.time[0]) for d in datas.values())
    last = max(int(d.time[-1]) for d in datas.values()) + max(d.tf_seconds for d in datas.values())
    days, daily = daily_series(np.array([t.exit_time for t in trades]),
                               np.array([t.net_R for t in trades]), first, last)

    # ---- 3. validation numbers (DSR counts this run as one more trial)
    group = make_group(timeframe=timeframe, symbols=symbols, spans=spans, costs=costs,
                       specs=specs, risk_usd=risk_usd)
    from .ledger import params_hash
    gid = params_hash(group)
    deflated = ledger.deflated_sharpe(daily, study_id=study_id, group_id=gid, include_current=True)
    n_study = (deflated.get("programme") or {}).get("n_trials", deflated["n_trials"])
    stats = dict(n_trades=len(trades), mean_R=float(np.mean([t.net_R for t in trades]))
                 if trades else None, sharpe_per_obs=deflated.get("sharpe_per_obs"),
                 dsr=deflated.get("dsr"), risk_usd=risk_usd)
    rec = ledger.register_trial(study_id=study_id, strategy_id=strategy_id, params=params,
                                instruments=symbols, timeframe=timeframe, data_spans=spans,
                                touched_sealed=touched, gate=gate_dict, status="ok", stats=stats,
                                validation_only=validation_only, touched_burnt=touched_burnt,
                                final_test=final_test, touched_forward=touched_fwd,
                                daily_returns=(days, daily), group=group, note=note)
    pbo = ledger.pbo(study_id, timeframe, symbols, n_splits=pbo_splits, group_id=gid)
    n_all = ledger.trial_count()

    # ---- 4. controls
    controls: list[dict] = []
    if run_controls and trades:
        controls = run_all_controls(factory, datas, specs, costs, trades, n_runs=n_control_runs,
                                    risk_usd=risk_usd, horizon_bars=control_horizon_bars,
                                    shuffle_blocks=shuffle_blocks, family_nulls=family_nulls)
    notes = [f"ledger seq {rec['seq']}, trial recorded; DSR and PBO use the trial count at this moment"]
    if controls and control_horizon_bars:
        notes.append(f"capped controls use a fixed horizon of {control_horizon_bars} bars supplied by "
                     "the caller: it must be the pre-registered value, not one derived from the trades")
    if any(sp.get("trust") == "unchecked" for sp in spans):
        notes.append("DATA TRUST UNCHECKED: no data_trust.json was found, so file trust was not verified")
    cav = sorted({sp["symbol"] for sp in spans if sp.get("trust") == "TRUSTED-WITH-CAVEAT"})
    if cav:
        notes.append("DATA CAVEAT (TRUSTED-WITH-CAVEAT in data_trust.json, loader rules applied): "
                     + ", ".join(cav) + ". Provenance: per each file's data_trust.json entry; "
                     "personal research only.")
    if final_test or touched_fwd:
        notes.append("FINAL TEST: forward span opened with final_test=True; this is the one look, "
                     "log it and do not repeat it")
    if touched_burnt or validation_only:
        notes.append("VALIDATION-ONLY RUN" + (": touches BURNT bars" if touched_burnt else "")
                     + ". It can inform a design but can never be the final test.")
    for sp in spans:
        if sp.get("feed_mismatch"):
            notes.append(f"{sp['symbol']}: feed differs from the Dukascopy file of the same symbol; "
                         "do not combine the two in one series")
    if any(sp.get("discontinuity_bars") for sp in spans):
        notes.append("DATA DISCONTINUITIES in " + ", ".join(
            sp["symbol"] for sp in spans if sp.get("discontinuity_bars"))
            + ": positions are closed and entries refused on those bars")
    if costs.cost_kind == "placeholder":
        notes.append("COSTS ARE PLACEHOLDERS, not measured: treat net R as indicative only")
    elif costs.cost_kind == "bar_field":
        notes.append("SPREAD is the Exness bar spread field (median by UTC hour); slippage, swap and "
                     "commission are placeholders: treat net R as indicative only")
    return build_report(study_id=study_id, strategy_id=strategy_id, params=params,
                        instruments=symbols, timeframe=timeframe, trades=trades,
                        n_trials_study=n_study, n_trials_all=n_all, refusals=refusals,
                        deflated=deflated, pbo=pbo, gate=gate_dict, controls=controls,
                        cost_source=costs.describe(), spans=spans, touched_sealed=touched,
                        risk_usd=risk_usd, block=block, notes=notes + ([note] if note else []))
