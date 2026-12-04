"""Error rates of the whole gate on synthetic series: the factory must rarely promote noise and
usually promote a planted edge. Seeds are fixed, so these are reproducible, not statistical flukes."""
from strategy_factory.spec import KillRules

from .helpers import World


def _run(tmp, rho, seed):
    w = World(tmp, rho=rho, seed=seed, n_bars=1300, kill=KillRules(min_trades_for_sequential=10_000)).start()
    out = w.step(1250)
    return out["evaluated"]["verdict"] if "evaluated" in out else "killed"


def test_pure_noise_is_almost_never_promoted(tmp_path):
    verdicts = [_run(tmp_path / f"n{s}", 0.0, 100 + s) for s in range(24)]
    assert verdicts.count("alive") <= 1, verdicts


def test_planted_edge_is_usually_found(tmp_path):
    verdicts = [_run(tmp_path / f"p{s}", 0.35, 200 + s) for s in range(8)]
    assert verdicts.count("alive") >= 6, verdicts
