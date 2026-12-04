import json

import numpy as np
import pytest

from strategy_factory import stats
from strategy_factory.spec import FactorySpec, SpecError, validate_spec

from .helpers import make_spec

SHA = "a" * 64


def test_spec_hash_is_stable_and_changes_with_any_field():
    a, b = make_spec(SHA), make_spec(SHA)
    assert a.hash() == b.hash() and len(a.hash()) == 64
    assert make_spec(SHA, n_gate=151).hash() != a.hash()
    assert make_spec(SHA, params={"stop_mult": 2.9, "atr_n": 14}).hash() != a.hash()


def test_spec_roundtrips_through_json():
    a = make_spec(SHA)
    b = FactorySpec.from_json(json.dumps(a.to_dict()))
    assert b.hash() == a.hash() and b.universe == a.universe


def test_validate_flags_bad_specs():
    assert validate_spec(make_spec(SHA)) == []
    assert any("spec_id" in p for p in validate_spec(make_spec(SHA, spec_id="X1")))
    assert any("cost" in p.lower() for p in validate_spec(make_spec(SHA, gross=0.01, cost=0.05)))
    assert any("V2" in p or "event" in p.lower() for p in validate_spec(make_spec(SHA, target="V2")))
    assert any("universe" in p.lower() for p in validate_spec(make_spec(SHA, universe=())))


def test_bh_adjust_matches_hand_calculation():
    q = stats.bh_adjust([0.01, 0.04, 0.03, 0.20])
    assert q == pytest.approx([0.04, 0.0533333, 0.0533333, 0.20], abs=1e-6)
    assert stats.bh_adjust([0.5]) == [0.5]


def test_required_n_matches_normal_formula():
    n = stats.required_n(0.1, 0.5, 0.05, 0.8)
    z = stats.norm_ppf(0.95) + stats.norm_ppf(0.8)
    assert n == int(np.ceil((z * 0.5 / 0.1) ** 2))


def test_norm_ppf_inverts_cdf():
    for p in (0.01, 0.2, 0.5, 0.9, 0.999):
        assert stats.norm_cdf(stats.norm_ppf(p)) == pytest.approx(p, abs=1e-6)


def test_cluster_bootstrap_p_separates_signal_from_noise():
    rng = np.random.default_rng(1)
    t = np.arange(600) * 86400 // 2
    cl = stats.cluster_ids(t, 7 * 86400)
    assert stats.cluster_bootstrap_p(rng.normal(0.2, 1, 600), cl, 2000, 1) < 0.01
    assert stats.cluster_bootstrap_p(rng.normal(0.0, 1, 600), cl, 2000, 1) > 0.05


def test_max_drawdown_and_sprt():
    assert stats.max_drawdown([1, -2, -3, 4, -1]) == pytest.approx(5.0)
    assert stats.max_drawdown([1, 1, 1]) == 0.0
    lo, hi = stats.sprt_bounds(0.05, 0.10)
    assert lo < 0 < hi
    bad = np.full(60, -0.2)
    assert stats.sprt_llr(bad, 0.1, 0.3) < lo
