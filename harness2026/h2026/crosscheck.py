"""Independent checks of the engine's trades.

``vectorbt_pnl_compare``: feed vectorbt (a separate backtester) the SAME trades, one
portfolio column per trade, at the fill prices the engine reports, and compare the
profit vectorbt computes with the engine's gross minus spread minus slippage
(before swap and commission, which vectorbt is not given). This checks the P&L
arithmetic, the units (lots x contract size) and the conversion; it does NOT check
which bar or price the engine chose.

``reference_exit_compare``: a second implementation of the stop and target rules
written from the README, vectorised over bars with numpy, never calling the engine.
For every trade it finds the first bar from the fill bar on at which the stop or
target is reached and compares index, reason and exit price with the engine's.
For trades the strategy closed itself (close order or end of data) it checks that
the reference finds NO stop or target event before that exit.

Both are the same author's work and the same reading of the rules: they catch
coding slips, not a wrong rule. The rules are a stated modelling choice.
"""
from __future__ import annotations

import numpy as np

from .costs import CostModel
from .data import BarData
from .engine import Trade
from .instruments import InstrumentSpec


def vectorbt_pnl_compare(data: BarData, trades: list[Trade], spec: InstrumentSpec) -> dict:
    import pandas as pd
    import vectorbt as vbt

    # A trade that enters and exits on the same bar nets to zero in one vectorbt bar, so
    # it cannot be expressed there; those are excluded and counted (the engine's own tests
    # check same-bar exits by hand).
    same_bar = sum(1 for t in trades if t.exit_index <= t.entry_index)
    trades = [t for t in trades if t.exit_index > t.entry_index]
    n, m = len(data), len(trades)
    if m == 0:
        return dict(n_trades=0, n_same_bar_excluded=same_bar, max_abs_diff_usd=0.0, ok=True)
    size = np.zeros((n, m))
    price = np.tile(data.close.reshape(-1, 1), (1, m))
    for k, t in enumerate(trades):
        units = t.lots * spec.contract_size
        size[t.entry_index, k] = t.side * units
        size[t.exit_index, k] += -t.side * units
        price[t.entry_index, k] = t.entry_fill
        price[t.exit_index, k] = t.exit_fill
    idx = pd.to_datetime(data.time, unit="s", utc=True)
    close = pd.DataFrame(np.tile(data.close.reshape(-1, 1), (1, m)), index=idx)
    pf = vbt.Portfolio.from_orders(close, size=pd.DataFrame(size, index=idx),
                                   price=pd.DataFrame(price, index=idx), size_type="amount",
                                   direction="both", fees=0.0, slippage=0.0, init_cash=1e12,
                                   freq="1D")
    pnl_quote = pf.final_value().to_numpy() - 1e12            # profit in quote currency
    ours, theirs = [], []
    for k, t in enumerate(trades):
        ours.append(t.gross_usd - t.spread_usd - t.slippage_usd)
        # engine values USD-base pairs at the bid-equivalent exit
        conv = 1.0 if spec.conversion == "usd_quote" else (1.0 / t.exit_chart if spec.conversion == "usd_base" else np.nan)
        theirs.append(pnl_quote[k] * conv)
    ours, theirs = np.array(ours), np.array(theirs)
    diff = np.abs(ours - theirs)
    return dict(n_trades=m, n_same_bar_excluded=same_bar, max_abs_diff_usd=float(diff.max()), mean_abs_diff_usd=float(diff.mean()),
                total_engine_usd=float(ours.sum()), total_vectorbt_usd=float(theirs.sum()),
                ok=bool(diff.max() < 1e-3))     # vectorbt keeps cash in float32-like precision


def reference_exit_compare(data: BarData, trades: list[Trade], spec: InstrumentSpec,
                           costs: CostModel) -> dict:
    tf = data.tf_seconds
    o, h, l = data.open, data.high, data.low
    sp = np.array([costs.spread_price(spec, float(t), tf) for t in data.time])
    mism, checked_levels, checked_closed = [], 0, 0
    for t in trades:
        e = t.entry_index
        d, td = t.stop_distance, t.target_distance
        if t.side > 0:
            quote = o[e] + sp[e]
            S, T = quote - d, (quote + td if td is not None else None)
            gap_s = o[e:] <= S
            gap_t = (o[e:] >= T) if T is not None else np.zeros(n_ := len(o) - e, bool)
            hit_s = l[e:] <= S
            hit_t = (h[e:] >= T) if T is not None else np.zeros(len(o) - e, bool)
        else:
            quote = o[e]
            S, T = quote + d, (quote - td if td is not None else None)
            a_o, a_h, a_l = o[e:] + sp[e:], h[e:] + sp[e:], l[e:] + sp[e:]
            gap_s = a_o >= S
            gap_t = (a_o <= T) if T is not None else np.zeros(len(o) - e, bool)
            hit_s = a_h >= S
            hit_t = (a_l <= T) if T is not None else np.zeros(len(o) - e, bool)
        any_ev = gap_s | gap_t | hit_s | hit_t
        k = int(np.argmax(any_ev)) if any_ev.any() else None
        if t.exit_reason in ("close_order", "end_of_data"):
            checked_closed += 1
            if k is not None and e + k <= t.exit_index and not (t.exit_reason == "close_order"
                                                                and e + k == t.exit_index and False):
                # an event on or before the engine's exit bar means the engine missed an exit
                # (a close order executes at the open of its bar, before that bar's range)
                if e + k < t.exit_index:
                    mism.append(("missed_exit", e, e + k, t.exit_index))
            continue
        checked_levels += 1
        if k is None:
            mism.append(("no_event", e, None, t.exit_index))
            continue
        j = e + k
        if gap_s[k]:
            reason = "stop_gap"
        elif gap_t[k]:
            reason = "target_gap"
        elif hit_s[k]:
            reason = "stop"
        else:
            reason = "target"
        if t.side > 0:
            px = {"stop_gap": o[j], "target_gap": o[j], "stop": S, "target": T}[reason]
            bid_equiv = px
        else:
            ask = {"stop_gap": o[j] + sp[j], "target_gap": o[j] + sp[j], "stop": S, "target": T}[reason]
            bid_equiv = ask - sp[j]
        if (j != t.exit_index or reason != t.exit_reason
                or abs(bid_equiv - t.exit_chart) > 1e-9):
            mism.append((reason, e, j, t.exit_index, t.exit_reason, bid_equiv, t.exit_chart))
    return dict(n_trades=len(trades), level_exits_checked=checked_levels,
                strategy_exits_checked=checked_closed, mismatches=len(mism),
                first_mismatches=mism[:5], ok=not mism)
