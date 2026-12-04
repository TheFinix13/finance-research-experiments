"""Example and control strategies.

``Breakout`` is the trivial demo rule (N-bar Donchian breakout, ATR stop,
opposite-channel exit). ``LeakyPeek`` is the deliberate counter-example: it
reads bar t+1 from the full series it was built on, so the gate must fail it.
"""
from __future__ import annotations

import numpy as np

from .data import BarData
from .engine import Bar, Context, Order, Strategy


class Breakout(Strategy):
    """Go long when the close exceeds the highest high of the previous ``lookback``
    bars, short on the mirror; stop ``atr_mult`` x ATR(``atr_n``); exit when the close
    crosses the opposite ``exit_lookback``-bar channel. Uses closed bars only."""
    strategy_id = "breakout"

    def __init__(self, lookback: int = 20, exit_lookback: int = 10,
                 atr_n: int = 14, atr_mult: float = 2.0):
        super().__init__(lookback=lookback, exit_lookback=exit_lookback,
                         atr_n=atr_n, atr_mult=atr_mult)
        self.lb, self.xb, self.an, self.am = lookback, exit_lookback, atr_n, atr_mult

    def on_bar(self, bar: Bar, ctx: Context):
        h = ctx.history
        n = len(h)
        need = max(self.lb, self.xb, self.an) + 1
        if n < need:
            return None
        hi, lo, cl = h.high, h.low, h.close
        if ctx.position is None:
            prev_hi = hi[n - 1 - self.lb:n - 1].max()
            prev_lo = lo[n - 1 - self.lb:n - 1].min()
            pc = cl[n - 1 - self.an:n - 1]
            tr = np.maximum(hi[n - self.an:n], pc) - np.minimum(lo[n - self.an:n], pc)
            atr = float(tr.mean())
            if atr <= 0:
                return None
            if bar.close > prev_hi:
                return Order.enter(+1, self.am * atr, tag="brk_long")
            if bar.close < prev_lo:
                return Order.enter(-1, self.am * atr, tag="brk_short")
            return None
        pos = ctx.position
        if pos.side > 0 and bar.close < lo[n - 1 - self.xb:n - 1].min():
            return Order.close("exit_long")
        if pos.side < 0 and bar.close > hi[n - 1 - self.xb:n - 1].max():
            return Order.close("exit_short")
        return None


class LeakyPeek(Strategy):
    """DELIBERATELY LEAKY. Built on the full series; at bar t it reads bar t+1's
    close and buys if the next bar closes up by more than ``thr`` x ATR-ish range.
    A causal gate must fail it (the orders change when the future is cut off)."""
    strategy_id = "leaky_peek_t_plus_1"

    def __init__(self, data: BarData, thr: float = 0.0):
        super().__init__(thr=thr)
        self._full_close = data.close.copy()
        self._full_open = data.open.copy()
        self.thr = thr

    def on_bar(self, bar: Bar, ctx: Context):
        t = bar.index
        if ctx.position is not None:
            return Order.close("flatten")
        if t + 1 >= len(self._full_close):
            return None
        nxt = self._full_close[t + 1] - self._full_open[t + 1]      # the future
        rng = float(np.mean(np.abs(np.diff(self._full_close[max(0, t - 20):t + 1])))) \
            if t > 2 else 0.0
        if rng <= 0:
            return None
        if nxt > self.thr * rng:
            return Order.enter(+1, 3 * rng, tag="peek_long")
        if nxt < -self.thr * rng:
            return Order.enter(-1, 3 * rng, tag="peek_short")
        return None


class WholeSeriesZScore(Strategy):
    """DELIBERATELY LEAKY in a quieter way: normalises closes by the mean and sd of
    the WHOLE series it was built on, a common precompute habit. Long above +1 sd."""
    strategy_id = "leaky_whole_series_zscore"

    def __init__(self, data: BarData, z: float = 1.0):
        super().__init__(z=z)
        self.mu, self.sd, self.z = float(data.close.mean()), float(data.close.std()), z

    def on_bar(self, bar: Bar, ctx: Context):
        if ctx.position is not None:
            if abs(bar.close - self.mu) < 0.2 * self.sd:
                return Order.close("revert")
            return None
        rng = float(np.mean(ctx.history.high[-20:] - ctx.history.low[-20:]))
        if rng <= 0:
            return None
        zc = (bar.close - self.mu) / self.sd
        if zc > self.z:
            return Order.enter(-1, 3 * rng, tag="z_short")
        if zc < -self.z:
            return Order.enter(+1, 3 * rng, tag="z_long")
        return None


class ScriptedEntries(Strategy):
    """Replays entries from a script: {bar_index: (side, stop_d, target_d, max_hold)}.

    Used by the monkey and coin-flip controls. ``max_hold`` is the number of
    bars after which the position is closed at the next open (None = never).
    The script is keyed by the bar whose CLOSE issues the order."""
    strategy_id = "scripted_entries"

    def __init__(self, script: dict[int, tuple[int, float, float | None, int | None]],
                 tag: str = "scripted", max_trades: int | None = None):
        super().__init__(n=len(script))
        self.script = script
        self.tag = tag
        self.max_trades = max_trades
        self._issued = 0
        self._hold: int | None = None

    def on_bar(self, bar: Bar, ctx: Context):
        pos = ctx.position
        if pos is not None:
            if self._hold is not None and pos.bars_held + 1 >= self._hold:
                return Order.close("max_hold")
            return None
        item = self.script.get(bar.index)
        if item is None:
            return None
        if self.max_trades is not None and self._issued >= self.max_trades:
            return None
        self._issued += 1
        side, sd, td, mh = item
        self._hold = mh
        return Order.enter(side, sd, td, tag=self.tag)
