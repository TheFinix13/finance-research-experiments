"""Pre-declared kill rules. One-way: a killed spec never runs again.

Each rule is in the spec (and so in its hash) before the first forward trade. A rule can only
remove a candidate; none can promote one. Promotion happens at one point, the gate on the first
``n_gate`` trades, and these rules do not touch that gate's arithmetic.

Rules, in the order they are checked:
  tape_integrity   a checkpoint's recorded hash no longer matches the tape on disk
  drawdown         peak-to-trough on cumulative net R reaches ``max_drawdown_r``
  sequential       Wald SPRT of H0 (mean 0) against H1 (the declared net edge) crosses the H0 boundary
  cost_blowup      measured mean cost per trade exceeds ``cost_blowup_mult`` x the declared cost
  rejections       too large a share of entry orders refused (minimum lot, market closed)
  idle             no new closed trade for ``max_idle_days`` after the first
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from .stats import max_drawdown, mean_sd, sprt_bounds, sprt_llr

DAY = 86400


@dataclass(frozen=True)
class KillHit:
    rule: str
    detail: str

    def to_dict(self) -> dict:
        return {"rule": self.rule, "detail": self.detail}


def check_kill(spec, rows: list[dict], *, now: int, rejection_frac: float = 0.0, n_orders: int = 0,
               tape_ok: bool = True, tape_msg: str = "") -> list[KillHit]:
    k = spec.kill
    hits: list[KillHit] = []
    if not tape_ok:
        hits.append(KillHit("tape_integrity", tape_msg))
    shadow = sorted((r for r in rows if r["source"] == "shadow"), key=lambda r: r["exit_time"])
    net = [r["net_R"] for r in shadow]
    if net:
        dd = max_drawdown(net)
        if dd >= k.max_drawdown_r:
            hits.append(KillHit("drawdown", f"drawdown {dd:.2f}R reached the limit {k.max_drawdown_r:g}R "
                                            f"after {len(net)} trades"))
    if len(net) >= k.min_trades_for_sequential:
        delta = spec.declared_net_edge_r
        _, sd = mean_sd(net)
        sigma = max(spec.sigma_r, sd)
        llr = sprt_llr(net, delta, sigma)
        lower, _ = sprt_bounds(k.sprt_alpha, k.sprt_beta)
        if llr <= lower:
            m, _ = mean_sd(net)
            hits.append(KillHit("sequential", f"SPRT log-ratio {llr:.2f} at or below {lower:.2f} after "
                                              f"{len(net)} trades (mean net {m:+.3f}R against declared {delta:+.3f}R)"))
    demo = [r for r in rows if r["source"] == "demo"]
    cost_rows, label = (demo, "demo fills") if len(demo) >= k.min_trades_for_cost_kill else (shadow, "shadow replay")
    if len(cost_rows) >= k.min_trades_for_cost_kill and spec.expected_cost_r > 0:
        c = float(np.mean([r["cost_R"] for r in cost_rows]))
        if c > k.cost_blowup_mult * spec.expected_cost_r:
            hits.append(KillHit("cost_blowup", f"measured cost {c:.3f}R per trade on {label} exceeds "
                                               f"{k.cost_blowup_mult:g} x declared {spec.expected_cost_r:.3f}R"))
    if n_orders + 0 >= 10 and rejection_frac >= k.max_rejection_frac:
        hits.append(KillHit("rejections", f"{rejection_frac:.0%} of entry orders were refused "
                                          f"(limit {k.max_rejection_frac:.0%})"))
    if shadow:
        idle = (now - shadow[-1]["exit_time"]) / DAY
        if idle >= k.max_idle_days:
            hits.append(KillHit("idle", f"no closed trade for {idle:.0f} days (limit {k.max_idle_days})"))
    return hits


def expired(spec, rows: list[dict], *, now: int, shadow_started: int) -> bool:
    """True when ``max_shadow_days`` have passed since the shadow started and n_gate was not reached."""
    n = sum(1 for r in rows if r["source"] == "shadow")
    return n < spec.n_gate and (now - shadow_started) / DAY >= spec.kill.max_shadow_days
