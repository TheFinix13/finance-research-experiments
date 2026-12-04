"""Small, dependency-light statistics used by the report and the controls."""
from __future__ import annotations

import numpy as np


def block_bootstrap_mean(x, block: int = 10, n_boot: int = 5000, seed: int = 0,
                         alpha: float = 0.05) -> tuple[float, float, float]:
    """Moving-block bootstrap of the mean, in trade order. Returns (mean, lo, hi).

    Blocks keep short-range dependence (overlapping holds, clustered losses) that
    an iid bootstrap would erase. With fewer observations than one block the
    block shrinks to the sample size (and the interval is then iid-like)."""
    x = np.asarray(x, dtype=float)
    n = len(x)
    if n == 0:
        return float("nan"), float("nan"), float("nan")
    if n == 1:
        return float(x[0]), float("nan"), float("nan")
    b = max(1, min(block, n))
    rng = np.random.default_rng(seed)
    k = int(np.ceil(n / b))
    starts = rng.integers(0, n - b + 1, size=(n_boot, k))
    idx = (starts[:, :, None] + np.arange(b)[None, None, :]).reshape(n_boot, -1)[:, :n]
    means = x[idx].mean(axis=1)
    return float(x.mean()), float(np.quantile(means, alpha / 2)), \
        float(np.quantile(means, 1 - alpha / 2))


def max_drawdown(cum: np.ndarray) -> float:
    """Largest peak-to-trough fall of a cumulative series that starts at 0 (same units)."""
    c = np.concatenate([[0.0], np.asarray(cum, dtype=float)])
    peak = np.maximum.accumulate(c)
    return float((peak - c).max())


def daily_series(exit_times: np.ndarray, values: np.ndarray, first_ts: int,
                 last_ts: int) -> tuple[np.ndarray, np.ndarray]:
    """Net-R-per-calendar-day series over [first_ts, last_ts], zeros on flat days."""
    d0, d1 = int(first_ts // 86400), int(last_ts // 86400)
    days = np.arange(d0, d1 + 1, dtype=np.int64)
    out = np.zeros(len(days))
    if len(exit_times):
        di = (np.asarray(exit_times) // 86400).astype(np.int64) - d0
        di = np.clip(di, 0, len(days) - 1)
        np.add.at(out, di, np.asarray(values, dtype=float))
    return days * 86400, out


def interval_of_means(means: np.ndarray, alpha: float = 0.05) -> tuple[float, float, float]:
    m = np.asarray(means, dtype=float)
    m = m[np.isfinite(m)]
    if len(m) == 0:
        return float("nan"), float("nan"), float("nan")
    return float(m.mean()), float(np.quantile(m, alpha / 2)), float(np.quantile(m, 1 - alpha / 2))
