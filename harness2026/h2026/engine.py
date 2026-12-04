"""Event-driven bar-by-bar engine.

Contract
--------
A strategy receives ONE closed bar at a time through ``on_bar(bar, ctx)`` and
returns orders for the NEXT bar's open. The engine never hands a strategy a
bar it has not yet closed: ``ctx.history`` is a window onto a buffer that is
filled one bar per step, so rows after the current bar do not exist in memory.

Fill rules (bars are BID; ask = bid + spread; spread from the cost model, by hour)
-------------------------------------------------------------------------------
Levels are anchored to the quote the order fills at, so the stop is exactly
``stop_distance`` from the fill (before slippage) on both sides:
    long   buys at the ask A = open + spread;  S = A - d,  T = A + td
           stop and target trigger on the BID (candle low and high)
    short  sells at the bid B = open;          S = B + d,  T = B - td
           stop and target trigger on the ASK (candle high + spread, low + spread)
Entry slippage is added against the trade on top (long pays A + slip, short gets B - slip).
Inside a bar (the entry bar included), with the trigger quote q (bid for longs, ask for shorts):
    open beyond the stop (q_open <= S long, >= S short)    gap: exit at the OPEN quote
    open beyond the target                                  gap: exit at the OPEN quote
    bar can reach both stop and target                      the STOP wins (tie against us)
    stop reached  -> exit at S (+ slippage against us)      target reached -> exit at T
Exit fills: long sells at the bid level (minus slippage on stops and market exits);
short buys at the ask level (plus slippage on stops and market exits). Targets are limit
orders: no slippage, no price improvement beyond a gap through the level.
Each round trip pays exactly one spread: longs at entry (the ask), shorts at exit (the ask).
``modify`` levels are absolute prices in the trigger quote of the position (bid for a
long, ask for a short).

Accounting: gross = side * (bid-equivalent exit - bid open) (pure chart move);
net = gross - spread - slippage + swap - commission, to rounding, trade by trade.
``R`` = USD / (lots * stop_distance * value per price unit), the budget at the stop.
A stop-out therefore loses 1 R plus slippage (spread is inside the fill-anchored stop),
and gross R on a stop-out is 1 R less the spread.

Swap: an exit inside a bar has no known time. ``swap_usd`` assumes the bar CLOSE (upper
bound on the charge for a long with negative carry); ``swap_lo_usd`` assumes the bar OPEN
(lower bound). Reports show net R at both bounds.

Position sizing happens at the fill: lots = floor(risk_usd / loss per lot at
the stop) to the lot step; an order whose minimum lot exceeds the budget is
REFUSED (logged, never rounded up). One position at a time per run.
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field, asdict
from typing import Callable, NamedTuple

import numpy as np

from .costs import CostModel
from .data import BarData
from .instruments import InstrumentSpec, LotBelowMinimum, lots_for_risk


class Bar(NamedTuple):
    index: int
    time: int          # epoch seconds, bar open
    open: float
    high: float
    low: float
    close: float
    volume: float


@dataclass(frozen=True)
class Order:
    """kind: 'enter' | 'close' | 'modify'. Distances are in PRICE units."""
    kind: str
    side: int = 0                      # +1 long, -1 short (enter)
    stop_distance: float | None = None
    target_distance: float | None = None
    risk_usd: float | None = None      # None -> engine default
    new_stop: float | None = None      # modify: absolute chart level
    new_target: float | None = None
    tag: str = ""

    @staticmethod
    def enter(side: int, stop_distance: float, target_distance: float | None = None,
              risk_usd: float | None = None, tag: str = "") -> "Order":
        if side not in (1, -1):
            raise ValueError("side must be +1 or -1")
        return Order("enter", side, float(stop_distance),
                     None if target_distance is None else float(target_distance),
                     risk_usd, None, None, tag)

    @staticmethod
    def close(tag: str = "") -> "Order":
        return Order("close", tag=tag)

    @staticmethod
    def modify(stop: float | None = None, target: float | None = None, tag: str = "") -> "Order":
        return Order("modify", new_stop=stop, new_target=target, tag=tag)

    def to_json(self) -> str:
        return json.dumps(asdict(self), sort_keys=True)


@dataclass(frozen=True)
class Position:
    side: int
    lots: float
    entry_index: int
    entry_time: int
    entry_chart: float
    stop: float | None
    target: float | None
    bars_held: int


class BarHistory:
    """Growing window onto the bars seen so far; rows beyond ``n`` do not exist."""

    def __init__(self, capacity: int):
        self._t = np.zeros(capacity, dtype=np.int64)
        self._o = np.full(capacity, np.nan)
        self._h = np.full(capacity, np.nan)
        self._l = np.full(capacity, np.nan)
        self._c = np.full(capacity, np.nan)
        self._v = np.full(capacity, np.nan)
        self.n = 0

    def push(self, t, o, h, l, c, v) -> None:
        i = self.n
        self._t[i], self._o[i], self._h[i] = t, o, h
        self._l[i], self._c[i], self._v[i] = l, c, v
        self.n = i + 1

    time = property(lambda s: s._t[:s.n])
    open = property(lambda s: s._o[:s.n])
    high = property(lambda s: s._h[:s.n])
    low = property(lambda s: s._l[:s.n])
    close = property(lambda s: s._c[:s.n])
    volume = property(lambda s: s._v[:s.n])

    def __len__(self) -> int:
        return self.n


@dataclass
class Context:
    index: int
    history: BarHistory
    position: Position | None
    spec: InstrumentSpec
    equity_usd: float
    tf_seconds: int
    last_gap_index: int = -1     # index of the latest data discontinuity (split-sized jump) at or
                                 # before the current bar, else -1; indicators should not span it


class Strategy:
    """Base class. Subclasses set ``strategy_id`` and implement ``on_bar``."""
    strategy_id = "strategy"

    def __init__(self, **params):
        self.params = dict(params)

    def on_bar(self, bar: Bar, ctx: Context) -> list[Order] | Order | None:  # pragma: no cover
        raise NotImplementedError


StrategyFactory = Callable[[BarData], Strategy]


@dataclass
class Trade:
    symbol: str
    side: int
    entry_index: int
    exit_index: int
    entry_time: int
    exit_time: int
    lots: float
    entry_chart: float        # bid open of the fill bar
    exit_chart: float         # bid-equivalent exit price (gross is measured on this)
    entry_fill: float         # price actually paid or received, slippage included
    exit_fill: float
    stop_level: float
    target_level: float | None
    stop_distance: float
    target_distance: float | None
    risk_budget_usd: float
    risk_nominal_usd: float
    gross_usd: float
    spread_usd: float
    slippage_usd: float
    swap_usd: float          # signed: negative is a charge; in-bar exits assumed at bar close
    swap_lo_usd: float       # same, in-bar exits assumed at bar open (the other bound)
    commission_usd: float
    net_usd: float
    gross_R: float
    net_R: float
    exit_reason: str
    bars_held: int
    tag: str = ""


@dataclass
class RunResult:
    symbol: str
    timeframe: str
    n_bars: int
    trades: list[Trade]
    order_log: list[tuple[int, int, str]]        # (bar_index, bar_time, order json)
    rejections: list[tuple[int, str, str]]       # (bar_index, reason, order json)
    equity_start: float
    equity_end: float

    def order_bytes(self, upto_index: int | None = None) -> bytes:
        lines = [f"{i}|{t}|{o}" for i, t, o in self.order_log
                 if upto_index is None or i <= upto_index]
        return "\n".join(lines).encode()

    def rejection_counts(self) -> dict[str, int]:
        out: dict[str, int] = {}
        for _, r, _ in self.rejections:
            out[r] = out.get(r, 0) + 1
        return out


_NO_SLIP = frozenset({"target", "target_gap"})


def run_engine(data: BarData, strategy: Strategy, spec: InstrumentSpec,
               costs: CostModel | None = None, *, risk_usd: float = 10.0,
               equity_start: float = 1000.0, close_at_end: bool = True) -> RunResult:
    costs = costs or CostModel()
    n = len(data)
    hist = BarHistory(n)
    T, O, H, L, C, V = (data.time.tolist(), data.open.tolist(), data.high.tolist(),
                        data.low.tolist(), data.close.tolist(), data.volume.tolist())
    tf = data.tf_seconds
    slip = costs.slippage_price(spec)
    comm_side = costs.commission_per_side(spec)
    trades: list[Trade] = []
    order_log: list[tuple[int, int, str]] = []
    rejections: list[tuple[int, str, str]] = []
    pending: list[Order] = []
    equity = equity_start
    ctx = Context(0, hist, None, spec, equity, tf)
    gaps = frozenset(getattr(data, "discontinuity_bars", ()))

    # open position state (plain locals for speed)
    pos_side = 0
    lots = 0.0
    e_idx = e_time = 0
    E = 0.0                      # bid open of the fill bar
    S = Tg = None                # stop and target, in the trigger quote
    stop_d = 0.0
    tgt_d = None
    stop_level0 = 0.0
    target_level0 = None
    risk_budget = risk_nominal = 0.0
    entry_spread_px = 0.0
    entry_fill = 0.0
    entry_tag = ""

    def close_position(i: int, X: float, reason: str, t_hi: float, t_lo: float,
                       t_bar_open: int) -> None:
        """X is the exit price in the trigger quote: bid for a long, ask for a short."""
        nonlocal pos_side, equity, S, Tg
        sp_x = costs.spread_price(spec, t_bar_open, tf)
        sl_x = 0.0 if reason in _NO_SLIP else slip
        if pos_side > 0:
            x_bid, exit_fill = X, X - sl_x
            spread_px = entry_spread_px
        else:
            x_bid, exit_fill = X - sp_x, X + sl_x
            spread_px = sp_x
        vpu = spec.value_per_price_unit(x_bid)
        gross = pos_side * (x_bid - E) * lots * vpu
        spread_usd = spread_px * lots * vpu
        slip_usd = (slip + sl_x) * lots * vpu
        swap = spec.swap_usd(pos_side, lots, e_time, t_hi)
        swap_lo = spec.swap_usd(pos_side, lots, e_time, t_lo)
        comm = 2 * comm_side * lots
        net = gross - spread_usd - slip_usd + swap - comm
        trades.append(Trade(
            data.symbol, pos_side, e_idx, i, e_time, int(t_hi), lots, E, x_bid,
            entry_fill, exit_fill, stop_level0, target_level0, stop_d, tgt_d,
            risk_budget, risk_nominal, gross, spread_usd, slip_usd, swap, swap_lo, comm, net,
            gross / risk_nominal, net / risk_nominal, reason, i - e_idx, entry_tag))
        equity += net
        pos_side = 0
        S = Tg = None

    for i in range(n):
        t, o, h, l, c = T[i], O[i], H[i], L[i], C[i]
        sp = costs.spread_price(spec, t, tf)        # spread in force during this bar
        # ---- 0. a data discontinuity (split-sized jump): never trade across it
        if i in gaps:
            ctx.last_gap_index = i
            if pos_side:
                close_position(i, o if pos_side > 0 else o + sp, "discontinuity", t, t, t)
        # ---- 1. execute orders issued at the previous close, at this open
        if pending:
            for od in pending:
                if od.kind == "close":
                    if pos_side:
                        q = o if pos_side > 0 else o + sp
                        close_position(i, q, "close_order", t, t, t)
                    else:
                        rejections.append((i, "close_while_flat", od.to_json()))
                elif od.kind == "modify":
                    if pos_side:
                        if od.new_stop is not None:
                            S = od.new_stop
                        if od.new_target is not None:
                            Tg = od.new_target
                    else:
                        rejections.append((i, "modify_while_flat", od.to_json()))
                elif od.kind == "enter":
                    if i in gaps:
                        rejections.append((i, "rejected_discontinuity", od.to_json()))
                        continue
                    if pos_side:
                        rejections.append((i, "rejected_in_position", od.to_json()))
                        continue
                    if not spec.is_open_during(t, t + tf):
                        rejections.append((i, "rejected_market_closed", od.to_json()))
                        continue
                    budget = od.risk_usd if od.risk_usd is not None else risk_usd
                    try:
                        lots = lots_for_risk(spec, budget, od.stop_distance, o)
                    except LotBelowMinimum:
                        rejections.append((i, "rejected_min_lot", od.to_json()))
                        continue
                    pos_side = od.side
                    E = o
                    stop_d, tgt_d = od.stop_distance, od.target_distance
                    entry_spread_px = sp
                    quote = o + sp if pos_side > 0 else o          # ask for a buy, bid for a sell
                    entry_fill = quote + slip if pos_side > 0 else quote - slip
                    S = quote - pos_side * stop_d
                    Tg = None if tgt_d is None else quote + pos_side * tgt_d
                    stop_level0, target_level0 = S, Tg
                    e_idx, e_time = i, t
                    risk_budget = budget
                    risk_nominal = lots * stop_d * spec.value_per_price_unit(o)
                    entry_tag = od.tag
                else:
                    rejections.append((i, "unknown_order_kind", od.to_json()))
            pending = []

        # ---- 2. exits inside this bar (the entry bar included)
        if pos_side:
            X = None
            reason = ""
            if pos_side > 0:                       # long: triggers on the bid
                if S is not None and o <= S:
                    X, reason = o, "stop_gap"
                elif Tg is not None and o >= Tg:
                    X, reason = o, "target_gap"
                elif S is not None and l <= S:
                    X, reason = S, "stop"          # ties resolve to the stop
                elif Tg is not None and h >= Tg:
                    X, reason = Tg, "target"
            else:                                  # short: triggers on the ask = bid + spread
                if S is not None and o + sp >= S:
                    X, reason = o + sp, "stop_gap"
                elif Tg is not None and o + sp <= Tg:
                    X, reason = o + sp, "target_gap"
                elif S is not None and h + sp >= S:
                    X, reason = S, "stop"
                elif Tg is not None and l + sp <= Tg:
                    X, reason = Tg, "target"
            if X is not None:
                gap = reason.endswith("_gap")
                close_position(i, X, reason, t if gap else t + tf, t, t)

        # ---- 3. hand the closed bar to the strategy
        hist.push(t, o, h, l, c, V[i])
        position = None
        if pos_side:
            position = Position(pos_side, lots, e_idx, e_time, E, S, Tg, i - e_idx)
        ctx.index, ctx.position, ctx.equity_usd = i, position, equity
        out = strategy.on_bar(Bar(i, t, o, h, l, c, V[i]), ctx)
        if out is not None:
            if isinstance(out, Order):
                out = [out]
            for od in out:
                order_log.append((i, t, od.to_json()))
                pending.append(od)

    # ---- end of data: mark the open position at the last close
    if pos_side and close_at_end and n:
        q = C[n - 1] if pos_side > 0 else C[n - 1] + costs.spread_price(spec, T[n - 1], tf)
        close_position(n - 1, q, "end_of_data", T[n - 1] + tf, T[n - 1], T[n - 1])
    return RunResult(data.symbol, data.timeframe, n, trades, order_log, rejections,
                     equity_start, equity)
