import numpy as np
import pytest

from conftest import make_bars, walk_bars
from fixtures.v1_zones import CausalZoneFade, V1ZoneFade, detect_zones_v1, fresh_zones_v1, to_zbars, PIP
from h2026.causality import CausalityError, choose_cuts, prefix_parity, require_causal
from h2026.costs import CostModel
from h2026.engine import Order, Strategy, run_engine
from h2026.instruments import HOURS_24_7, get_spec
from h2026.strategies import Breakout, LeakyPeek, WholeSeriesZScore


@pytest.fixture
def data():
    return walk_bars(700, seed=11, tf="H4", vol=0.003)


def test_clean_breakout_passes(data, eur):
    g = prefix_parity(lambda d: Breakout(20), data, eur, risk_usd=100)
    assert g.passed and g.status == "pass" and g.n_orders_full > 5 and g.n_cuts >= 10


def test_leaky_t_plus_1_fails(data, eur):
    g = prefix_parity(lambda d: LeakyPeek(d), data, eur, risk_usd=100)
    assert not g.passed and g.status == "fail" and g.divergences
    assert "peek" in g.divergences[0]["first_diff"]
    with pytest.raises(CausalityError):
        require_causal(lambda d: LeakyPeek(d), data, eur, risk_usd=100)


def test_whole_series_normalisation_fails(data, eur):
    g = prefix_parity(lambda d: WholeSeriesZScore(d), data, eur, risk_usd=100)
    assert not g.passed


def test_prefix_mode_alone_catches_t_plus_1(data, eur):
    g = prefix_parity(lambda d: LeakyPeek(d), data, eur, risk_usd=100, modes=("prefix",))
    assert not g.passed
    full_scan = prefix_parity(lambda d: LeakyPeek(d), data, eur, risk_usd=100, modes=("prefix",),
                              fail_fast=False, target_leak_rate=0.3)
    assert len(full_scan.divergences) > 5


def test_perturb_mode_alone_catches_t_plus_1(data, eur):
    g = prefix_parity(lambda d: LeakyPeek(d), data, eur, risk_usd=100, modes=("perturb",))
    assert not g.passed


def test_vacuous_strategy_fails_the_gate(data, eur):
    class Silent(Strategy):
        def on_bar(self, bar, ctx):
            return None
    g = prefix_parity(lambda d: Silent(), data, eur)
    assert not g.passed and g.status == "vacuous"
    assert prefix_parity(lambda d: Silent(), data, eur, allow_vacuous=True).passed


def test_leak_only_visible_at_anchored_cuts():
    """A strategy that peeks one bar ahead on ONE bar only: random cuts miss it,
    order-anchored cuts must catch it."""
    d = walk_bars(1000, seed=4, tf="H4")
    spec = get_spec("EURUSD").with_(hours=HOURS_24_7)

    class OneBarPeek(Strategy):
        def __init__(self, data):
            super().__init__()
            self.c = data.close.copy()

        def on_bar(self, bar, ctx):
            if bar.index == 613 and bar.index + 1 < len(self.c):
                return Order.enter(1 if self.c[bar.index + 1] > bar.close else -1, 0.01)
            if bar.index in (300, 800):
                return Order.enter(1, 0.01)
            return None

    # cuts that avoid 613/614 entirely cannot see the leak
    full = run_engine(d, OneBarPeek(d), spec)
    cuts, info = choose_cuts(len(d), full, n_uniform=6, n_anchored=12)
    assert 614 in cuts and 613 in cuts            # anchored on the order at 613
    g = prefix_parity(lambda x: OneBarPeek(x), d, spec, modes=("prefix",), n_uniform=6)
    assert not g.passed and g.divergences[0]["cut"] in (613, 614)


def test_known_gap_global_handle_leak_is_invisible(data, eur):
    """DOCUMENTED LIMIT: a strategy that reads the future through a global or a closure
    (not through the data the factory receives) passes the gate. The engine itself never
    shows the future; this is a code-review item, not something a black-box test can find."""
    full_close = data.close.copy()

    class ClosureLeak(Strategy):
        def on_bar(self, bar, ctx):
            if ctx.position is not None:
                return Order.close()
            if bar.index + 1 < len(full_close) and full_close[bar.index + 1] > bar.close:
                return Order.enter(1, 0.01)

    g = prefix_parity(lambda d: ClosureLeak(), data, eur, risk_usd=100, target_leak_rate=0.2)
    # in the prefix run the closure still sees the full array, so orders match: gate passes
    assert g.passed


# ------------------------------------------------------------ the v1 zone detector
def zone_series(n=420, leaky_cut=None):
    """Quiet alternating bars with two displacement candles (after the product test)."""
    rng = np.random.default_rng(0)
    o, h, l, c = [], [], [], []
    price = 1.10
    for i in range(n):
        body = 0.0004 + rng.uniform(0, 0.0002)
        up = i % 2 == 0
        oo, cc = (price, price + body) if up else (price + body, price)
        o.append(oo); c.append(cc)
        h.append(max(oo, cc) + 0.0002); l.append(min(oo, cc) - 0.0002)
    o, h, l, c = map(np.array, (o, h, l, c))
    for idx, bull in ((250, False), (330, True)):
        base = c[idx - 1]
        mv = 0.0040 * (1 if bull else -1)
        o[idx], c[idx] = base, base + mv
        h[idx], l[idx] = max(o[idx], c[idx]) + 0.0002, min(o[idx], c[idx]) - 0.0002
        lvl = c[idx]
        for j in range(idx + 1, n):
            b = abs(c[j] - o[j]) * (1 if c[j] >= o[j] else -1)
            o[j], c[j] = lvl, lvl + b
            h[j], l[j] = max(o[j], c[j]) + 0.0002, min(o[j], c[j]) - 0.0002
    # a retest bar into each zone after its impulse, so the fade rule fires
    return make_bars(o, h, l, c, tf="H4")


def test_v1_detector_zone_visible_before_its_impulse():
    d = zone_series()
    zones = detect_zones_v1(to_zbars(d))
    z = next(z for z in zones if z.impulse_bar_index == 250)
    assert z.created_bar_index < 250
    # v1 offers the zone from the bar after its base candle, i.e. before the impulse printed
    assert z in fresh_zones_v1(zones, z.created_bar_index + 1)
    assert z.created_bar_index + 1 <= 250


def test_v1_detector_prefix_differs_from_full():
    """Zone sets knowable at i differ between prefix and full detection (the L1 and L2 leaks)."""
    d = zone_series()
    full = detect_zones_v1(to_zbars(d))
    cut = 249                      # the bar before the impulse at 250 has closed
    pre = detect_zones_v1(to_zbars(d.prefix(cut + 1)))
    vis_full = {(z.top, z.bottom, z.created_bar_index) for z in fresh_zones_v1(full, cut)}
    vis_pre = {(z.top, z.bottom, z.created_bar_index) for z in fresh_zones_v1(pre, cut)}
    assert vis_full != vis_pre and any(z.impulse_bar_index == 250 for z in full)


def test_v1_zone_strategy_fails_gate_and_causal_rewrite_passes():
    d = zone_series()
    spec = get_spec("EURUSD").with_(hours=HOURS_24_7)
    leaky = prefix_parity(lambda x: V1ZoneFade(x), d, spec, risk_usd=100)
    assert leaky.status == "fail", leaky.summary()
    strat = V1ZoneFade(d)
    run_engine(d, strat, spec, risk_usd=100)
    assert strat.pre_impulse_orders >= 1       # entries taken before the impulse candle printed
    clean = prefix_parity(lambda x: CausalZoneFade(x), d, spec, risk_usd=100)
    assert clean.passed, clean.summary()
    assert clean.n_orders_full >= 1


# ------------------------------------------------------------ stated power
def test_required_samples_formula_matches_the_review_numbers():
    from h2026.causality import detectable_leak_rate, required_anchored_samples
    assert required_anchored_samples(0.1746) == 24
    assert required_anchored_samples(0.13) == 34
    assert required_anchored_samples(0.05) == 90
    assert required_anchored_samples(0.01) == 459
    assert detectable_leak_rate(24) == pytest.approx(0.1746, abs=1e-3)
    assert detectable_leak_rate(90) == pytest.approx(0.0498, abs=1e-3)
    with pytest.raises(ValueError):
        required_anchored_samples(0.0)


def test_default_gate_is_adaptive_and_states_its_power(data, eur):
    g = prefix_parity(lambda d: Breakout(20), data, eur, risk_usd=100)
    assert g.target_leak_rate == 0.05
    assert g.exhaustive or g.n_anchored_orders == 90
    assert "anchored" in g.summary() and ("exhaustive" in g.power_statement()
                                          or "99% probability" in g.power_statement())
    d = g.to_dict()
    assert "power_statement" in d and d["target_leak_rate"] == 0.05


def test_few_orders_means_every_order_is_anchored(eur):
    d = walk_bars(300, seed=8, tf="H4", vol=0.004)
    g = prefix_parity(lambda x: Breakout(40, 20), d, eur, risk_usd=100)
    assert g.exhaustive and g.n_anchored_orders == g.n_orders_full


def test_one_in_five_leak_is_caught_across_seeds(eur):
    """A leak that affects every fifth order (20 per cent) must be found at the default setting."""
    d = walk_bars(1200, seed=15, tf="H4", vol=0.004)

    class Leak20(Strategy):
        def __init__(self, data):
            super().__init__()
            self.c = data.close.copy(); self.k = 0

        def on_bar(self, bar, ctx):
            if ctx.position is not None:
                return Order.close()
            if bar.index % 6 == 0 and bar.index + 1 < len(self.c):
                self.k += 1
                up = self.c[bar.index + 1] > bar.close if self.k % 5 == 0 else (len(ctx.history) > 1 and bar.close > ctx.history.close[-2])
                return Order.enter(1 if up else -1, 0.01)

    found = [not prefix_parity(lambda x: Leak20(x), d, eur, risk_usd=100, seed=s).passed
             for s in range(5)]
    assert all(found)
