"""Controls every strategy must be compared with.

Each returns a dict with ``mean_R`` (mean over runs of the pooled per-run mean
net R), ``lo`` and ``hi`` (2.5 and 97.5 percentiles of the run means),
``strategy_mean_R`` and ``p_ge`` (share of control runs whose mean is at least
the strategy's: a one-sided "could chance do this" figure, not a test of the
whole study).

monkey      random entry bars AND random direction, same number of trades per
            instrument, each given the stop and target distance of a real trade
            (both are known when the trade is entered, so they carry no outcome).
coin_flip   the strategy's own entry bars, direction replaced by a fair coin,
            same stop and target distances.
shuffled    the strategy run on bar sequences rebuilt from shuffled bars (gaps,
            ranges and returns kept as units, order destroyed, timestamps kept,
            volume moved with its bar), at several block lengths.

Exit horizon. Monkey and coin-flip trades do NOT inherit each real trade's realised
holding time: that time is an outcome of the strategy's own exit rule, so copying it
would make the control depend on the result it is compared with. Two variants are
reported separately:
  uncapped   exits only by the stop and target (and the end of the data);
  capped     a fixed maximum horizon of ``horizon_bars`` bars for every trade, to be
             written in the pre-registration BEFORE the run (not derived from the
             strategy's trades). Not run when no horizon is supplied.

Family-specific nulls: ``family_nulls={"name": hook}`` adds surrogate-series controls chosen for
the strategy family (built in: ``sign_flip``, ``vol_matched_shuffle``; see the README table).

Shuffled bars are not a universal null. Block length 1 destroys volatility clustering
and serial dependence (harder for trend rules, easier for mean reversion), and the
cost schedule stays tied to timestamps while volatility moves. Choose the control
family and block lengths per strategy family in the pre-registration; the default
reports block lengths 1, 5 and 20 so the sensitivity is visible.

All use the same engine, costs and sizing as the real run.
"""
from __future__ import annotations

import numpy as np

from .costs import CostModel
from .data import BarData
from .engine import StrategyFactory, Trade, run_engine
from .instruments import InstrumentSpec
from .stats import interval_of_means
from .strategies import ScriptedEntries


def _trade_templates(trades: list[Trade]) -> list[tuple[int, float, float | None, int]]:
    """(side, stop_d, target_d, decision_bar_index) per real trade. Nothing here depends on
    how the trade ended: stop and target distances are fixed at entry."""
    return [(t.side, t.stop_distance, t.target_distance, t.entry_index - 1) for t in trades]


def _summarise(name: str, run_means: list[float], strategy_mean: float,
               n_trades: list[int], **extra) -> dict:
    m, lo, hi = interval_of_means(np.array(run_means))
    arr = np.array([x for x in run_means if np.isfinite(x)])
    p = float((arr >= strategy_mean).mean()) if len(arr) and np.isfinite(strategy_mean) else float("nan")
    return dict(control=name, n_runs=int(len(arr)), mean_R=m, lo=lo, hi=hi,
                strategy_mean_R=float(strategy_mean), p_ge=p,
                mean_trades_per_run=float(np.mean(n_trades)) if n_trades else 0.0, **extra)


def _pooled_mean(trades: list[Trade]) -> float:
    return float(np.mean([t.net_R for t in trades])) if trades else float("nan")


def _run_scripts(datas: dict[str, BarData], specs: dict[str, InstrumentSpec],
                 scripts: dict, costs: CostModel, risk_usd: float, tag: str) -> list[Trade]:
    """scripts[sym] is a script dict, or (script dict, max_trades)."""
    trades: list[Trade] = []
    for sym, sc in scripts.items():
        limit = None
        if isinstance(sc, tuple):
            sc, limit = sc
        res = run_engine(datas[sym], ScriptedEntries(sc, tag=tag, max_trades=limit),
                         specs[sym], costs, risk_usd=risk_usd)
        trades += res.trades
    return trades


def _label(base: str, horizon: int | None) -> str:
    return f"{base}[uncapped]" if horizon is None else f"{base}[capped {horizon} bars]"


def monkey_control(datas, specs, costs, real_trades: list[Trade], *, n_runs: int = 200,
                   seed: int = 0, risk_usd: float = 10.0, horizon_bars: int | None = None) -> dict:
    """One variant per call: ``horizon_bars`` None = uncapped, else a fixed pre-registered cap."""
    rng = np.random.default_rng(seed)
    by_sym = {s: [t for t in real_trades if t.symbol == s] for s in datas}
    means, counts = [], []
    for _ in range(n_runs):
        scripts = {}
        for sym, tr in by_sym.items():
            if not tr:
                continue
            tpl = _trade_templates(tr)
            lo = max(1, min(t[3] for t in tpl))
            hi = len(datas[sym]) - 3
            if hi <= lo:
                continue
            k = len(tpl)
            n_cand = min(hi - lo, 4 * k)
            bars = np.sort(rng.choice(np.arange(lo, hi), size=n_cand, replace=False))
            picks = rng.integers(0, k, size=n_cand)
            sides = rng.choice([-1, 1], size=n_cand)
            sc = {int(b): (int(sd), tpl[p][1], tpl[p][2], horizon_bars)
                  for b, p, sd in zip(bars, picks, sides)}
            scripts[sym] = (sc, k)
        tr_ = _run_scripts(datas, specs, scripts, costs, risk_usd, "monkey")
        means.append(_pooled_mean(tr_))
        counts.append(len(tr_))
    return _summarise(_label("monkey", horizon_bars), means, _pooled_mean(real_trades), counts,
                      horizon_bars=horizon_bars)


def coin_flip_control(datas, specs, costs, real_trades: list[Trade], *, n_runs: int = 200,
                      seed: int = 1, risk_usd: float = 10.0, horizon_bars: int | None = None) -> dict:
    rng = np.random.default_rng(seed)
    by_sym = {s: _trade_templates([t for t in real_trades if t.symbol == s]) for s in datas}
    means, counts = [], []
    for _ in range(n_runs):
        scripts = {}
        for sym, tpl in by_sym.items():
            if not tpl:
                continue
            scripts[sym] = {int(bar): (int(rng.choice([-1, 1])), sd, td, horizon_bars)
                            for _, sd, td, bar in tpl}
        tr_ = _run_scripts(datas, specs, scripts, costs, risk_usd, "coin")
        means.append(_pooled_mean(tr_))
        counts.append(len(tr_))
    return _summarise(_label("coin_flip", horizon_bars), means, _pooled_mean(real_trades), counts,
                      horizon_bars=horizon_bars)


def _components(data: BarData) -> np.ndarray:
    o, h, l, c = data.open, data.high, data.low, data.close
    gap = np.zeros(len(data))
    gap[1:] = np.log(o[1:] / c[:-1])
    return np.stack([gap, np.log(h / o), np.log(l / o), np.log(c / o)], axis=1)


def _rebuild(data: BarData, comp2: np.ndarray, volume: np.ndarray) -> BarData:
    """Price path from per-bar log components (gap, high, low, close vs open), first open kept."""
    n = len(data)
    no, nh, nl, nc = (np.empty(n) for _ in range(4))
    prev_close = None
    for i in range(n):
        g, u, d, r = comp2[i]
        op = data.open[0] if i == 0 else prev_close * np.exp(g)
        no[i], nh[i], nl[i], nc[i] = op, op * np.exp(u), op * np.exp(d), op * np.exp(r)
        prev_close = nc[i]
    nh = np.maximum.reduce([nh, no, nc])
    nl = np.minimum.reduce([nl, no, nc])
    return data.replace_arrays(open=no, high=nh, low=nl, close=nc, volume=volume)


def shuffle_bars(data: BarData, rng: np.random.Generator, block: int = 1) -> BarData:
    """Rebuild a price path from shuffled per-bar components (gap, up, down, return).

    Blocks of ``block`` consecutive bars move together (block=1: order fully destroyed,
    volatility clustering lost; larger blocks keep clustering inside a block). Timestamps
    stay; volume moves with its bar."""
    n = len(data)
    comp = _components(data)
    nb = int(np.ceil((n - 1) / block))
    idx = np.concatenate([np.arange(1 + b * block, min(n, 1 + (b + 1) * block))
                          for b in rng.permutation(nb)]) if n > 1 else np.array([], dtype=int)
    perm = np.concatenate([[0], idx]).astype(int)
    return _rebuild(data, comp[perm], data.volume[perm])


# ---------------------------------------------------------------- family-specific nulls
# A null hook is any callable (BarData, np.random.Generator) -> BarData of the same length and
# timestamps. Pass {"name": hook} as ``family_nulls`` to ``run_study`` (or ``run_all_controls``);
# each runs the strategy on surrogate series and is reported as ``null[name]``. The two below
# are provided; see the README for which strategy families each one is valid for.

def sign_flip_null(data: BarData, rng: np.random.Generator, block: int = 1) -> BarData:
    """Flip the direction of random blocks of bars (gap, return, and the high and low swapped),
    keeping every bar's SIZE and the order of bars. Volatility clustering and the size of moves
    survive; direction persistence (trend, momentum, breakout follow-through) does not.
    Valid null for trend, momentum and breakout families. NOT valid for mean reversion (it
    destroys the signed reversals the rule feeds on) or for anything keyed to the sign of a
    level (carry, value)."""
    comp = _components(data)
    n = len(data)
    flip = np.repeat(rng.random(int(np.ceil(n / block))) < 0.5, block)[:n]
    c2 = comp.copy()
    c2[flip, 0] = -comp[flip, 0]
    c2[flip, 3] = -comp[flip, 3]
    c2[flip, 1] = -comp[flip, 2]
    c2[flip, 2] = -comp[flip, 1]
    return _rebuild(data, c2, data.volume.copy())


def vol_matched_shuffle_null(data: BarData, rng: np.random.Generator, span: int = 20) -> BarData:
    """Shuffle volatility-standardised bar components and put the ORIGINAL volatility path
    back: bar t gets z_pi(t) x sigma_t, with sigma_t an EWMA of past absolute returns. Keeps
    the volatility clustering and its timing against the clock (so spread schedules, sessions
    and event days still line up with the same volatility regimes); removes serial dependence
    in the standardised moves. Valid null for volatility-timing and risk-scaling families and
    a fairer null than the plain shuffle for anything cost-sensitive; weaker than sign flip for
    pure trend rules because it also scrambles which direction the large moves go."""
    comp = _components(data)
    absr = np.abs(comp[:, 3])
    sigma = np.empty(len(data))
    ew = absr[:span].mean() if len(absr) else 1.0
    alpha = 2.0 / (span + 1)
    for i in range(len(data)):
        sigma[i] = max(ew, 1e-12)                    # uses only bars before i
        ew = (1 - alpha) * ew + alpha * absr[i]
    z = comp / sigma[:, None]
    perm = np.concatenate([[0], 1 + rng.permutation(len(data) - 1)]).astype(int) if len(data) > 1 \
        else np.array([0])
    return _rebuild(data, z[perm] * sigma[:, None], data.volume.copy())


BUILTIN_NULLS = {"sign_flip": sign_flip_null, "vol_matched_shuffle": vol_matched_shuffle_null}


def family_null_control(name: str, hook, factory: StrategyFactory, datas, specs, costs,
                        real_trades: list[Trade], *, n_runs: int = 200, seed: int = 3,
                        risk_usd: float = 10.0) -> dict:
    """Run the strategy on surrogate series made by ``hook`` and report like any control."""
    rng = np.random.default_rng(seed)
    means, counts = [], []
    for _ in range(n_runs):
        tr_: list[Trade] = []
        for sym, d in datas.items():
            sd = hook(d, rng)
            if len(sd) != len(d) or not np.array_equal(sd.time, d.time):
                raise ValueError(f"null hook {name!r} must keep the length and timestamps")
            tr_ += run_engine(sd, factory(sd), specs[sym], costs, risk_usd=risk_usd).trades
        means.append(_pooled_mean(tr_))
        counts.append(len(tr_))
    return _summarise(f"null[{name}]", means, _pooled_mean(real_trades), counts, family_null=name)


def shuffled_control(factory: StrategyFactory, datas, specs, costs, real_trades: list[Trade],
                     *, n_runs: int = 200, seed: int = 2, risk_usd: float = 10.0,
                     block: int = 1) -> dict:
    rng = np.random.default_rng(seed)
    means, counts = [], []
    for _ in range(n_runs):
        tr_: list[Trade] = []
        for sym, d in datas.items():
            sd = shuffle_bars(d, rng, block)
            tr_ += run_engine(sd, factory(sd), specs[sym], costs, risk_usd=risk_usd).trades
        means.append(_pooled_mean(tr_))
        counts.append(len(tr_))
    return _summarise(f"shuffled_bars[block {block}]", means, _pooled_mean(real_trades), counts,
                      block=block)


def run_all_controls(factory, datas, specs, costs, real_trades, *, n_runs=200, risk_usd=10.0,
                     horizon_bars: int | None = None, shuffle_blocks=(1, 5, 20),
                     family_nulls: dict | None = None) -> list[dict]:
    """Monkey and coin flip uncapped (and capped when a pre-registered horizon is given),
    shuffled bars at each block length."""
    out = []
    horizons = [None] + ([horizon_bars] if horizon_bars else [])
    for h in horizons:
        out.append(monkey_control(datas, specs, costs, real_trades, n_runs=n_runs,
                                  risk_usd=risk_usd, horizon_bars=h))
    for h in horizons:
        out.append(coin_flip_control(datas, specs, costs, real_trades, n_runs=n_runs,
                                     risk_usd=risk_usd, horizon_bars=h))
    for b in shuffle_blocks:
        out.append(shuffled_control(factory, datas, specs, costs, real_trades, n_runs=n_runs,
                                    risk_usd=risk_usd, block=b))
    for name, hook in (family_nulls or {}).items():
        hook = BUILTIN_NULLS[hook] if isinstance(hook, str) else hook
        out.append(family_null_control(name, hook, factory, datas, specs, costs, real_trades,
                                       n_runs=n_runs, risk_usd=risk_usd))
    return out
