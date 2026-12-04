"""Small, deterministic statistics. numpy only; every random draw uses a stated seed."""
from __future__ import annotations

import math

import numpy as np


def norm_cdf(x: float) -> float:
    return 0.5 * (1.0 + math.erf(x / math.sqrt(2.0)))


def norm_ppf(p: float) -> float:
    """Acklam's rational approximation, accurate to about 1e-9."""
    if not 0.0 < p < 1.0:
        raise ValueError("p must be in (0, 1)")
    a = [-3.969683028665376e+01, 2.209460984245205e+02, -2.759285104469687e+02,
         1.383577518672690e+02, -3.066479806614716e+01, 2.506628277459239e+00]
    b = [-5.447609879822406e+01, 1.615858368580409e+02, -1.556989798598866e+02,
         6.680131188771972e+01, -1.328068155288572e+01]
    c = [-7.784894002430293e-03, -3.223964580411365e-01, -2.400758277161838e+00,
         -2.549732539343734e+00, 4.374664141464968e+00, 2.938163982698783e+00]
    d = [7.784695709041462e-03, 3.224671290700398e-01, 2.445134137142996e+00, 3.754408661907416e+00]
    lo, hi = 0.02425, 1 - 0.02425
    if p < lo:
        q = math.sqrt(-2 * math.log(p))
        return (((((c[0]*q + c[1])*q + c[2])*q + c[3])*q + c[4])*q + c[5]) / \
               ((((d[0]*q + d[1])*q + d[2])*q + d[3])*q + 1)
    if p > hi:
        q = math.sqrt(-2 * math.log(1 - p))
        return -(((((c[0]*q + c[1])*q + c[2])*q + c[3])*q + c[4])*q + c[5]) / \
                ((((d[0]*q + d[1])*q + d[2])*q + d[3])*q + 1)
    q = p - 0.5
    r = q * q
    return (((((a[0]*r + a[1])*r + a[2])*r + a[3])*r + a[4])*r + a[5]) * q / \
           (((((b[0]*r + b[1])*r + b[2])*r + b[3])*r + b[4])*r + 1)


def required_n(edge: float, sigma: float, alpha: float = 0.05, power: float = 0.80) -> int:
    """Trades needed for a one-sided z test to detect a mean ``edge`` at sd ``sigma``."""
    if edge <= 0 or sigma <= 0:
        raise ValueError("edge and sigma must be positive")
    z = norm_ppf(1 - alpha) + norm_ppf(power)
    return int(math.ceil((z * sigma / edge) ** 2))


def bh_adjust(pvals) -> list[float]:
    """Benjamini-Hochberg adjusted p-values (q-values), in the input order."""
    p = np.asarray(pvals, dtype=float)
    m = len(p)
    if m == 0:
        return []
    order = np.argsort(p, kind="mergesort")
    ranked = p[order] * m / (np.arange(m) + 1)
    ranked = np.minimum.accumulate(ranked[::-1])[::-1]
    out = np.empty(m)
    out[order] = np.minimum(ranked, 1.0)
    return out.tolist()


def mean_sd(x) -> tuple[float, float]:
    a = np.asarray(x, dtype=float)
    if len(a) == 0:
        return float("nan"), float("nan")
    return float(a.mean()), float(a.std(ddof=1)) if len(a) > 1 else 0.0


def cluster_ids(times, cluster_seconds: int) -> np.ndarray:
    t = np.asarray(times, dtype=np.int64)
    return (t // int(cluster_seconds)).astype(np.int64)


def _cluster_sums(values: np.ndarray, clusters: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    uniq, inv = np.unique(clusters, return_inverse=True)
    sums = np.bincount(inv, weights=values, minlength=len(uniq))
    counts = np.bincount(inv, minlength=len(uniq)).astype(float)
    return sums, counts


def cluster_bootstrap(values, clusters, n_boot: int, seed: int) -> np.ndarray:
    """Bootstrap distribution of the pooled mean, resampling whole clusters with replacement.

    Trades on different instruments that close in the same window move together (one dollar
    factor), so the unit of resampling is the window, not the trade."""
    v = np.asarray(values, dtype=float)
    sums, counts = _cluster_sums(v, np.asarray(clusters))
    k = len(sums)
    rng = np.random.default_rng(seed)
    idx = rng.integers(0, k, size=(n_boot, k))
    return sums[idx].sum(axis=1) / counts[idx].sum(axis=1)


def cluster_bootstrap_p(values, clusters, n_boot: int = 5000, seed: int = 42) -> float:
    """One-sided p for H0: mean <= 0. Bootstrap means are re-centred on zero; the p-value is
    the share at or above the observed mean (with the +1 correction, so it is never 0)."""
    v = np.asarray(values, dtype=float)
    obs = float(v.mean())
    boot = cluster_bootstrap(v, clusters, n_boot, seed)
    centred = boot - obs
    return float((1 + np.sum(centred >= obs)) / (n_boot + 1))


def cluster_bootstrap_ci(values, clusters, level: float = 0.90, n_boot: int = 4000, seed: int = 42):
    boot = cluster_bootstrap(values, clusters, n_boot, seed)
    lo, hi = np.quantile(boot, [(1 - level) / 2, 1 - (1 - level) / 2])
    return float(lo), float(hi)


def max_drawdown(values) -> float:
    """Peak-to-trough fall of the cumulative sum, as a positive number (0 when none)."""
    a = np.asarray(values, dtype=float)
    if len(a) == 0:
        return 0.0
    cum = np.concatenate([[0.0], np.cumsum(a)])
    peak = np.maximum.accumulate(cum)
    return float((peak - cum).max())


def sprt_llr(values, delta: float, sigma: float) -> float:
    """Wald log-likelihood ratio of H1 (mean = delta) against H0 (mean = 0), normal, known sigma."""
    a = np.asarray(values, dtype=float)
    return float(np.sum((delta / sigma ** 2) * (a - delta / 2.0)))


def sprt_bounds(alpha: float, beta: float) -> tuple[float, float]:
    """(lower, upper): LLR at or below ``lower`` favours H0 (kill); at or above ``upper`` favours H1."""
    return math.log(beta / (1 - alpha)), math.log((1 - beta) / alpha)
