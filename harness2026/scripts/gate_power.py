"""Measure the gate's detection rate against known leak rates (synthetic series).

A strategy issues an order every 6th bar; a fraction p of those orders (chosen by a fixed
hash of the bar index, so the same in every prefix) is decided by the NEXT bar's direction,
the rest by the past. For each p the gate runs at its default (target 5 per cent at 99 per cent)
on 20 different random-walk series; the table shows how often it fails the strategy.
"""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

import numpy as np
from conftest import walk_bars
from h2026 import Order, Strategy, get_spec, prefix_parity
from h2026.causality import detectable_leak_rate, required_anchored_samples
from h2026.instruments import HOURS_24_7


def _u(i):
    """Fixed pseudo-random number in [0, 1) for a bar index (same in every prefix)."""
    return ((i * 2654435761) % 2**32) / 2**32


class LeakRate(Strategy):
    def __init__(self, data, p):
        super().__init__(p=p)
        self.c, self.p = data.close.copy(), p

    def on_bar(self, bar, ctx):
        if ctx.position is not None:
            return Order.close() if ctx.position.bars_held >= 2 else None
        if bar.index % 6 or bar.index < 3:
            return None
        leaks = _u(bar.index) < self.p
        if leaks and bar.index + 1 < len(self.c):
            up = self.c[bar.index + 1] > bar.close
        else:
            up = bar.close > ctx.history.close[-3]
        return Order.enter(1 if up else -1, 0.02)


spec = get_spec("EURUSD").with_(hours=HOURS_24_7)
print("gate default: target leak 5% at 99% power ->", required_anchored_samples(0.05), "anchored samples "
      f"(detectable rate with 90: {100 * detectable_leak_rate(90):.2f}%)")
print("series: 20 random walks of 1500 H4 bars; ~250 enters and ~250 closes each. p = share of ENTRY orders whose\n"
      "direction is read from the next bar (about half of those would have gone the same way anyway).\n")
print(f"{'p':>6} {'leaking enters, % of orders':>22} {'gate fails the strategy':>26}")
for p in (0.01, 0.02, 0.05, 0.10, 0.20):
    caught, leak_n = 0, []
    for seed in range(20):
        d = walk_bars(1500, seed=100 + seed, tf="H4", vol=0.004)
        g = prefix_parity(lambda x: LeakRate(x, p), d, spec, risk_usd=200, seed=seed)
        caught += (not g.passed)
        leak_n.append(sum(1 for i in range(6, 1500, 6) if _u(i) < p) / max(1, g.n_orders_full) * 100)
    print(f"{p:>6.2f} {np.mean(leak_n):>22.2f} {caught:>20d} / 20", flush=True)
