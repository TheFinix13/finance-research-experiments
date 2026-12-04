"""Promotion pipeline: from an alive verdict to a hand-off file for V1 or V2.

Stages, each a ledger event:  registered -> shadow -> evaluated(alive) -> handoff -> approved.

What a hand-off is: one JSON file under ``handoff/V1`` or ``handoff/V2`` carrying the frozen spec,
the gate result, the null result, the cost audit, the family size, data provenance (file hashes,
never bars) and a receiver payload. It changes nothing live. The receiving agent registers the
candidate in its own registry and runs its OWN pre-registered gate on its own bars; the factory's
evidence does not stand in for that. ``approve`` records a human decision and still changes no
setting.

Receiver payloads:
* V1 gets ``v1_candidate_spec``, the field set of the V1 improvement loop's ``CandidateSpec``
  (``agent/improvement/candidates.py``), with the factory's family size less this candidate as ``prior_tests``, so V1's
  Benjamini-Hochberg count includes everything else the factory tested, and ``gate.min_trades`` raised to
  what V1's own power rule needs for the haircut edge. Declared edge is the measured
  gross edge times ``WINNERS_CURSE_HAIRCUT`` (a selected winner overstates its edge), and the cost is
  the measured cost.
* V2 gets ``v2_event_rule``: the event classes, offsets, mode and calendar hash the spec froze. V2
  turns that into its own roster entry, shadow first.
"""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np

from .canon import sha256_obj
from .multiplicity import recheck_promotions
from .policy import PolicyError, assert_no_bar_payload
from .spec import iso_utc
from .stats import required_n
from .store import EVALUATED, FactoryStore, HANDED_OFF

WINNERS_CURSE_HAIRCUT = 0.5
SCHEMA = "factory_handoff_v1"
V1_GATE_DEFAULTS = {"min_trades": 150, "min_net_r": 0.05, "q": 0.10, "min_positive_block_frac": 0.6,
                    "cost_margin": 1.5, "require_2x_cost_positive": True, "must_beat_champion": True,
                    "max_shadow_days": 365, "alpha": 0.05, "power": 0.80, "n_boot": 5000, "seed": 42}
TF_HOURS = {"M1": 1 / 60, "M5": 5 / 60, "M15": .25, "M30": .5, "H1": 1, "H4": 4, "D1": 24, "W1": 168}


class PromotionError(RuntimeError):
    pass


def _v1_spec(spec, result: dict, tape_rows: list[dict], family_m: int) -> dict:
    hold_bars = float(np.median([r["bars_held"] for r in tape_rows])) if tape_rows else 1.0
    tf = spec.universe[0][1]
    nights = max(hold_bars * TF_HOURS[tf] / 24.0, 0.0)
    gross = max(result["mean_gross_r"] * WINNERS_CURSE_HAIRCUT, 0.0)
    gate = dict(V1_GATE_DEFAULTS)
    net_decl = gross - result["mean_cost_r"]
    if net_decl > 0 and result["sd_net_r"] > 0:
        gate["min_trades"] = max(gate["min_trades"], required_n(net_decl, result["sd_net_r"], gate["alpha"], gate["power"]))
    return {
        "id": f"V3-{spec.spec_id}", "family": f"v3_factory:{spec.family}", "description": spec.description,
        "symbols": list(spec.symbols), "timeframe": tf, "declared_gross_edge_r": round(gross, 4),
        "expected_cost_r": round(result["mean_cost_r"], 4), "sigma_r": round(result["sd_net_r"], 4),
        "expected_hold_nights": round(nights, 3),
        "source": (f"V3 factory {spec.spec_id} (spec {spec.hash()[:12]}), lab ref {spec.lab.experiment_id}; "
                   f"shadow n={result['n']}, net {result['mean_net_r']:+.3f}R, q={result['q_adj']:.3f}, "
                   f"null p={result['null']['p_ge']:.3f}; edge shown with a {WINNERS_CURSE_HAIRCUT:g} haircut"),
        "prior_tests": max(int(family_m) - 1, 0), "accept_underpowered": False, "gate": gate,
    }


def _v2_rule(spec, result: dict) -> dict:
    tp = spec.target_params
    return {"event_classes": list(tp["event_classes"]), "mode": tp["mode"],
            "entry_offset_min": tp["entry_offset_min"], "hold_minutes": tp["hold_minutes"],
            "calendar_sha256": tp["calendar_sha256"], "symbols": list(spec.symbols),
            "timeframes": list(spec.timeframes), "side_rule": tp.get("side_rule", ""),
            "size_cap_note": "start at the V2 minimum lot; any increase is a separate decision",
            "measured": {"mean_net_r": result["mean_net_r"], "n": result["n"], "mean_cost_r": result["mean_cost_r"]}}


def build_package(store: FactoryStore, spec_id: str, *, now: int) -> dict:
    spec = store.spec(spec_id)
    ev = store.evaluation(spec_id)
    if ev is None or not ev["result"]["passed"]:
        raise PromotionError(f"{spec_id} has no passing evaluation")
    result = ev["result"]
    ok, msg = store.verify_tape(spec_id)
    if not ok:
        raise PromotionError(f"tape integrity: {msg}")
    ok, msg = store.verify()
    if not ok:
        raise PromotionError(f"store integrity: {msg}")
    if store.killed_globally():
        raise PromotionError("FACTORY_KILL is present")
    chk = {c["spec_id"]: c for c in recheck_promotions(store)}[spec_id]
    if not chk["still_clears"]:
        raise PromotionError(f"q at today's family size is {chk['q_now']:.3f}, above the declared level "
                             f"{chk['level']}: the family grew since the decision")
    reg = store.registered()[spec_id]
    prov = {}
    for e in store.events("checkpoint", spec_id):
        for p in e.get("pairs", []):
            prov[(p["symbol"], p["timeframe"])] = p.get("provenance", {})
    rows = [r for r in store.tape(spec_id).rows() if r["source"] == "shadow"]
    pkg = {
        "schema": SCHEMA, "spec_id": spec_id, "spec_hash": spec.hash(), "target": spec.target,
        "created_at": iso_utc(now), "spec": spec.to_dict(),
        "ledger": {"registered_seq": reg["seq"], "evaluated_seq": ev["seq"], "ledger_head_hash": store.ledger.records()[-1]["hash"],
                   "tape_rows": len(rows), "tape_sha256_at_decision": result["tape_sha256"]},
        "evidence": result,
        "family": {"m_at_decision": result["family_m"], "q_at_decision": result["q_adj"], "q_now": chk["q_now"],
                   "m_now": chk["family_m_now"]},
        "cost_audit": {"declared_gross_r": spec.declared_gross_edge_r, "declared_cost_r": spec.expected_cost_r,
                       "measured_gross_r": result["mean_gross_r"], "measured_cost_r": result["mean_cost_r"],
                       "measured_net_r": result["mean_net_r"], "net_r_at_2x_cost": result["mean_net_r_2x"]},
        "data_provenance": [{"symbol": s, "timeframe": t, **p} for (s, t), p in sorted(prov.items())],
        "contains_vendor_data": False,
        "licence_note": ("Statistics and trade-level R only. Bars stay in the private lake; Dukascopy-derived "
                         "series are personal research only and may not be redistributed (docs/dukascopy-data-policy.md)."),
        "receiver_must": [
            "register the candidate in its own registry and run its own pre-registered gate on its own bars",
            "treat factory evidence as a reason to look, not as validation",
            "make no live change, restart or push without Fiyin's explicit yes",
        ],
        "caveats": [
            "shadow trades are replayed on bar data with the lab engine; fills on a live account may differ",
            "the BH level holds for the family size at decision time; see family.q_now for today's value",
        ],
    }
    if spec.target == "V1":
        pkg["v1_candidate_spec"] = _v1_spec(spec, result, rows, result["family_m"])
    else:
        pkg["v2_event_rule"] = _v2_rule(spec, result)
    assert_no_bar_payload(pkg, "handoff package")
    pkg["package_sha256"] = sha256_obj({k: v for k, v in pkg.items() if k != "package_sha256"})
    return pkg


def handoff(store: FactoryStore, spec_id: str, *, now: int) -> Path:
    if store.status(spec_id) != EVALUATED:
        raise PromotionError(f"{spec_id} is not in the evaluated state")
    pkg = build_package(store, spec_id, now=now)
    path = store.root / "handoff" / pkg["target"] / f"{spec_id}.json"
    path.write_text(json.dumps(pkg, indent=1, sort_keys=True, default=str))
    store.append("handoff", spec_id, target=pkg["target"], path=str(path.relative_to(store.root)),
                 package_sha256=pkg["package_sha256"], at=iso_utc(now))
    return path


def approve(store: FactoryStore, spec_id: str, by: str, note: str, *, now: int) -> dict:
    if store.status(spec_id) != HANDED_OFF:
        raise PromotionError(f"{spec_id} has not been handed off")
    if not by.strip() or not note.strip():
        raise PromotionError("approval needs a name and a note")
    return store.append("approved", spec_id, by=by, note=note, at=iso_utc(now),
                        effect="record only; no live setting changed")
