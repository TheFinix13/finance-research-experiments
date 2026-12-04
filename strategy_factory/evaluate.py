"""The promotion gate: pre-declared, run once, on the first ``n_gate`` closed shadow trades.

No look before ``n_gate`` trades have closed (the function returns None), and after one
evaluation the result is final. The checks and the numbers they use are all in the spec.

Verdicts use the lab's four-tier registry:
  alive                  every check passed
  parked_insufficient_n  fewer than n_gate trades at expiry, or the registration could not detect
                         its own declared edge, so a miss proves nothing
  dead                   adequately powered, mean net at or below zero or raw p at or above 0.20
  parked_weak_effect     positive raw signal that failed the family test or another check
"""
from __future__ import annotations

import numpy as np

from .multiplicity import q_value
from .null import random_entry_null
from .spec import FactorySpec, iso_utc
from .stats import cluster_bootstrap_ci, cluster_bootstrap_p, cluster_ids, mean_sd, required_n
from .store import FactoryStore, SHADOW

DEAD_P = 0.20


def frozen_rows(store: FactoryStore, spec: FactorySpec) -> list[dict] | None:
    rows = sorted((r for r in store.tape(spec.spec_id).rows() if r["source"] == "shadow"),
                  key=lambda r: (r["exit_time"], r["symbol"], r["entry_time"]))
    if len(rows) < spec.n_gate:
        return None
    return rows[: spec.n_gate]


def _blocks_positive(net: list[float], nb: int = 4) -> int:
    size = len(net) // nb
    pos = 0
    for b in range(nb):
        seg = net[b * size:(b + 1) * size if b < nb - 1 else None]
        if np.mean(seg) > 0:
            pos += 1
    return pos


def verdict_for(spec: FactorySpec, *, passed: bool, n: int, powered: bool, mean_net: float, p_raw: float) -> str:
    if passed:
        return "alive"
    if n < spec.n_gate or not powered:
        return "parked_insufficient_n"
    if mean_net <= 0 or p_raw >= DEAD_P:
        return "dead"
    return "parked_weak_effect"


def evaluate(store: FactoryStore, spec_id: str, feed, costs, ispecs=None, *, now: int) -> dict | None:
    prior = store.evaluation(spec_id)
    if prior is not None:
        return prior["result"]
    if store.status(spec_id) != SHADOW:
        return None
    spec = store.spec(spec_id)
    frozen = frozen_rows(store, spec)
    if frozen is None:
        return None
    g = spec.gate
    net = [r["net_R"] for r in frozen]
    gross = [r["gross_R"] for r in frozen]
    cost = [r["cost_R"] for r in frozen]
    net2 = [r["net_R_2x"] for r in frozen]
    exits = [r["exit_time"] for r in frozen]
    cl = cluster_ids(exits, g.cluster_days * 86400)
    mean_net, sd_net = mean_sd(net)
    p_raw = cluster_bootstrap_p(net, cl, g.n_boot, g.seed)
    lo, hi = cluster_bootstrap_ci(net, cl, 0.90, 4000, g.seed)
    q, fam = q_value(store, spec_id, p_raw)
    need = required_n(spec.declared_net_edge_r, spec.sigma_r, g.alpha, g.power)
    powered = spec.n_gate >= need
    pos = _blocks_positive(net)

    per_symbol = {}
    for s in sorted({r["symbol"] for r in frozen}):
        v = [r["net_R"] for r in frozen if r["symbol"] == s]
        per_symbol[s] = {"n": len(v), "mean_net_r": float(np.mean(v))}
    pos_sym = sum(1 for v in per_symbol.values() if v["mean_net_r"] > 0)

    last_exit = max(exits)
    bars = {(s, t): feed.bars(s, t, as_of=last_exit) for s, t in spec.universe
            if any(r["symbol"] == s and r["timeframe"] == t for r in frozen)}
    nul = random_entry_null(spec, frozen, bars, costs, ispecs)

    mean_gross, mean_cost = float(np.mean(gross)), float(np.mean(cost))
    mean_net2 = float(np.mean(net2))
    tape_ok, tape_msg = store.verify_tape(spec_id)
    checks = {
        "mean_net_r": (mean_net >= g.min_mean_net_r, f"{mean_net:+.3f}R vs floor {g.min_mean_net_r:+.3f}R"),
        "bh_q": (q <= g.q, f"q={q:.3f} (raw p={p_raw:.4f}, family m={fam.m}) vs level {g.q}"),
        "positive_blocks": (pos / 4 >= g.min_positive_block_frac, f"{pos} of 4 blocks positive"),
        "cost_2x": ((mean_net2 > 0) or not g.require_net_2x_positive, f"net at 2x cost {mean_net2:+.3f}R"),
        "cost_gate": (mean_gross >= g.cost_margin * mean_cost,
                      f"measured gross {mean_gross:+.3f}R vs {g.cost_margin:g} x cost {mean_cost:.3f}R"),
        "random_entry_null": (nul.p_ge <= g.null_alpha,
                              f"null p={nul.p_ge:.3f} (rule {nul.real_mean_net_r:+.3f}R vs random entries "
                              f"{nul.null_mean_net_r:+.3f}R) vs level {g.null_alpha}"),
        "instrument_breadth": ((len(per_symbol) < 2) or (pos_sym / len(per_symbol) >= g.min_positive_instrument_frac),
                               f"{pos_sym} of {len(per_symbol)} instruments positive"),
        "tape_integrity": (tape_ok, tape_msg),
    }
    passed = all(ok for ok, _ in checks.values())
    verdict = verdict_for(spec, passed=passed, n=len(frozen), powered=powered, mean_net=mean_net, p_raw=p_raw)
    result = {
        "spec_id": spec_id, "spec_hash": spec.hash(), "verdict": verdict, "passed": passed, "n": len(frozen),
        "mean_net_r": mean_net, "sd_net_r": sd_net, "mean_gross_r": mean_gross, "mean_cost_r": mean_cost,
        "mean_net_r_2x": mean_net2, "ci90": [lo, hi], "p_raw": p_raw, "q_adj": q, "family_m": fam.m,
        "family_specs": fam.n_specs, "family_prior_looks": fam.n_prior, "positive_blocks": pos,
        "per_symbol": per_symbol, "null": nul.to_dict(), "powered": powered, "required_trades": need,
        "checks": {k: [bool(ok), msg] for k, (ok, msg) in checks.items()},
        "window": {"first_entry": min(r["entry_time"] for r in frozen), "last_exit": last_exit,
                   "last_exit_utc": iso_utc(last_exit)},
        "tape_sha256": store.tape(spec_id).prefix_sha256(),
        "tape_rows_at_decision": len(store.tape(spec_id)),
    }
    store.append("evaluated", spec_id, result=result, at=iso_utc(now))
    return result
