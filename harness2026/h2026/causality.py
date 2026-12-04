"""Prefix-parity (causality) gate.

Claim tested: the orders a strategy issues up to bar k-1 are byte-identical
whether it is run on the full series or on the series cut at k.

Two probes per cut point k:
  prefix   factory(data[:k]) run on data[:k]
           (catches whole-series precompute, centred windows, normalisation by
           full-sample statistics, and anything reading bars after the cut)
  perturb  factory(data') run on data' = data with the future (bars from k on)
           replaced by a shuffle of its own components (catches strategies whose
           result depends on how long the series is, or on the future's
           direction, even when truncation changes nothing they can see)

Cut points are the union of
  * evenly spaced cuts through the series,
  * ORDER-ANCHORED cuts: for a sample of orders the full run issued at bar j,
    cuts at j+1 (the order's own bar is the last one) and j (the order's bar is
    removed). A leak that only matters near a signal is invisible to random
    cuts but cannot hide from these.

A gate that issues no orders proves nothing; by default that FAILS ("vacuous").

What the gate does and does not promise (read before calling it "hard")
-----------------------------------------------------------------------
It is a blocking gate: a divergence stops the pipeline. Its power is statistical and
is stated, not assumed. Suppose a fraction p of the order BARS (distinct bars at which an order was issued) depend
on the future, and the k order-anchored cuts are a random sample of those orders. The
chance of missing the leak is about (1-p)^k, so k anchored cuts detect a leak of rate
p with probability `power` when

    k >= ln(1 - power) / ln(1 - p)        (99%: p=17.5% -> 24; 13% -> 34; 5% -> 90; 1% -> 459)

The default is adaptive: k is chosen for ``target_leak_rate`` (5%) at 99% power, and
if the strategy issues no more than k orders every order is anchored (exhaustive for
leaks that change an order the full run issues). Adjacent cuts are correlated and
leaks are not independent across orders, so the formula is an approximation, not a
proof. Leaks that only ADD an order the full run does not issue are probed by the
uniform cuts, not the anchored ones. Passing is necessary, not sufficient (README).
"""
from __future__ import annotations

import hashlib
import math
from dataclasses import dataclass, field

import numpy as np

from .costs import CostModel
from .data import BarData
from .engine import RunResult, StrategyFactory, run_engine
from .instruments import InstrumentSpec


class CausalityError(Exception):
    """The strategy failed the prefix-parity gate."""


def required_anchored_samples(leak_rate: float, power: float = 0.99) -> int:
    """Anchored cuts needed to catch, with probability ``power``, a leak that affects a
    fraction ``leak_rate`` of the orders (independence approximation)."""
    if not 0 < leak_rate < 1 or not 0 < power < 1:
        raise ValueError("leak_rate and power must be in (0, 1)")
    return int(math.ceil(math.log(1 - power) / math.log(1 - leak_rate)))


def detectable_leak_rate(k: int, power: float = 0.99) -> float:
    """Smallest leak rate that k random anchored cuts catch with probability ``power``."""
    if k <= 0:
        return 1.0
    return 1.0 - (1.0 - power) ** (1.0 / k)


@dataclass
class GateResult:
    passed: bool
    status: str                       # pass | fail | vacuous
    n_cuts: int
    n_orders_full: int
    divergences: list[dict] = field(default_factory=list)
    full_orders_sha256: str = ""
    modes: tuple[str, ...] = ("prefix", "perturb")
    symbol: str = ""
    n_anchored_orders: int = 0        # distinct orders used as anchors
    exhaustive: bool = False          # every order the full run issued was anchored
    detectable_leak_rate: float = float("nan")   # at 99% power, independence approximation
    target_leak_rate: float = float("nan")

    def power_statement(self) -> str:
        if self.exhaustive:
            return (f"all {self.n_anchored_orders} order bars anchored (exhaustive for leaks that change "
                    f"an order the full run issues)")
        return (f"{self.n_anchored_orders} anchored order bars (distinct bars with at least one order, "
                f"not individual orders): catches a leak affecting >= "
                f"{100 * self.detectable_leak_rate:.1f}% of order bars with 99% probability "
                f"(independence approximation, not a proof)")

    def summary(self) -> str:
        if self.status == "pass":
            return (f"GATE PASS: {self.n_cuts} cuts x {len(self.modes)} probes, "
                    f"{self.n_orders_full} orders on the full series, byte-identical "
                    f"(sha256 {self.full_orders_sha256[:12]}); {self.power_statement()}")
        if self.status == "vacuous":
            return "GATE FAIL (vacuous): the strategy issued no orders, so nothing was tested"
        d = self.divergences[0]
        return (f"GATE FAIL: {len(self.divergences)} divergent probe(s) found "
                f"({self.n_cuts * len(self.modes)} planned, stopped at the first when fail_fast); "
                f"first: {d['mode']} at cut {d['cut']} "
                f"(full had {d['n_full']} orders up to the cut, probe had {d['n_probe']}; "
                f"first differing line: {d['first_diff']!r})")

    def to_dict(self) -> dict:
        return {"passed": self.passed, "status": self.status, "n_cuts": self.n_cuts,
                "n_orders_full": self.n_orders_full, "n_divergent": len(self.divergences),
                "full_orders_sha256": self.full_orders_sha256, "modes": list(self.modes),
                "symbol": self.symbol, "n_anchored_orders": self.n_anchored_orders,
                "exhaustive": self.exhaustive,
                "detectable_leak_rate_99": self.detectable_leak_rate,
                "target_leak_rate": self.target_leak_rate,
                "power_statement": self.power_statement(),
                "first_divergence": self.divergences[0] if self.divergences else None}


def choose_cuts(n_bars: int, full: RunResult, *, n_uniform: int = 8, n_anchored: int | None = None,
                target_leak_rate: float = 0.05, power: float = 0.99, min_cut: int = 2,
                seed: int = 0) -> tuple[list[int], dict]:
    """Return (cuts, info). ``n_anchored`` None = adaptive (see module docstring)."""
    rng = np.random.default_rng(seed)
    cuts = {int(round(f * n_bars)) for f in np.linspace(0.15, 0.95, n_uniform)}
    idx = sorted({i for i, _, _ in full.order_log})
    k_req = n_anchored if n_anchored is not None else required_anchored_samples(target_leak_rate, power)
    k = min(k_req, len(idx))
    exhaustive = len(idx) <= k_req
    picks = idx if exhaustive else [idx[p] for p in rng.choice(len(idx), size=k, replace=False)]
    for j in picks:
        cuts.add(j + 1)
        cuts.add(j)
    out = sorted(c for c in cuts if min_cut <= c < n_bars)
    return out, dict(n_anchored_orders=len(picks), exhaustive=exhaustive,
                     detectable_leak_rate=detectable_leak_rate(len(picks), power),
                     target_leak_rate=target_leak_rate)


def _perturb_future(data: BarData, cut: int, seed: int) -> BarData:
    """Replace every bar from ``cut`` on by a random re-ordering of the future's own
    bar components (gap, high, low, close as log ratios), rebuilt from the close of
    bar cut-1. Bars before ``cut`` are untouched; OHLC stays valid. A rescaling would
    keep the sign of every bar, so a leak that only reads the future's direction
    would survive it; shuffling the components does not."""
    n = len(data)
    if cut >= n:
        return data
    o, h, l, c = data.open, data.high, data.low, data.close
    prev = np.concatenate([[c[0]], c[:-1]])
    comp = np.stack([np.log(o / prev), np.log(h / o), np.log(l / o), np.log(c / o)], axis=1)
    rng = np.random.default_rng(seed)
    fut = comp[cut:][rng.permutation(n - cut)]
    no, nh, nl, nc = o.copy(), h.copy(), l.copy(), c.copy()
    last = c[cut - 1]
    for k in range(n - cut):
        g, u, d, r = fut[k]
        op = last * np.exp(g)
        i = cut + k
        no[i], nh[i], nl[i], nc[i] = op, op * np.exp(u), op * np.exp(d), op * np.exp(r)
        last = nc[i]
    nh = np.maximum.reduce([nh, no, nc])
    nl = np.minimum.reduce([nl, no, nc])
    vol = data.volume.copy()
    vol[cut:] = rng.permutation(vol[cut:])
    return data.replace_arrays(open=no, high=nh, low=nl, close=nc, volume=vol)


def _first_diff(a: bytes, b: bytes) -> str:
    la, lb = a.decode().split("\n"), b.decode().split("\n")
    for x, y in zip(la, lb):
        if x != y:
            return f"full={x} | probe={y}"
    if len(la) != len(lb):
        longer, who = (la, "full") if len(la) > len(lb) else (lb, "probe")
        return f"{who} has extra line: {longer[min(len(la), len(lb))]}"
    return ""


def prefix_parity(factory: StrategyFactory, data: BarData, spec: InstrumentSpec,
                  costs: CostModel | None = None, *, risk_usd: float = 10.0,
                  n_uniform: int = 8, n_anchored: int | None = None,
                  target_leak_rate: float = 0.05, power: float = 0.99,
                  modes=("prefix", "perturb"), seed: int = 0, allow_vacuous: bool = False,
                  full: RunResult | None = None, fail_fast: bool = True) -> GateResult:
    costs = costs or CostModel()
    if full is None:
        full = run_engine(data, factory(data), spec, costs, risk_usd=risk_usd)
    full_bytes = full.order_bytes()
    sha = hashlib.sha256(full_bytes).hexdigest()
    if not full.order_log and not allow_vacuous:
        return GateResult(False, "vacuous", 0, 0, [], sha, tuple(modes), data.symbol)
    cuts, info = choose_cuts(len(data), full, n_uniform=n_uniform, n_anchored=n_anchored,
                             target_leak_rate=target_leak_rate, power=power, seed=seed)
    div: list[dict] = []
    for cut in cuts:
        ref = full.order_bytes(upto_index=cut - 1)
        n_ref = ref.count(b"\n") + 1 if ref else 0
        for mode in modes:
            if mode == "prefix":
                sub = data.prefix(cut)
                res = run_engine(sub, factory(sub), spec, costs, risk_usd=risk_usd)
                got = res.order_bytes(upto_index=cut - 1)
            else:
                pert = _perturb_future(data, cut, seed + cut)
                res = run_engine(pert, factory(pert), spec, costs, risk_usd=risk_usd)
                got = res.order_bytes(upto_index=cut - 1)
            if got != ref:
                div.append({"cut": cut, "mode": mode, "n_full": n_ref,
                            "n_probe": got.count(b"\n") + 1 if got else 0,
                            "first_diff": _first_diff(ref, got)})
                if fail_fast:
                    break
        if div and fail_fast:
            break
    passed = not div
    return GateResult(passed, "pass" if passed else "fail", len(cuts), len(full.order_log),
                      div, sha, tuple(modes), data.symbol, **info)


def require_causal(factory: StrategyFactory, data: BarData, spec: InstrumentSpec,
                   costs: CostModel | None = None, **kw) -> GateResult:
    res = prefix_parity(factory, data, spec, costs, **kw)
    if not res.passed:
        raise CausalityError(res.summary())
    return res
