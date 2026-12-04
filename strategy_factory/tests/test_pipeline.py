import json

import numpy as np
import pytest

from strategy_factory import graveyard
from strategy_factory.multiplicity import build_family, recheck_promotions, required_prior_tests
from strategy_factory.rules import RuleError, get_rule, rule_hash, strategy_factory
from strategy_factory.spec import KillRules
from strategy_factory.store import FactoryStore

from .helpers import World, make_spec, T0


def test_planted_edge_is_alive_and_hands_off(tmp_path):
    w = World(tmp_path, rho=0.35, seed=3).start()
    out = w.step(900)
    assert out["evaluated"]["verdict"] == "alive", out
    ev = w.store.evaluation(w.sid)["result"]
    assert all(ok for ok, _ in ev["checks"].values()), ev["checks"]
    assert ev["null"]["p_ge"] <= 0.1
    path = w.factory.handoff(w.sid, now=w.as_of(900))
    pkg = json.loads(path.read_text())
    assert pkg["target"] == "V1" and pkg["v1_candidate_spec"]["id"] == "V3-SF-T001"
    # the haircut halves the declared edge and V1's own power rule sets min_trades
    assert pkg["v1_candidate_spec"]["declared_gross_edge_r"] == pytest.approx(
        pkg["cost_audit"]["measured_gross_r"] * 0.5, abs=1e-3)
    assert w.store.status(w.sid) == "handed_off"
    w.factory.approve(w.sid, "Fiyin", "ok", now=w.as_of(900))
    assert w.store.status(w.sid) == "approved"
    assert w.store.verify() == (True, "ok")


def test_zero_edge_is_not_promoted_and_goes_to_graveyard(tmp_path):
    w = World(tmp_path, rho=0.0, seed=5, kill=KillRules(min_trades_for_sequential=10_000)).start()
    out = w.step(1500)
    assert out["evaluated"]["verdict"] in ("dead", "parked_weak_effect")
    g = graveyard.entries(w.store)
    assert len(g) == 1 and g[0]["spec_id"] == w.sid
    with pytest.raises(Exception):
        w.factory.handoff(w.sid, now=w.as_of(1500))


def test_evaluation_is_a_single_look(tmp_path):
    w = World(tmp_path, rho=0.35, seed=3).start()
    w.step(900)
    again = w.step(1500)
    assert again.get("skipped", "").startswith("state")
    assert len(w.store.events("evaluated", w.sid)) == 1


def test_shadow_is_deterministic_across_stores(tmp_path):
    a = World(tmp_path / "a", rho=0.35, seed=3).start()
    b = World(tmp_path / "b", rho=0.35, seed=3).start()
    a.step(900), b.step(900)
    ra, rb = a.store.evaluation(a.sid)["result"], b.store.evaluation(b.sid)["result"]
    for k in ("mean_net_r", "p_raw", "q_adj", "verdict", "n"):
        assert ra[k] == rb[k]
    assert a.store.tape(a.sid).prefix_sha256() == b.store.tape(b.sid).prefix_sha256()


def test_tape_is_prefix_stable_as_bars_grow(tmp_path):
    w = World(tmp_path, rho=0.35, seed=3, n_gate=100_000, accept_underpowered=True).start()
    w.step(700)
    before = w.store.tape(w.sid).rows()
    w.step(1100)
    after = w.store.tape(w.sid).rows()
    assert len(after) > len(before) > 0
    assert after[:len(before)] == before


def test_null_separates_timing_from_drift(tmp_path):
    """Drifting prices make any always-long rule look good; the random-entry null must not credit it."""
    from strategy_factory.null import random_entry_null
    from strategy_factory.runner import replay_pair, trade_row
    from .helpers import ISPEC, ISPECS, ar1_bars, costs_small
    bars = ar1_bars(1600, 0.0, seed=2)
    drift = np.linspace(0, 0.35, len(bars))
    from h2026.data import BarData
    f = np.exp(drift)
    bars = BarData("EURUSD", "H1", bars.tf_seconds, bars.time, bars.open * f, bars.high * f, bars.low * f,
                   bars.close * f, bars.volume)
    w = World(tmp_path, rho=0.0, seed=2)
    spec = w.spec
    counted, *_ = replay_pair(spec, bars, ISPEC, costs_small())
    rows = [trade_row(spec.spec_id, t, bars) for t in counted]
    res = random_entry_null(spec, rows, {("EURUSD", "H1"): bars}, costs_small(), ISPECS, n_runs=40, seed=1)
    assert res.p_ge > 0.1  # the rule's mean is not unusual against drift-matched random entries


def test_rule_hash_is_frozen_and_checked(tmp_path):
    w = World(tmp_path)
    assert get_rule("test_momentum_one").code_sha256 == rule_hash("test_momentum_one")
    bad = make_spec(w.sha)
    bad = type(bad).from_dict({**bad.to_dict(), "rule_code_sha256": "0" * 64})
    with pytest.raises(RuleError):
        strategy_factory(bad)
    assert not w.factory.register(bad, now=w.now0).ok


def test_intake_guards(tmp_path):
    w = World(tmp_path)
    ok = w.factory.register(w.spec, now=w.now0)
    assert ok.ok
    # same rule, params and universe again
    dup = make_spec(w.sha, spec_id="SF-T002", prior_tests=1)
    r = w.factory.register(dup, now=w.now0)
    assert not r.ok and any("same rule" in p for p in r.problems)
    # a second variant of the same idea must declare the earlier look
    var = make_spec(w.sha, spec_id="SF-T003", params={"stop_mult": 2.0, "atr_n": 14})
    r = w.factory.register(var, now=w.now0)
    assert not r.ok and any("prior_tests" in p for p in r.problems)
    var2 = make_spec(w.sha, spec_id="SF-T003", params={"stop_mult": 2.0, "atr_n": 14}, prior_tests=1)
    assert w.factory.register(var2, now=w.now0).ok
    # rejections are logged and consume no test
    assert len(w.store.registered()) == 2
    assert len(w.store.events("intake_rejected")) == 2


def test_intake_rejects_backdated_and_tampered_and_underpowered(tmp_path):
    w = World(tmp_path)
    late = w.factory.register(w.spec, now=w.now0 + 5 * 86400)
    assert not late.ok and any("past" in p for p in late.problems)
    (w.lab / "PREREG.md").write_text("changed after the fact\n")
    tam = w.factory.register(w.spec, now=w.now0)
    assert not tam.ok and any("pre-registration hash" in p for p in tam.problems)
    w2 = World(tmp_path / "x")
    weak = make_spec(w2.sha, n_gate=20)
    r = w2.factory.register(weak, now=w2.now0)
    assert not r.ok and any("underpowered" in p for p in r.problems)
    ok = make_spec(w2.sha, n_gate=20, accept_underpowered=True)
    assert w2.factory.register(ok, now=w2.now0).ok


def test_underpowered_spec_can_never_be_dead(tmp_path):
    w = World(tmp_path, rho=0.0, seed=5, n_gate=20, accept_underpowered=True,
              kill=KillRules(min_trades_for_sequential=10_000)).start()
    out = w.step(1500)
    assert out["evaluated"]["verdict"] in ("parked_insufficient_n", "parked_weak_effect")
    assert out["evaluated"]["verdict"] != "dead"


def test_cost_contract_mismatch_blocks_admission(tmp_path):
    from h2026.costs import CostModel
    w = World(tmp_path)
    assert w.factory.register(w.spec, now=w.now0).ok
    w.factory.costs = w.factory.runner.costs = CostModel(
        spread_tables={"EURUSD": {h: 2.0 for h in range(24)}}, slippage_pips={"EURUSD": 0.0})
    a = w.factory.admit(w.sid, now=w.now0)
    assert not a["admitted"] and w.store.status(w.sid) == "admission_failed"
    assert graveyard.entries(w.store)[0]["label"] == "admission_failed"


def test_leaky_rule_fails_the_causality_gate(tmp_path):
    w = World(tmp_path, rule_id="test_leaky", params={}, idea_key="leak")
    from .helpers import Leaky  # noqa: F401
    assert w.factory.register(w.spec, now=w.now0).ok
    # the leaky strategy needs the full series, so admit it with the full bars as history
    w.factory.history_feed = w.factory.feed
    a = w.factory.admit(w.sid, now=w.now0)
    assert not a["admitted"]
    assert any("causality" in p for p in a["problems"])


def test_sequential_kill_when_edge_is_absent(tmp_path):
    w = World(tmp_path, rho=-0.3, seed=7, n_gate=100_000, accept_underpowered=True).start()
    out = w.step(1500)
    assert "killed" in out and {h["rule"] for h in out["killed"]} & {"sequential", "drawdown"}
    assert w.store.status(w.sid) == "killed"
    assert graveyard.entries(w.store)[-1]["label"] == "killed"


def test_drawdown_kill(tmp_path):
    w = World(tmp_path, rho=-0.3, seed=7, n_gate=100_000, accept_underpowered=True,
              kill=KillRules(max_drawdown_r=1.0, min_trades_for_sequential=10_000)).start()
    out = w.step(1200)
    assert [h["rule"] for h in out["killed"]] == ["drawdown"]


def test_cost_blowup_kill_from_demo_fills(tmp_path):
    w = World(tmp_path, rho=0.35, seed=3, n_gate=100_000, accept_underpowered=True,
              kill=KillRules(min_trades_for_sequential=10_000, min_trades_for_cost_kill=5)).start()
    w.step(600)
    rows = [{"symbol": "EURUSD", "timeframe": "H1", "entry_time": T0 + 500_000 + i * 3600,
             "exit_time": T0 + 503_600 + i * 3600, "net_R": 0.0, "gross_R": 0.05, "cost_R": 0.05} for i in range(6)]
    assert w.factory.ingest_demo_rows(w.sid, rows) == 6
    out = w.step(700)
    assert [h["rule"] for h in out["killed"]] == ["cost_blowup"]


def test_expiry_when_trades_are_too_rare(tmp_path):
    w = World(tmp_path, rho=0.35, seed=3, n_gate=100_000, accept_underpowered=True,
              kill=KillRules(max_shadow_days=2, min_trades_for_sequential=10_000)).start()
    out = w.step(900)
    assert out.get("expired") and w.store.status(w.sid) == "expired"
    assert graveyard.entries(w.store)[-1]["label"] == "parked_insufficient_n"


def test_manual_and_global_kill(tmp_path):
    w = World(tmp_path, rho=0.35, seed=3, n_gate=100_000, accept_underpowered=True).start()
    w.factory.kill(w.sid, "operator stopped it", "Fiyin", now=w.now0)
    assert w.store.status(w.sid) == "killed"
    w2 = World(tmp_path / "g", rho=0.35, seed=3).start()
    w2.factory.engage_global_kill("stop everything")
    assert w2.step(900)["skipped"] == "FACTORY_KILL"
    assert w2.store.evaluation(w2.sid) is None


def test_graveyard_chain_detects_tampering(tmp_path):
    w = World(tmp_path, rho=0.0, seed=5, kill=KillRules(min_trades_for_sequential=10_000)).start()
    w.step(1500)
    assert w.store.verify()[0]
    p = w.store.root / "graveyard.jsonl"
    lines = p.read_text().splitlines()
    rec = json.loads(lines[0])
    rec["n"] = 999
    lines[0] = json.dumps(rec)
    p.write_text("\n".join(lines) + "\n")
    assert not FactoryStore(w.store.root).verify()[0]


def test_tape_tamper_is_caught_by_checkpoint(tmp_path):
    w = World(tmp_path, rho=0.35, seed=3, n_gate=100_000, accept_underpowered=True).start()
    w.step(700)
    p = w.store.root / "tapes" / f"{w.sid}.jsonl"
    lines = p.read_text().splitlines()
    rec = json.loads(lines[0])
    rec["net_R"] += 1.0
    lines[0] = json.dumps(rec, sort_keys=True)
    p.write_text("\n".join(lines) + "\n")
    ok, msg = w.store.verify_tape(w.sid)
    assert not ok
    out = w.step(800)
    assert "killed" in out and out["killed"][0]["rule"] in ("tape_integrity", "tape_conflict")


def test_multiplicity_family_and_recheck(tmp_path):
    w = World(tmp_path, rho=0.35, seed=3).start()
    w.step(900)
    q1 = w.store.evaluation(w.sid)["result"]["q_adj"]
    # three more registered but unevaluated specs enlarge the family and the recheck shows it
    for i, sm in enumerate((1.0, 1.5, 2.0), start=2):
        s = make_spec(w.sha, spec_id=f"SF-T00{i}", params={"stop_mult": sm, "atr_n": 14}, prior_tests=1 + (i - 2))
        assert w.factory.register(s, now=w.now0).ok
    fam = build_family(w.store)
    assert fam.n_specs == 4 and fam.n_prior == 0 + 1 + 2 + 3 and fam.m == 10
    rc = recheck_promotions(w.store)
    assert rc and rc[0]["q_now"] == pytest.approx(min(1.0, q1 * 10), rel=1e-6)
    assert required_prior_tests(w.store, make_spec(w.sha, spec_id="SF-T009"))["factory"] == 4


def test_v1_handoff_fields_match_v1_candidate_spec(tmp_path):
    import ast
    from pathlib import Path
    v1 = Path(__file__).resolve().parents[3] / "v1-improvement-loop" / "agent" / "improvement" / "candidates.py"
    if not v1.exists():
        pytest.skip("V1 worktree not present")
    tree = ast.parse(v1.read_text())
    fields = None
    for node in ast.walk(tree):
        if isinstance(node, ast.ClassDef) and node.name == "CandidateSpec":
            fields = {n.target.id for n in node.body if isinstance(n, ast.AnnAssign)}
    assert fields
    w = World(tmp_path, rho=0.35, seed=3).start()
    w.step(900)
    pkg = json.loads(w.factory.handoff(w.sid, now=w.as_of(900)).read_text())
    given = set(pkg["v1_candidate_spec"])
    assert given <= fields, f"fields V1 does not know: {sorted(given - fields)}"


def test_v2_handoff_carries_event_rule_not_bars(tmp_path):
    w = World(tmp_path, rho=0.35, seed=3, target="V2",
              target_params={"event_classes": ["FOMC"], "mode": "fade", "calendar_sha256": "b" * 64,
                             "entry_offset_min": 5, "hold_minutes": 60}).start()
    w.step(900)
    pkg = json.loads(w.factory.handoff(w.sid, now=w.as_of(900)).read_text())
    assert pkg["target"] == "V2" and pkg["v2_event_rule"]["event_classes"] == ["FOMC"]
    assert "v1_candidate_spec" not in pkg


def test_handoff_refused_without_a_passed_gate(tmp_path):
    w = World(tmp_path, rho=0.35, seed=3).start()
    with pytest.raises(Exception):
        w.factory.handoff(w.sid, now=w.now0)
