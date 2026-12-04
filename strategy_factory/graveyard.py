"""The graveyard: every candidate that ended badly, and why.

Append-only and hash-chained (the lab ledger class). A candidate lands here when its gate says
dead, parked_weak_effect or parked_insufficient_n, when a kill rule fires, when it expires, or
when it fails admission. ``lessons`` are the plain numbers a later idea should read first:
gross edge against cost, the null result, and the family size at the time.
"""
from __future__ import annotations

from pathlib import Path

from .spec import FactorySpec, iso_utc
from .store import FactoryStore


def bury(store: FactoryStore, spec: FactorySpec, label: str, reasons: list[str], *, now: int,
         result: dict | None = None, n: int = 0) -> dict:
    r = result or {}
    return store.grave.append({
        "type": "graveyard", "spec_id": spec.spec_id, "spec_hash": spec.hash(), "idea_key": spec.idea_key,
        "family": spec.family, "rule_id": spec.rule_id, "description": spec.description,
        "lab_ref": spec.lab.experiment_id, "target": spec.target, "label": label, "reasons": reasons,
        "n": n, "closed_at": iso_utc(now),
        "lessons": {
            "mean_gross_r": r.get("mean_gross_r"), "mean_cost_r": r.get("mean_cost_r"),
            "mean_net_r": r.get("mean_net_r"), "mean_net_r_2x": r.get("mean_net_r_2x"),
            "p_raw": r.get("p_raw"), "q_adj": r.get("q_adj"), "null_p": (r.get("null") or {}).get("p_ge"),
            "null_mean_net_r": (r.get("null") or {}).get("null_mean_net_r"),
            "family_m": r.get("family_m"), "declared_net_edge_r": spec.declared_net_edge_r,
        },
    })


def entries(store: FactoryStore) -> list[dict]:
    return [r for r in store.grave.records() if r.get("type") == "graveyard"]


def by_idea(store: FactoryStore, idea_key: str) -> list[dict]:
    return [e for e in entries(store) if e["idea_key"] == idea_key]


def render_markdown(store: FactoryStore) -> str:
    es = entries(store)
    lines = ["# Graveyard", "",
             f"{len(es)} candidate(s) ended without promotion. Hash chain: "
             f"{'intact' if store.grave.verify()[0] else 'BROKEN'}.", "",
             "| Spec | Idea | Label | n | Net R | Gross R | Cost R | q | Null p | Why |",
             "|---|---|---|---:|---:|---:|---:|---:|---:|---|"]

    def f(x, d=3):
        return "-" if x is None else f"{x:+.{d}f}" if d else f"{x}"

    for e in es:
        l = e["lessons"]
        qv = "-" if l["q_adj"] is None else f"{l['q_adj']:.3f}"
        npv = "-" if l["null_p"] is None else f"{l['null_p']:.3f}"
        why = "; ".join(e["reasons"])[:160].replace("|", "/")
        lines.append(f"| {e['spec_id']} | {e['idea_key']} | {e['label']} | {e['n']} | {f(l['mean_net_r'])} | "
                     f"{f(l['mean_gross_r'])} | {'-' if l['mean_cost_r'] is None else format(l['mean_cost_r'], '.3f')} | "
                     f"{qv} | {npv} | {why} |")
    lines.append("")
    return "\n".join(lines)


def write_markdown(store: FactoryStore) -> Path:
    p = store.root / "reports" / "GRAVEYARD.md"
    p.write_text(render_markdown(store))
    return p
