"""v1 zone detector, copied READ-ONLY as a test fixture, plus a causal rewrite.

Source of the copy: multi-pair-trading-agent, `main`, HEAD 631016258a3c, file
agent/detectors/zones.py, functions `detect_zones` (lines 256 to 330 at that
commit), `_mark_mitigated` (544 to 564), `_dedupe` (567 to 582) and
`fresh_zones` (603 to 626). Logic is unchanged; only the types are simplified
(bars are small objects, direction is +1/-1). Nothing here imports the agent.

The two look-ahead channels (Part 3 of the overhaul, and the product branch's
2026-08-04 prefix-parity audit):
  L1  impulse validity uses a median of bodies CENTRED on the impulse bar, so
      up to 100 future bars vote on whether the zone exists;
  L2  `created_bar_index` is the BASE candle, 1 to 3 bars BEFORE the impulse,
      and `fresh_zones` offers the zone from the next bar on, so an entry can
      be taken before the impulse candle that creates the zone has printed.

``V1ZoneFade`` is NOT the v1 strategy. It is the smallest rule that consumes
the leaky detector the way v1's harness did (precompute on the whole series,
then query by bar index) so the gate has something real to catch.
``CausalZoneFade`` is the same rule on a causal detector (trailing median,
zone usable only from its impulse bar's close).
"""
from __future__ import annotations

import statistics
from dataclasses import dataclass

from h2026.data import BarData
from h2026.engine import Bar, Context, Order, Strategy

PIP = 0.0001


@dataclass
class ZBar:
    open: float
    high: float
    low: float
    close: float

    @property
    def body(self) -> float:
        return abs(self.close - self.open)

    @property
    def is_bullish(self) -> bool:
        return self.close >= self.open


@dataclass
class Zone:
    direction: int            # +1 demand, -1 supply
    top: float
    bottom: float
    created_bar_index: int    # the BASE candle in v1
    impulse_bar_index: int
    mitigated: bool = False
    mitigated_bar_index: int | None = None


def to_zbars(d: BarData) -> list[ZBar]:
    return [ZBar(*r) for r in zip(d.open.tolist(), d.high.tolist(), d.low.tolist(),
                                  d.close.tolist())]


# --------------------------------------------------------------------- v1, as copied
def detect_zones_v1(bars: list[ZBar], min_impulse_pips: float = 30.0, base_lookback: int = 3,
                    median_window: int = 200) -> list[Zone]:
    zones: list[Zone] = []
    if len(bars) < base_lookback + 1:
        return zones
    body_series = [b.body for b in bars]
    half = median_window // 2
    for i in range(base_lookback, len(bars)):
        impulse = bars[i]
        if impulse.body / PIP < min_impulse_pips:
            continue
        lo = max(0, i - half)
        hi = min(len(body_series), i + half + 1)          # L1: window centred on i
        local = body_series[lo:hi]
        median_body = statistics.median(local) if local else 0.0
        if impulse.body < 2 * median_body:
            continue
        base_window = bars[i - base_lookback: i]
        base = min(base_window, key=lambda b: b.body)
        zones.append(Zone(
            direction=+1 if impulse.is_bullish else -1,
            top=max(base.high, base.open, base.close),
            bottom=min(base.low, base.open, base.close),
            created_bar_index=i - base_lookback + base_window.index(base),   # L2
            impulse_bar_index=i))
    _mark_mitigated(zones, bars)
    return _dedupe(zones)


def _mark_mitigated(zones: list[Zone], bars: list[ZBar]) -> None:
    for z in zones:
        for j in range(z.created_bar_index + 5, len(bars)):
            b = bars[j]
            if (z.direction == 1 and b.close < z.bottom) or (z.direction == -1 and b.close > z.top):
                z.mitigated, z.mitigated_bar_index = True, j
                break


def _dedupe(zones: list[Zone]) -> list[Zone]:
    out: list[Zone] = []
    for z in zones:
        if not any(z.direction == o.direction and abs(z.top - o.top) < 0.0005
                   and abs(z.bottom - o.bottom) < 0.0005 for o in out):
            out.append(z)
    return out


def fresh_zones_v1(zones: list[Zone], at_index: int) -> list[Zone]:
    """v1: a zone is available from the bar after its BASE candle (L2)."""
    out = []
    for z in zones:
        if z.created_bar_index >= at_index:
            continue
        if z.mitigated and z.mitigated_bar_index is not None and z.mitigated_bar_index < at_index:
            continue
        out.append(z)
    return out


# --------------------------------------------------------------------- strategies
def _signal(bar: Bar, z: Zone) -> Order | None:
    """Touch rule: price trades into the zone and closes back out of the wrong side."""
    if z.direction == 1 and bar.low <= z.top and bar.close >= z.bottom:
        sd = (bar.close - z.bottom) + 5 * PIP
        return Order.enter(+1, sd, 1.5 * sd, tag="zone_long")
    if z.direction == -1 and bar.high >= z.bottom and bar.close <= z.top:
        sd = (z.top - bar.close) + 5 * PIP
        return Order.enter(-1, sd, 1.5 * sd, tag="zone_short")
    return None


class V1ZoneFade(Strategy):
    """Leaky: zones precomputed on the whole series handed to the constructor."""
    strategy_id = "v1_zone_fade_leaky_detector"

    def __init__(self, data: BarData):
        super().__init__()
        self.zones = detect_zones_v1(to_zbars(data))
        self.pre_impulse_orders = 0
        self.orders = 0

    def on_bar(self, bar: Bar, ctx: Context):
        if ctx.position is not None:
            return None
        for z in fresh_zones_v1(self.zones, bar.index):
            o = _signal(bar, z)
            if o is not None:
                self.orders += 1
                if bar.index < z.impulse_bar_index:      # the impulse has not printed yet
                    self.pre_impulse_orders += 1
                return o
        return None


class CausalZoneFade(Strategy):
    """Causal: trailing median of the 200 PAST bodies, zone usable only after its
    impulse bar has closed. Built incrementally, needs nothing but the bars so far."""
    strategy_id = "zone_fade_causal_detector"

    def __init__(self, data: BarData | None = None, min_impulse_pips: float = 30.0,
                 base_lookback: int = 3, median_window: int = 200):
        super().__init__(min_impulse_pips=min_impulse_pips)
        self.min_imp, self.bl, self.mw = min_impulse_pips, base_lookback, median_window
        self.zones: list[Zone] = []

    def on_bar(self, bar: Bar, ctx: Context):
        h, i = ctx.history, bar.index
        # 1. a new zone, knowable now because bar i has closed
        if i >= self.bl and abs(bar.close - bar.open) / PIP >= self.min_imp:
            past = abs(h.close[max(0, i - self.mw):i] - h.open[max(0, i - self.mw):i])
            med = statistics.median(past.tolist()) if len(past) else 0.0
            if abs(bar.close - bar.open) >= 2 * med:
                idx = range(i - self.bl, i)
                k = min(idx, key=lambda j: abs(h.close[j] - h.open[j]))
                self.zones.append(Zone(+1 if bar.close >= bar.open else -1,
                                       max(h.high[k], h.open[k], h.close[k]),
                                       min(h.low[k], h.open[k], h.close[k]), k, i))
        # 2. retire mitigated zones (close through)
        for z in self.zones:
            if not z.mitigated and i > z.impulse_bar_index and \
                    ((z.direction == 1 and bar.close < z.bottom) or
                     (z.direction == -1 and bar.close > z.top)):
                z.mitigated = True
        if ctx.position is not None:
            return None
        for z in self.zones:
            if z.mitigated or i <= z.impulse_bar_index:   # not on the impulse bar itself
                continue
            o = _signal(bar, z)
            if o is not None:
                return o
        return None
