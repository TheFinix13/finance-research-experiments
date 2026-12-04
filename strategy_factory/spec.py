"""The frozen spec: everything a candidate declares before the first forward trade.

A spec is a plain, hashable record. The hash covers the rule, its parameters, the
universe, the declared edge and cost, the gate, the kill rules and the hand-off target,
so none of them can move after the factory has seen a result. Changing any field means a
new spec id, which is a new test and counts in the multiple-testing family.
"""
from __future__ import annotations

import json
import re
from dataclasses import asdict, dataclass, field, fields
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .canon import sha256_obj

VERDICTS = ("alive", "parked_weak_effect", "parked_insufficient_n", "dead")
TARGETS = ("V1", "V2")
SPEC_ID_RE = re.compile(r"^SF-[A-Za-z0-9][A-Za-z0-9_.\-]{0,38}$")
TIMEFRAMES = ("M1", "M5", "M15", "M30", "H1", "H4", "D1", "W1")
V2_EVENT_CLASSES = ("NFP", "CPI", "FOMC", "ECB", "BOE", "PMI", "GDP", "RETAIL", "OTHER")
V2_MODES = ("fade", "ride", "stand_aside", "size_down")


class SpecError(ValueError):
    pass


def parse_utc(value: str | datetime) -> int:
    """Epoch seconds. A naive timestamp is read as UTC."""
    if isinstance(value, datetime):
        dt = value
    else:
        dt = datetime.fromisoformat(str(value).strip().replace("Z", "+00:00"))
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return int(dt.timestamp())


def iso_utc(epoch: int) -> str:
    return datetime.fromtimestamp(int(epoch), tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


@dataclass(frozen=True)
class PromotionGate:
    """Declared before the run. Evaluated once, on the first ``n_gate`` closed trades."""
    q: float = 0.10                         # Benjamini-Hochberg level over the whole family
    min_mean_net_r: float = 0.05            # floor on mean net R per trade
    min_positive_block_frac: float = 0.60   # of 4 chronological blocks with a positive mean
    cost_margin: float = 1.5                # measured gross edge must be >= margin x measured cost
    require_net_2x_positive: bool = True    # still positive when spread, slippage and swap double
    null_alpha: float = 0.10                # real mean must beat the random-entry null at this level
    min_positive_instrument_frac: float = 0.50   # of instruments, when the universe has two or more
    alpha: float = 0.05                     # for the power statement at registration
    power: float = 0.80
    n_boot: int = 5000
    seed: int = 42
    cluster_days: int = 7                   # trades closing in one such window share a cluster


@dataclass(frozen=True)
class KillRules:
    """Pre-declared, one-way. A killed spec goes to the graveyard and never returns."""
    max_drawdown_r: float = 15.0            # peak-to-trough on cumulative net R of the shadow tape
    sprt_alpha: float = 0.05                # Wald boundaries for H0: mean 0 against H1: declared net edge
    sprt_beta: float = 0.10
    min_trades_for_sequential: int = 30     # no sequential kill before this many closed trades
    cost_blowup_mult: float = 1.5           # measured mean cost per trade over declared cost
    min_trades_for_cost_kill: int = 20
    max_idle_days: int = 120                # no new closed trade for this long after the first
    max_shadow_days: int = 365              # expires into parked_insufficient_n if n_gate is not reached
    max_rejection_frac: float = 0.50        # share of entry orders refused (min lot, market closed)


@dataclass(frozen=True)
class NullConfig:
    n_runs: int = 300
    seed: int = 7
    hour_matched: bool = True               # lab protocol: hour-of-day matched controls
    same_side: bool = True                  # matched direction, so drift is not mistaken for timing


@dataclass(frozen=True)
class LabRef:
    """Where the lab registered this idea. The factory runs only what the lab froze."""
    experiment_id: str                      # E0xx, FP-x, or PROVISIONAL
    prereg_path: str                        # relative to the lab root
    prereg_sha256: str
    prereg_commit: str = ""
    frozen_at: str = ""                     # ISO UTC time of the freeze
    notes: str = ""


@dataclass(frozen=True)
class FactorySpec:
    spec_id: str
    idea_key: str                           # same idea across variants; drives the resurrection guard
    family: str                             # trend, mean_reversion, clock, event, cost_control, ...
    description: str
    lab: LabRef
    rule_id: str
    rule_params: dict
    rule_code_sha256: str
    universe: tuple                         # tuple of (symbol, timeframe)
    shadow_start: str                       # ISO UTC; only trades entering at or after this count
    declared_gross_edge_r: float
    expected_cost_r: float
    sigma_r: float
    n_gate: int
    cost_fingerprint: str                   # the harness cost-table fingerprint the spec was priced on
    risk_usd: float = 10.0
    warmup_bars: int = 300
    control_horizon_bars: int | None = None  # fixed horizon for the capped null; required by the lab
    target: str = "V1"
    target_params: dict = field(default_factory=dict)
    prior_tests: int = 0                    # earlier looks at this idea (lab ledger plus declared)
    accept_underpowered: bool = False
    source: str = ""                        # evidence status of the idea, in words
    gate: PromotionGate = field(default_factory=PromotionGate)
    kill: KillRules = field(default_factory=KillRules)
    null: NullConfig = field(default_factory=NullConfig)

    @property
    def declared_net_edge_r(self) -> float:
        return self.declared_gross_edge_r - self.expected_cost_r

    @property
    def symbols(self) -> tuple:
        return tuple(sorted({s for s, _ in self.universe}))

    @property
    def timeframes(self) -> tuple:
        return tuple(sorted({t for _, t in self.universe}))

    @property
    def shadow_start_epoch(self) -> int:
        return parse_utc(self.shadow_start)

    def to_dict(self) -> dict:
        d = asdict(self)
        d["universe"] = [list(u) for u in self.universe]
        return d

    def hash(self) -> str:
        return sha256_obj(self.to_dict())

    @classmethod
    def from_dict(cls, d: dict) -> "FactorySpec":
        d = dict(d)
        try:
            d["lab"] = LabRef(**d["lab"])
            d["gate"] = PromotionGate(**d.get("gate", {}))
            d["kill"] = KillRules(**d.get("kill", {}))
            d["null"] = NullConfig(**d.get("null", {}))
            d["universe"] = tuple((str(s), str(t)) for s, t in d["universe"])
            known = {f.name for f in fields(cls)}
            extra = set(d) - known
            if extra:
                raise SpecError(f"unknown spec field(s) {sorted(extra)}")
            return cls(**d)
        except (KeyError, TypeError) as exc:
            raise SpecError(f"malformed spec: {exc}") from exc

    @classmethod
    def from_json(cls, text: str) -> "FactorySpec":
        return cls.from_dict(json.loads(text))

    @classmethod
    def from_file(cls, path: str | Path) -> "FactorySpec":
        return cls.from_json(Path(path).read_text())


def validate_spec(spec: FactorySpec) -> list[str]:
    """Structural problems only. Returns a list of messages; empty means well formed."""
    p: list[str] = []
    if not SPEC_ID_RE.match(spec.spec_id):
        p.append("spec_id must look like SF-<letters, digits, - _ .>")
    if not spec.idea_key.strip():
        p.append("idea_key is empty")
    if not spec.description.strip() or len(spec.description.split()) < 5:
        p.append("description must state the frozen rule in words (at least five words)")
    if not spec.universe:
        p.append("universe is empty")
    for s, t in spec.universe:
        if t not in TIMEFRAMES:
            p.append(f"unknown timeframe {t!r} for {s}")
    if len(set(spec.universe)) != len(spec.universe):
        p.append("universe has duplicate (symbol, timeframe) entries")
    try:
        spec.shadow_start_epoch
    except Exception:
        p.append("shadow_start is not an ISO UTC time")
    if spec.lab.experiment_id.strip() == "":
        p.append("lab.experiment_id is empty (use PROVISIONAL when the lab has not numbered it)")
    if len(spec.lab.prereg_sha256) != 64:
        p.append("lab.prereg_sha256 must be a 64-character SHA-256")
    if not spec.lab.prereg_path:
        p.append("lab.prereg_path is empty")
    if spec.sigma_r <= 0:
        p.append("sigma_r must be positive")
    if spec.expected_cost_r < 0:
        p.append("expected_cost_r must not be negative")
    if spec.declared_net_edge_r <= 0:
        p.append("declared gross edge does not exceed the declared cost")
    elif spec.declared_gross_edge_r < spec.gate.cost_margin * spec.expected_cost_r:
        p.append(f"cost gate at registration: declared gross {spec.declared_gross_edge_r:.3f}R is below "
                 f"{spec.gate.cost_margin:g} x declared cost {spec.expected_cost_r:.3f}R")
    if spec.n_gate < 20:
        p.append("n_gate below 20 cannot support any test")
    if spec.risk_usd <= 0:
        p.append("risk_usd must be positive")
    if spec.warmup_bars < 1:
        p.append("warmup_bars must be at least 1")
    if not 0 < spec.gate.q < 1:
        p.append("gate.q must be in (0, 1)")
    if spec.target not in TARGETS:
        p.append(f"target must be one of {TARGETS}")
    if spec.prior_tests < 0:
        p.append("prior_tests must not be negative")
    if spec.control_horizon_bars is not None and spec.control_horizon_bars < 1:
        p.append("control_horizon_bars must be at least 1")
    if not spec.cost_fingerprint:
        p.append("cost_fingerprint is empty: the spec must say which cost table priced it")
    if spec.target == "V2":
        tp = spec.target_params
        classes = tp.get("event_classes") or []
        if not classes or any(c not in V2_EVENT_CLASSES for c in classes):
            p.append(f"V2 target needs target_params.event_classes drawn from {V2_EVENT_CLASSES}")
        if tp.get("mode") not in V2_MODES:
            p.append(f"V2 target needs target_params.mode in {V2_MODES}")
        for k in ("entry_offset_min", "hold_minutes"):
            if not isinstance(tp.get(k), (int, float)):
                p.append(f"V2 target needs numeric target_params.{k}")
        if not tp.get("calendar_sha256"):
            p.append("V2 target needs target_params.calendar_sha256 (the frozen calendar the rule was built on)")
    return p
