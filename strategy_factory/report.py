"""Status page and draft rows for the lab spine files.

The factory does not edit ``DATA_LEDGER.md``, ``EXPERIMENTS.md`` or ``ai_context.md``: another
session may hold them (concurrent-session rule). It writes the rows it would add, in the lab's own
vocabulary, to ``reports/draft_ledger_rows.md`` for whoever owns the spine.
"""
from __future__ import annotations

from pathlib import Path

from . import graveyard
from .multiplicity import build_family, recheck_promotions
from .spec import iso_utc
from .store import FactoryStore


def status_markdown(store: FactoryStore, now: int) -> str:
    ok, msg = store.verify()
    fam = build_family(store)
    lines = [f"# Factory status, {iso_utc(now)}", "",
             f"Store integrity: {'intact' if ok else 'BROKEN: ' + msg}. "
             f"Global kill: {'ENGAGED' if store.killed_globally() else 'off'}. "
             f"Family size m = {fam.m} ({fam.n_specs} specs, {fam.n_prior} earlier looks).", "",
             "| Spec | Target | State | Shadow n / gate | Verdict | Net R | q |",
             "|---|---|---|---:|---|---:|---:|"]
    for sid, st in store.all_status().items():
        spec = store.spec(sid)
        n = sum(1 for r in store.tape(sid).rows() if r["source"] == "shadow")
        ev = store.evaluation(sid)
        v = ev["result"]["verdict"] if ev else "-"
        net = f"{ev['result']['mean_net_r']:+.3f}" if ev else "-"
        q = f"{ev['result']['q_adj']:.3f}" if ev else "-"
        lines.append(f"| {sid} | {spec.target} | {st} | {n} / {spec.n_gate} | {v} | {net} | {q} |")
    rc = recheck_promotions(store)
    if rc:
        lines += ["", "Promotions rechecked at today's family size:", ""]
        for c in rc:
            lines.append(f"- {c['spec_id']}: q {c['q_at_decision']:.3f} at decision (m={c['family_m_at_decision']}), "
                         f"{c['q_now']:.3f} now (m={c['family_m_now']}); "
                         f"{'still clears' if c['still_clears'] else 'NO LONGER CLEARS'} {c['level']}")
    lines += ["", f"Graveyard: {len(graveyard.entries(store))} entries.", ""]
    return "\n".join(lines)


def draft_ledger_rows(store: FactoryStore, now: int) -> str:
    lines = [f"# Draft lab-ledger rows from the V3 factory, {iso_utc(now)}", "",
             "Not written to the lab. Whoever owns DATA_LEDGER.md and EXPERIMENTS.md adds them.", "",
             "## DATA_LEDGER (forward-span consumption)", ""]
    for sid in store.registered():
        spec = store.spec(sid)
        st = store.status(sid)
        n = sum(1 for r in store.tape(sid).rows() if r["source"] == "shadow")
        for sym, tf in spec.universe:
            lines.append(f"* {sym} {tf}: forward span from {spec.shadow_start} consumed by {sid} "
                         f"(lab ref {spec.lab.experiment_id}, spec hash {spec.hash()[:12]}); state {st}, "
                         f"{n} shadow trades. One look at n_gate={spec.n_gate}.")
    lines += ["", "## EXPERIMENTS (provisional rows, lab four-tier verdicts)", ""]
    for sid in store.registered():
        spec = store.spec(sid)
        ev = store.evaluation(sid)
        st = store.status(sid)
        verdict = ev["result"]["verdict"] if ev else ("killed" if st == "killed" else st)
        lines.append(f"* {sid} ({spec.lab.experiment_id}, {spec.family}): {verdict}")
    lines.append("")
    return "\n".join(lines)


def write_reports(store: FactoryStore, now: int) -> list[Path]:
    out = []
    for name, text in (("STATUS.md", status_markdown(store, now)),
                       ("draft_ledger_rows.md", draft_ledger_rows(store, now))):
        p = store.root / "reports" / name
        p.write_text(text)
        out.append(p)
    out.append(graveyard.write_markdown(store))
    return out
