"""Random-entry null control.

Question answered: could entries at random times, in the same direction, at the same hours of
the day, with the same stop and target distances, on the same bars, under the same costs and fill
engine, have earned as much as the rule did? It separates timing from drift: a trend rule on a
rising market, or a short rule on a falling one, beats zero and still fails this control (the lab's
crypto weekly-trend case, where random entries earned more).

Matching follows PROTOCOL_DISCIPLINE section 3: hour-of-day matched, direction matched. Stop and
target distances are known when a trade is entered, so they carry no outcome. Holding time is not
copied: the control uses the horizon the spec froze (``control_horizon_bars``), or runs on stop and
target alone when none was frozen.

The p-value is the share of control runs whose pooled mean net R is at least the rule's, with the
+1 correction, so it is never zero. Everything is seeded.
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from . import _harness  # noqa: F401
from h2026.costs import CostModel
from h2026.engine import run_engine
from h2026.instruments import InstrumentSpec, get_spec
from h2026.strategies import ScriptedEntries


@dataclass(frozen=True)
class NullResult:
    n_runs: int
    n_templates: int
    real_mean_net_r: float
    null_mean_net_r: float
    null_lo: float
    null_hi: float
    p_ge: float
    mean_trades_per_run: float
    horizon_bars: int | None
    hour_matched: bool
    same_side: bool

    def to_dict(self) -> dict:
        return dict(self.__dict__)


def _eligible(data, idx_lo: int, hour: int | None) -> np.ndarray:
    n = len(data)
    idx = np.arange(max(idx_lo, 0), n - 1)          # a decision bar needs a next bar to enter on
    if hour is None or len(idx) == 0:
        return idx
    hrs = (data.time[idx] % 86400) // 3600
    return idx[hrs == hour]


def random_entry_null(spec, rows: list[dict], bars_by_pair: dict[tuple, object], costs: CostModel,
                      ispecs: dict[str, InstrumentSpec] | None = None, *, n_runs: int | None = None,
                      seed: int | None = None) -> NullResult:
    """``rows`` are the frozen shadow trades; ``bars_by_pair`` the closed bars the runner saw, cut
    at the last frozen trade's exit so later bars cannot leak in."""
    cfg = spec.null
    n_runs = n_runs or cfg.n_runs
    rng = np.random.default_rng(cfg.seed if seed is None else seed)
    start = spec.shadow_start_epoch
    groups: dict[tuple, list[dict]] = {}
    for r in rows:
        groups.setdefault((r["symbol"], r["timeframe"]), []).append(r)
    real = float(np.mean([r["net_R"] for r in rows]))
    horizon = spec.control_horizon_bars
    prepared = []
    for (sym, tf), rs in groups.items():
        data = bars_by_pair[(sym, tf)]
        ws = max(0, int(np.searchsorted(data.time, start, side="left")) - spec.warmup_bars)
        sub = data.slice(ws, len(data))
        idx0 = int(np.searchsorted(sub.time, start, side="left")) - 1
        elig = {}
        for r in rs:
            h = r["signal_hour"] if cfg.hour_matched else None
            if h not in elig:
                elig[h] = _eligible(sub, idx0, h)
        prepared.append((sym, sub, rs, elig))
    means: list[float] = []
    counts: list[int] = []
    for _ in range(n_runs):
        tot, cnt = 0.0, 0
        for sym, sub, rs, elig in prepared:
            script: dict[int, tuple] = {}
            for r in rs:
                pool = elig[r["signal_hour"] if cfg.hour_matched else None]
                if len(pool) == 0:
                    continue
                free = pool[~np.isin(pool, list(script))] if script else pool
                pick = int(rng.choice(free if len(free) else pool))
                side = r["side"] if cfg.same_side else int(rng.choice([-1, 1]))
                script[pick] = (side, r["stop_distance"], r["target_distance"], horizon)
            if not script:
                continue
            res = run_engine(sub, ScriptedEntries(script, tag="null"), (ispecs or {}).get(sym) or get_spec(sym),
                             costs, risk_usd=spec.risk_usd, close_at_end=False)
            tot += sum(t.net_R for t in res.trades)
            cnt += len(res.trades)
        if cnt:
            means.append(tot / cnt)
            counts.append(cnt)
    arr = np.array(means) if means else np.array([float("nan")])
    ok = arr[np.isfinite(arr)]
    p = float((1 + np.sum(ok >= real)) / (len(ok) + 1)) if len(ok) else 1.0
    lo, hi = (np.quantile(ok, [0.025, 0.975]) if len(ok) else (float("nan"), float("nan")))
    return NullResult(n_runs, len(rows), real, float(ok.mean()) if len(ok) else float("nan"),
                      float(lo), float(hi), p, float(np.mean(counts)) if counts else 0.0, horizon,
                      cfg.hour_matched, cfg.same_side)
