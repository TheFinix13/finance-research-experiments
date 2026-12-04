"""Synthetic bars, a test rule with a planted edge, and a spec builder for the factory tests."""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pandas as pd

from h2026.costs import CostModel
from h2026.data import TF_SECONDS, BarData
from h2026.engine import Bar, Context, Order, Strategy
from h2026.instruments import HOURS_24_7, get_spec

from strategy_factory.canon import sha256_file
from strategy_factory.rules import register_rule, rule_hash
from strategy_factory.runner import cost_fingerprint
from strategy_factory.spec import FactorySpec, LabRef, KillRules, NullConfig, PromotionGate

T0 = int(pd.Timestamp("2024-01-02", tz="UTC").timestamp())
ISPEC = get_spec("EURUSD").with_(hours=HOURS_24_7)
ISPECS = {"EURUSD": ISPEC}


def costs_small() -> CostModel:
    return CostModel(spread_tables={"EURUSD": {h: 0.4 for h in range(24)}}, slippage_pips={"EURUSD": 0.0})


def ar1_bars(n: int, rho: float, seed: int = 0, tf: str = "H1", symbol: str = "EURUSD",
             vol: float = 0.0012, start: float = 1.10, t0: int = T0) -> BarData:
    """Returns follow AR(1) with coefficient ``rho`` (rho = 0 is a plain random walk)."""
    rng = np.random.default_rng(seed)
    e = rng.normal(0, vol, n)
    r = np.zeros(n)
    for i in range(n):
        r[i] = e[i] + (rho * r[i - 1] if i else 0.0)
    c = start * np.exp(np.cumsum(r))
    o = np.concatenate([[start], c[:-1]])
    rng2 = np.random.default_rng(seed + 10_000)
    hi = np.maximum(o, c) * (1 + np.abs(rng2.normal(0, vol / 3, n)))
    lo = np.minimum(o, c) * (1 - np.abs(rng2.normal(0, vol / 3, n)))
    step = TF_SECONDS[tf]
    return BarData(symbol, tf, step, np.arange(n, dtype=np.int64) * step + t0, o, hi, lo, c, np.full(n, 100.0))


class MomentumOne(Strategy):
    """Follow the sign of the last closed bar for one bar. Wide stop. Causal."""
    strategy_id = "momentum_one"

    def __init__(self, stop_mult: float = 3.0, atr_n: int = 14):
        super().__init__(stop_mult=stop_mult, atr_n=atr_n)
        self.sm, self.an = stop_mult, atr_n

    def on_bar(self, bar: Bar, ctx: Context):
        if ctx.position is not None:
            return Order.close("one_bar")
        h = ctx.history
        n = len(h)
        if n < self.an + 1 or bar.close == bar.open:
            return None
        pc = h.close[n - 1 - self.an:n - 1]
        tr = np.maximum(h.high[n - self.an:n], pc) - np.minimum(h.low[n - self.an:n], pc)
        atr = float(tr.mean())
        return Order.enter(1 if bar.close > bar.open else -1, self.sm * atr, tag="mom1")


@register_rule("test_momentum_one", deps=(MomentumOne,))
def _build_mom(params: dict):
    return lambda data: MomentumOne(**params)


class Leaky(Strategy):
    """Deliberately reads the next bar from the full series it was built on."""
    strategy_id = "leaky"

    def __init__(self, data: BarData):
        super().__init__()
        self.d = data

    def on_bar(self, bar: Bar, ctx: Context):
        if ctx.position is not None:
            return Order.close("x")
        j = bar.index + 1
        if j >= len(self.d):
            return None
        up = self.d.close[j] > self.d.open[j]
        return Order.enter(1 if up else -1, 0.005, tag="leak")


@register_rule("test_leaky", deps=(Leaky,))
def _build_leaky(params: dict):
    return lambda data: Leaky(data)


def make_lab(tmp: Path, experiment_id: str = "E901") -> tuple[Path, str]:
    """A tiny fake lab root with a pre-registration file and an EXPERIMENTS.md row."""
    lab = tmp / "lab"
    lab.mkdir(parents=True, exist_ok=True)
    pre = lab / "PREREG.md"
    pre.write_text("Frozen: follow the sign of the last bar for one bar on EURUSD H1.\n")
    (lab / "EXPERIMENTS.md").write_text(f"| ID | Name |\n|---|---|\n| {experiment_id} | test |\n")
    return lab, sha256_file(pre)


SHADOW_BAR = 400


def make_spec(lab_sha: str, *, spec_id="SF-T001", idea_key="mom1", rule_id="test_momentum_one", params=None,
              n_gate=150, gross=0.075, cost=0.012, sigma=0.26, shadow_idx=SHADOW_BAR, costs=None,
              target="V1", target_params=None, universe=(("EURUSD", "H1"),), experiment_id="E901",
              prior_tests=0, gate=None, kill=None, null=None, accept_underpowered=False,
              horizon=None, shadow_start_epoch=None) -> FactorySpec:
    costs = costs or costs_small()
    syms = sorted({s for s, _ in universe})
    start = shadow_start_epoch if shadow_start_epoch is not None else T0 + shadow_idx * 3600
    return FactorySpec(
        spec_id=spec_id, idea_key=idea_key, family="momentum_test", target=target,
        description="Follow the sign of the last closed bar for exactly one bar.",
        lab=LabRef(experiment_id, "PREREG.md", lab_sha, "abc1234", "2023-12-31T00:00:00Z"),
        rule_id=rule_id, rule_params=params or {"stop_mult": 3.0, "atr_n": 14}, rule_code_sha256=rule_hash(rule_id),
        universe=tuple(universe), shadow_start=pd.Timestamp(start, unit="s", tz="UTC").strftime("%Y-%m-%dT%H:%M:%SZ"),
        declared_gross_edge_r=gross, expected_cost_r=cost, sigma_r=sigma, n_gate=n_gate,
        cost_fingerprint=cost_fingerprint(costs, syms, ISPECS), warmup_bars=60, control_horizon_bars=1,
        target_params=target_params or {}, prior_tests=prior_tests, accept_underpowered=accept_underpowered,
        gate=gate or PromotionGate(n_boot=1500, min_mean_net_r=0.03), kill=kill or KillRules(), null=null or NullConfig(n_runs=60),
        source="synthetic test idea")


def now_before(spec_start: int) -> int:
    return spec_start - 86400


class World:
    """A factory over synthetic bars with a ready lab root. ``step(k)`` reveals bars up to index k."""

    def __init__(self, tmp: Path, *, rho=0.35, seed=3, n_bars=1600, history_bars=SHADOW_BAR, **spec_kw):
        from strategy_factory.feeds import MemoryFeed
        from strategy_factory.pipeline import Factory, FactoryConfig
        from strategy_factory.store import FactoryStore
        self.tmp = Path(tmp)
        self.lab, self.sha = make_lab(self.tmp)
        self.bars = ar1_bars(n_bars, rho, seed=seed)
        self.store = FactoryStore(self.tmp / "state")
        self.costs = costs_small()
        cfg = FactoryConfig(lab_root=str(self.lab), forward_from="2000-01-01T00:00:00Z",
                            gate_kwargs={"n_uniform": 2, "n_anchored": 6})
        self.factory = Factory(self.store, MemoryFeed({("EURUSD", "H1"): self.bars}), self.costs, config=cfg,
                               history_feed=MemoryFeed({("EURUSD", "H1"): self.bars.slice(0, history_bars)}),
                               ispecs=ISPECS)
        self.spec = make_spec(self.sha, costs=self.costs, **spec_kw)
        self.sid = self.spec.spec_id
        self.now0 = now_before(self.spec.shadow_start_epoch)

    def as_of(self, k: int) -> int:
        return int(self.bars.time[k]) + 3600

    def start(self):
        r = self.factory.register(self.spec, now=self.now0)
        assert r.ok, r.problems
        a = self.factory.admit(self.sid, now=self.now0)
        assert a["admitted"], a
        return self

    def step(self, k: int):
        t = self.as_of(k)
        return self.factory.cycle(self.sid, as_of=t, now=t)
