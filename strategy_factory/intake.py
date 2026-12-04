"""Spec intake: only what the lab froze gets in, and registration is what starts the count.

Checks before a spec is registered (a failure is logged as ``intake_rejected`` and does NOT
consume a test, because nothing was registered):

* the spec is well formed (``validate_spec``);
* the lab pre-registration file exists, and its SHA-256 equals the one in the spec;
* an ``E0xx`` experiment id appears in the lab's ``EXPERIMENTS.md`` (FP-x and PROVISIONAL ids are
  allowed with a warning, because the lab has not numbered them yet);
* the lab freeze came before the forward shadow start, and the shadow start is not in the past and
  not before the lab's forward span (2026-08-04), so nothing is tested on bars already seen;
* the rule is registered in this process and its code hash equals the frozen one;
* the cost table in force fingerprints to the value the spec was priced on;
* no spec with the same id, and no earlier spec with the same rule, parameters and universe;
* ``prior_tests`` is at least the number of earlier looks at the idea (factory registrations with
  the same idea key plus lab-ledger trials of the same rule);
* the registration can detect its own declared edge at ``n_gate`` trades, unless the spec says
  ``accept_underpowered`` (such a spec can only end as parked_insufficient_n, never dead).
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

from .canon import sha256_file
from .multiplicity import build_family, required_prior_tests
from .rules import RuleError, get_rule
from .spec import FactorySpec, SpecError, iso_utc, parse_utc, validate_spec
from .stats import required_n
from .store import FactoryStore

FORWARD_FROM = "2026-08-04T00:00:00Z"
E_ID = re.compile(r"^E\d{3}$")


@dataclass
class IntakeResult:
    ok: bool
    spec_id: str
    problems: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    record: dict | None = None


def check_lab(spec: FactorySpec, lab_root: str | Path) -> tuple[list[str], list[str]]:
    problems: list[str] = []
    warnings: list[str] = []
    root = Path(lab_root)
    pre = Path(spec.lab.prereg_path)
    pre = pre if pre.is_absolute() else root / pre
    if not pre.exists():
        problems.append(f"lab pre-registration {spec.lab.prereg_path} not found under {root}")
    else:
        got = sha256_file(pre)
        if got != spec.lab.prereg_sha256:
            problems.append(f"lab pre-registration hash {got[:12]} differs from the spec's "
                            f"{spec.lab.prereg_sha256[:12]}: the lab text changed after the spec cited it")
    eid = spec.lab.experiment_id
    if E_ID.match(eid):
        md = root / "EXPERIMENTS.md"
        if not md.exists() or not re.search(rf"^\|\s*{eid}\s*\|", md.read_text(), re.M):
            problems.append(f"{eid} is not in the lab's EXPERIMENTS.md")
    else:
        warnings.append(f"lab id {eid!r} is not an E0xx number: ledger rows stay drafts until the lab numbers it")
    return problems, warnings


def check_registration(store: FactoryStore, spec: FactorySpec, *, lab_root: str | Path | None, now: int,
                       costs=None, ispecs=None, forward_from: str = FORWARD_FROM) -> tuple[list[str], list[str]]:
    problems = list(validate_spec(spec))
    warnings: list[str] = []
    if lab_root is not None:
        p, w = check_lab(spec, lab_root)
        problems += p
        warnings += w
    else:
        warnings.append("no lab root given: the pre-registration hash was not verified")
    try:
        frozen = parse_utc(spec.lab.frozen_at) if spec.lab.frozen_at else None
        start = spec.shadow_start_epoch
        if frozen is None:
            problems.append("lab.frozen_at is empty: the freeze time must be stated")
        elif frozen > min(now, start):
            problems.append("the lab freeze is later than the registration or the shadow start")
        if start < now:
            problems.append(f"shadow_start {spec.shadow_start} is in the past: a spec cannot be tested on bars "
                            "already seen")
        if start < parse_utc(forward_from):
            problems.append(f"shadow_start is before the lab's forward span ({forward_from})")
    except Exception as exc:  # malformed times are reported once by validate_spec too
        problems.append(f"time fields unreadable: {exc}")
    try:
        rule = get_rule(spec.rule_id)
        if rule.code_sha256 != spec.rule_code_sha256:
            problems.append(f"rule {spec.rule_id} code hash {rule.code_sha256[:12]} differs from the spec's "
                            f"{spec.rule_code_sha256[:12]}")
    except RuleError as exc:
        problems.append(str(exc))
    if costs is not None:
        from .runner import cost_fingerprint
        fp = cost_fingerprint(costs, spec.symbols, ispecs)
        if fp != spec.cost_fingerprint:
            problems.append(f"cost fingerprint {fp[:12]} in force differs from the spec's {spec.cost_fingerprint[:12]}")
    reg = store.registered()
    if spec.spec_id in reg:
        problems.append(f"{spec.spec_id} is already registered; a spec cannot be changed")
    for sid, e in reg.items():
        o = e["spec"]
        if (o["rule_id"] == spec.rule_id and o["rule_params"] == spec.rule_params
                and sorted(map(tuple, o["universe"])) == sorted(spec.universe)):
            problems.append(f"same rule, parameters and universe as {sid}: register a genuinely different "
                            "spec, or state the earlier look in prior_tests of a changed one")
            break
    need = required_prior_tests(store, spec)
    if spec.prior_tests < need["required"]:
        problems.append(f"prior_tests is {spec.prior_tests} but {need['required']} earlier looks are on record "
                        f"({need['factory']} factory registration(s) of idea {spec.idea_key!r}, "
                        f"{need['lab']} lab trial(s) of rule {spec.rule_id!r})")
    if spec.declared_net_edge_r > 0 and spec.sigma_r > 0:
        need_n = required_n(spec.declared_net_edge_r, spec.sigma_r, spec.gate.alpha, spec.gate.power)
        if spec.n_gate < need_n and not spec.accept_underpowered:
            problems.append(f"underpowered by design: detecting {spec.declared_net_edge_r:.3f}R net at sd "
                            f"{spec.sigma_r:.2f}R needs {need_n} trades, n_gate is {spec.n_gate}. Raise n_gate "
                            "or set accept_underpowered (the spec can then end only as parked_insufficient_n)")
        elif spec.n_gate < need_n:
            warnings.append(f"underpowered ({spec.n_gate} < {need_n}); accepted, cannot end as dead")
    return problems, warnings


def intake(store: FactoryStore, spec: FactorySpec | dict | str | Path, *, lab_root: str | Path | None, now: int,
           costs=None, ispecs=None, forward_from: str = FORWARD_FROM) -> IntakeResult:
    try:
        if isinstance(spec, (str, Path)):
            spec = FactorySpec.from_file(spec)
        elif isinstance(spec, dict):
            spec = FactorySpec.from_dict(spec)
    except SpecError as exc:
        store.append("intake_rejected", None, problems=[str(exc)], at=iso_utc(now))
        return IntakeResult(False, "?", [str(exc)])
    problems, warnings = check_registration(store, spec, lab_root=lab_root, now=now, costs=costs, ispecs=ispecs,
                                            forward_from=forward_from)
    if problems:
        store.append("intake_rejected", spec.spec_id, problems=problems, spec_hash=spec.hash(), at=iso_utc(now))
        return IntakeResult(False, spec.spec_id, problems, warnings)
    need = required_n(spec.declared_net_edge_r, spec.sigma_r, spec.gate.alpha, spec.gate.power)
    fam_before = build_family(store).m
    rec = store.append("registered", spec.spec_id, spec=spec.to_dict(), spec_hash=spec.hash(),
                       required_trades=need, family_m_before=fam_before,
                       family_m_after=fam_before + 1 + spec.prior_tests, warnings=warnings,
                       lab_prereg_sha256=spec.lab.prereg_sha256, at=iso_utc(now))
    return IntakeResult(True, spec.spec_id, [], warnings, rec)
