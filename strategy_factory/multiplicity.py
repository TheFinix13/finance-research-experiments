"""Multiple-testing accounting.

Every spec ever registered is one hypothesis in the family, whether or not the factory has
evaluated it yet or lost interest in it (compute versus claim). Each also brings its declared
``prior_tests``: earlier looks at the same idea, from the lab ledger or from the factory.
Hypotheses with no p-value yet, and every prior look, enter Benjamini-Hochberg at p = 1, which
is conservative: it can only make a pass harder.

BH adjusted p-values move when later hypotheses are added, so a promotion made today can look
weaker next month. ``recheck_promotions`` recomputes q for every promoted spec at the current
family size and reports any that no longer clear their declared level. That list is an alert,
not an automatic reversal: the receiving agent still runs its own gate.
"""
from __future__ import annotations

from dataclasses import dataclass

from .stats import bh_adjust
from .store import FactoryStore


@dataclass(frozen=True)
class Family:
    m: int
    n_specs: int
    n_prior: int
    pvalues: tuple          # in registration order, prior looks appended after each spec
    index_of: dict          # spec_id -> position of its p in pvalues


def build_family(store: FactoryStore, focus: dict[str, float] | None = None) -> Family:
    """Family at this moment. ``focus`` supplies a p-value for specs being evaluated right now."""
    focus = focus or {}
    pvals: list[float] = []
    index_of: dict[str, int] = {}
    n_prior = 0
    for sid, e in store.registered().items():
        ev = store.evaluation(sid)
        if sid in focus:
            p = focus[sid]
        elif ev is not None:
            p = ev["result"]["p_raw"]
        else:
            p = 1.0
        index_of[sid] = len(pvals)
        pvals.append(p)
        prior = int(e["spec"].get("prior_tests", 0))
        n_prior += prior
        pvals.extend([1.0] * prior)
    return Family(len(pvals), len(index_of), n_prior, tuple(pvals), index_of)


def family_size(store: FactoryStore) -> int:
    return build_family(store).m


def q_value(store: FactoryStore, spec_id: str, p_raw: float) -> tuple[float, Family]:
    fam = build_family(store, {spec_id: p_raw})
    return bh_adjust(list(fam.pvalues))[fam.index_of[spec_id]], fam


def required_prior_tests(store: FactoryStore, spec) -> dict:
    """What a new registration of this idea must declare as earlier looks.

    ``factory`` is the count of earlier factory registrations with the same idea key, and
    ``lab`` the count of lab ledger trials of the same rule id."""
    factory = sum(1 for e in store.registered().values() if e["spec"]["idea_key"] == spec.idea_key)
    lab = 0
    if store.lab_ledger is not None:
        lab = len(store.lab_ledger.trials(strategy_id=spec.rule_id))
    return {"factory": factory, "lab": lab, "required": factory + lab}


def recheck_promotions(store: FactoryStore) -> list[dict]:
    """q now, at today's family size, for every spec that passed its gate."""
    fam = build_family(store)
    q_all = bh_adjust(list(fam.pvalues))
    out = []
    for sid in store.registered():
        ev = store.evaluation(sid)
        if ev is None or not ev["result"]["passed"]:
            continue
        spec = store.spec(sid)
        q_now = q_all[fam.index_of[sid]]
        out.append({"spec_id": sid, "q_at_decision": ev["result"]["q_adj"], "q_now": q_now,
                    "family_m_at_decision": ev["result"]["family_m"], "family_m_now": fam.m,
                    "level": spec.gate.q, "still_clears": q_now <= spec.gate.q})
    return out
