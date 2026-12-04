import json
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from h2026.data import SealAlreadyOpened, SealConfig, SealedSpanError, load_bars
from h2026.ledger import Ledger


@pytest.fixture
def parquet(tmp_path):
    idx = pd.date_range("2024-06-01", "2025-03-01", freq="1D", tz="UTC")
    n = len(idx)
    px = 1.1 + np.arange(n) * 1e-4
    df = pd.DataFrame({"open": px, "high": px + 1e-3, "low": px - 1e-3, "close": px + 1e-4,
                       "volume": 1.0}, index=idx)
    p = tmp_path / "EURUSD_D1.parquet"
    df.to_parquet(p)
    return p


SEAL = SealConfig("2025-01-01", {})


def test_sealed_bars_raise_by_default(parquet):
    with pytest.raises(SealedSpanError, match="sealed bars"):
        load_bars(parquet, "EURUSD", "D1", seal=SEAL)


def test_request_ending_before_seal_loads(parquet):
    d = load_bars(parquet, "EURUSD", "D1", seal=SEAL, end="2024-12-31")
    assert d.span[1].startswith("2024-12-31") and not d.touched_sealed


def test_request_starting_inside_seal_raises(parquet):
    with pytest.raises(SealedSpanError):
        load_bars(parquet, "EURUSD", "D1", seal=SEAL, start="2025-02-01", end="2025-02-10")


def test_clip_sealed_drops_sealed_bars_and_returns_none_of_them(parquet):
    d = load_bars(parquet, "EURUSD", "D1", seal=SEAL, clip_sealed=True)
    assert d.span[1].startswith("2024-12-31") and len(d) == 214
    assert pd.Timestamp(d.time.max(), unit="s", tz="UTC") < pd.Timestamp("2025-01-01", tz="UTC")


def test_per_file_seal_start_overrides_default(parquet, tmp_path):
    cfg = SealConfig("2025-01-01", {"EURUSD_D1.parquet": {"sealed_from": "2024-09-01"}})
    with pytest.raises(SealedSpanError):
        load_bars(parquet, "EURUSD", "D1", seal=cfg, end="2024-12-31")
    assert len(load_bars(parquet, "EURUSD", "D1", seal=cfg, end="2024-08-31")) == 92


def test_open_seal_once_logged_and_enables_loading(parquet, tmp_path):
    led = Ledger(tmp_path / "led.jsonl")
    with pytest.raises(SealedSpanError):
        load_bars(parquet, "EURUSD", "D1", seal=SEAL, ledger=led, study_id="S1")
    rec = led.open_seal("S1", files=["EURUSD_D1.parquet"], reason="final test", prereg_ref="prereg/S1.md")
    assert rec["type"] == "seal_open" and rec["seq"] == 1
    d = load_bars(parquet, "EURUSD", "D1", seal=SEAL, ledger=led, study_id="S1")
    assert d.touched_sealed and len(d) == 274
    # another study is not covered
    with pytest.raises(SealedSpanError):
        load_bars(parquet, "EURUSD", "D1", seal=SEAL, ledger=led, study_id="S2")
    # a second opening for the same study is refused
    with pytest.raises(SealAlreadyOpened):
        led.open_seal("S1", files=["EURUSD_D1.parquet"], reason="again")
    assert [r["type"] for r in led.records()] == ["seal_open"]


def test_open_seal_needs_explicit_files_and_reason(tmp_path):
    led = Ledger(tmp_path / "led.jsonl")
    for kw in (dict(study_id="", files=["a"], reason="r"), dict(study_id="s", files=[], reason="r"),
               dict(study_id="s", files=["a"], reason="")):
        with pytest.raises(ValueError):
            led.open_seal(**kw)


def test_default_seal_config_file_is_2025():
    cfg = SealConfig.load()
    assert cfg.default_sealed_from == "2025-01-01"
    lo, hi = cfg.span("SOMETHING_ELSE.parquet")
    assert pd.Timestamp(lo, unit="s", tz="UTC") == pd.Timestamp("2025-01-01", tz="UTC") and hi == float("inf")


# ------------------------------------------------------------------ ledger
def reg(led, study="S", params=None, sharpe=0.05, instruments=("EURUSD",), n=400, seed=0, tf="D1"):
    rng = np.random.default_rng(seed)
    days = (np.arange(n) + 19000) * 86400
    r = rng.normal(0.0, 1.0, n) * 0.1
    return led.register_trial(study_id=study, strategy_id="x", params=params or {"a": 1},
                              instruments=list(instruments), timeframe=tf,
                              data_spans=[{"first": "2020", "last": "2021"}], touched_sealed=False,
                              gate={"passed": True}, status="ok",
                              stats={"sharpe_per_obs": sharpe}, daily_returns=(days, r))


def test_append_only_chain_and_count(tmp_path):
    led = Ledger(tmp_path / "l.jsonl")
    for i in range(3):
        reg(led, params={"a": i}, seed=i)
    assert led.trial_count() == 3 and led.trial_count(study_id="S") == 3
    assert led.trial_count(study_id="other") == 0
    ok, msg = led.verify()
    assert ok, msg
    recs = led.records()
    assert [r["seq"] for r in recs] == [1, 2, 3] and recs[1]["prev_hash"] == recs[0]["hash"]
    assert recs[0]["touched_sealed"] is False and recs[0]["instruments"] == ["EURUSD"]


def test_tampering_is_detected(tmp_path):
    led = Ledger(tmp_path / "l.jsonl")
    for i in range(3):
        reg(led, params={"a": i}, seed=i)
    lines = led.path.read_text().splitlines()
    rec = json.loads(lines[1]); rec["params"] = {"a": 999}
    lines[1] = json.dumps(rec, sort_keys=True)
    led.path.write_text("\n".join(lines) + "\n")
    ok, msg = led.verify()
    assert not ok and "line 2" in msg
    # deleting a line breaks the chain too
    led.path.write_text("\n".join(lines[:1] + lines[2:]) + "\n")
    assert not led.verify()[0]


def test_failed_gate_counts_as_a_trial(tmp_path):
    led = Ledger(tmp_path / "l.jsonl")
    led.register_trial(study_id="S", strategy_id="leak", params={}, instruments=["EURUSD"],
                       timeframe="D1", data_spans=[{"first": "a", "last": "b"}],
                       touched_sealed=False, gate={"passed": False}, status="gate_failed")
    assert led.trial_count(study_id="S") == 1


def test_dsr_falls_as_trial_count_rises(tmp_path):
    led = Ledger(tmp_path / "l.jsonl")
    rng = np.random.default_rng(1)
    r = rng.normal(0.02, 1.0, 750)
    d1 = led.deflated_sharpe(r, n_trials=1)["dsr"]
    d10 = led.deflated_sharpe(r, n_trials=10)["dsr"]
    d500 = led.deflated_sharpe(r, n_trials=500)["dsr"]
    assert d1 > d10 > d500 and 0 <= d500 <= 1


def test_dsr_matches_purgedcv_directly(tmp_path):
    from purgedcv import deflated_sharpe_ratio
    led = Ledger(tmp_path / "l.jsonl")
    for i, sh in enumerate((0.01, 0.03, -0.02, 0.05)):
        reg(led, params={"a": i}, sharpe=sh, seed=i)
    r = np.random.default_rng(5).normal(0.03, 1, 500)
    out = led.deflated_sharpe(r, study_id="S", include_current=False)
    var = float(np.var([0.01, 0.03, -0.02, 0.05], ddof=1))
    assert out["n_trials"] == 4
    assert out["dsr"] == pytest.approx(deflated_sharpe_ratio(r, 4, var))
    # counting the current run adds one trial and its Sharpe
    out2 = led.deflated_sharpe(r, study_id="S", include_current=True)
    assert out2["n_trials"] == 5


def test_pbo_runs_on_stored_series_and_is_near_half_for_noise(tmp_path):
    led = Ledger(tmp_path / "l.jsonl")
    for i in range(12):
        reg(led, params={"a": i}, seed=100 + i, n=480)
    res = led.pbo("S", "D1", ["EURUSD"], n_splits=8)
    assert res["n_configs"] == 12 and 0.0 <= res["pbo"] <= 1.0
    assert led.pbo("S", "D1", ["GBPUSD"])["n_configs"] == 0     # other instrument set


def test_returns_file_hash_checked(tmp_path):
    led = Ledger(tmp_path / "l.jsonl")
    rec = reg(led)
    f = led.returns_dir / rec["returns_file"]
    led.load_returns(rec)
    f.write_bytes(f.read_bytes() + b"x")
    from h2026.ledger import LedgerError
    with pytest.raises(LedgerError):
        led.load_returns(rec)


# ------------------------------------------------------------------ trust and seal formats
from h2026.data import BurntSpanError, TrustConfig, UntrustedDataError  # noqa: E402


def _sha(p):
    import hashlib
    return hashlib.sha256(p.read_bytes()).hexdigest()


def test_trust_file_blocks_untrusted_unlisted_and_changed_files(parquet, tmp_path):
    kw = dict(seal=SEAL, end="2024-12-31")
    ok = TrustConfig.from_dict({"files": {"EURUSD_D1.parquet": {"status": "TRUSTED", "sha256": _sha(parquet)}}})
    d = load_bars(parquet, "EURUSD", "D1", trust=ok, **kw)
    assert d.trust == "TRUSTED"
    for doc, why in (({"files": {"EURUSD_D1.parquet": {"status": "QUARANTINED"}}}, "QUARANTINED"),
                     ({"files": {"OTHER.parquet": "TRUSTED"}}, "not listed"),
                     ({"files": {"EURUSD_D1.parquet": {"status": "TRUSTED", "sha256": "0" * 64}}}, "SHA-256")):
        with pytest.raises(UntrustedDataError, match=why):
            load_bars(parquet, "EURUSD", "D1", trust=TrustConfig.from_dict(doc), **kw)


@pytest.mark.parametrize("make_doc", [
    lambda p: {"EURUSD_D1.parquet": "trusted"},
    lambda p: {"files": {"/some/dir/EURUSD_D1.parquet": "TRUSTED"}},
    lambda p: {"files": [{"path": str(p), "verdict": "TRUSTED"}]},
    lambda p: {"files": {"EURUSD_D1.parquet": {"trusted": True}}},
    lambda p: {"files": [{"name": "EURUSD_D1.parquet", "trust": "TRUSTED", "sha256": _sha(p)}]},
    lambda p: {"files": [{"file": "EURUSD_D1.parquet", "path": str(p), "verdict": "TRUSTED-WITH-CAVEAT",
                          "sha256": _sha(p), "loader_rules": {}, "burnt_from": None}]},
])
def test_trust_accepts_several_shapes(make_doc, parquet):
    TrustConfig.from_dict(make_doc(parquet)).check(parquet, _sha(parquet))


REAL_MANIFEST = Path(__file__).resolve().parents[2] / "data_trust.json"
REAL_SEALS = Path(__file__).resolve().parents[2] / "proposed_seals.json"


def _entry(parquet, **kw):
    e = {"file": parquet.name, "path": str(parquet), "sha256": _sha(parquet),
         "verdict": "TRUSTED-WITH-CAVEAT", "loader_rules": {}, "burnt_from": None, "reason": "r"}
    e.update(kw)
    return e


def test_same_basename_in_two_stores_is_matched_by_path_and_quarantine_wins(parquet, tmp_path):
    other = tmp_path / "copy" / "EURUSD_D1.parquet"
    other.parent.mkdir()
    other.write_bytes(parquet.read_bytes())
    cfg = TrustConfig.from_dict({"files": [_entry(parquet), _entry(other, verdict="QUARANTINED")]})
    cfg.check(parquet, _sha(parquet))
    with pytest.raises(UntrustedDataError, match="QUARANTINED"):
        cfg.check(other, _sha(other))
    with pytest.raises(UntrustedDataError, match="not listed"):
        cfg.check(tmp_path / "third" / "EURUSD_D1.parquet", _sha(parquet))


def test_loader_rules_are_applied_before_the_request(parquet):
    cfg = TrustConfig.from_dict({"files": [_entry(parquet, loader_rules={
        "usable_from": "2024-07-01", "clip_to": "2024-12-15"})]})
    d = load_bars(parquet, "EURUSD", "D1", seal=SEAL, trust=cfg, clip_sealed=True)
    assert d.span[0].startswith("2024-07-01") and d.span[1].startswith("2024-12-15")
    assert d.trust == "TRUSTED-WITH-CAVEAT" and d.rules_applied["usable_from"] == "2024-07-01"
    cf = TrustConfig.from_dict({"files": [_entry(parquet, loader_rules={"clip_from": "2024-08-01"})]})
    d = load_bars(parquet, "EURUSD", "D1", seal=SEAL, trust=cf, clip_sealed=True)
    assert d.span[1].startswith("2024-07-31")          # clip_from is exclusive


def test_flat_zero_volume_off_grid_and_unknown_rules(tmp_path):
    idx = pd.DatetimeIndex(["2024-03-04 00:00", "2024-03-04 04:00", "2024-03-04 08:00",
                            "2024-03-04 12:00:30", "2024-03-04 16:00"], tz="UTC")
    df = pd.DataFrame({"open": [1.1, 1.1, 1.1, 1.1, 1.1], "high": [1.2, 1.1, 1.2, 1.2, 1.2],
                       "low": [1.0, 1.1, 1.0, 1.0, 1.0], "close": [1.1] * 5,
                       "volume": [5.0, 0.0, 0.0, 5.0, 5.0]}, index=idx)
    p = tmp_path / "X_H4.parquet"
    df.to_parquet(p)
    def n(rules):
        cfg = TrustConfig.from_dict({"files": [_entry(p, loader_rules=rules)]})
        return len(load_bars(p, "X", "H4", seal=SEAL, trust=cfg))
    assert n({}) == 5
    assert n({"drop_flat_zero_volume": True}) == 4          # only the flat one with zero volume
    assert n({"drop_zero_volume": True}) == 3
    assert n({"drop_off_grid": True}) == 4
    cfg = TrustConfig.from_dict({"files": [_entry(p, loader_rules={"mystery_rule": 1})]})
    with pytest.raises(UntrustedDataError, match="unknown loader rule"):
        load_bars(p, "X", "H4", seal=SEAL, trust=cfg)


def test_burnt_span_needs_validation_only_and_is_flagged(parquet):
    cfg = TrustConfig.from_dict({"files": [_entry(parquet, burnt_from="2024-12-01")]})
    kw = dict(seal=SEAL, trust=cfg, end="2024-12-31")
    with pytest.raises(BurntSpanError, match="BURNT"):
        load_bars(parquet, "EURUSD", "D1", **kw)
    d = load_bars(parquet, "EURUSD", "D1", clip_sealed=True, **kw)        # clipping drops the burnt tail
    assert not d.touched_burnt and d.span[1].startswith("2024-11-30")
    d = load_bars(parquet, "EURUSD", "D1", validation_only=True, **kw)    # explicit validation use
    assert d.touched_burnt and d.burnt_from == "2024-12-01" and d.span[1].startswith("2024-12-31")
    d = load_bars(parquet, "EURUSD", "D1", seal=SEAL, trust=cfg, end="2024-11-30")
    assert not d.touched_burnt


def test_burnt_bars_inside_the_seal_need_both_the_open_seal_and_validation_only(parquet, tmp_path):
    """EURUSD style: burnt from 2025-01-01, which is also sealed."""
    cfg = TrustConfig.from_dict({"files": [_entry(parquet, burnt_from="2025-01-01")]})
    led = Ledger(tmp_path / "led.jsonl")
    led.open_seal("S1", files=["EURUSD_D1.parquet"], reason="validation look")
    with pytest.raises(BurntSpanError):                                    # seal open is not enough
        load_bars(parquet, "EURUSD", "D1", seal=SEAL, trust=cfg, ledger=led, study_id="S1")
    with pytest.raises(SealedSpanError):                                   # validation_only is not enough
        load_bars(parquet, "EURUSD", "D1", seal=SEAL, trust=cfg, validation_only=True)
    d = load_bars(parquet, "EURUSD", "D1", seal=SEAL, trust=cfg, ledger=led, study_id="S1",
                  validation_only=True)
    assert d.touched_sealed and d.touched_burnt and len(d) == 274


def test_burnt_from_in_the_seal_file_is_enforced_without_a_trust_manifest(parquet):
    seal = SealConfig.from_dict({"default_sealed_from": "2030-01-01", "files": {
        "EURUSD_D1.parquet": {"sealed_from": "2030-01-01", "burnt_from": "2024-10-01", "status": "BURNT"}}})
    assert seal.burnt_from(parquet) == "2024-10-01"
    with pytest.raises(BurntSpanError):
        load_bars(parquet, "EURUSD", "D1", seal=seal, end="2024-12-31")
    assert len(load_bars(parquet, "EURUSD", "D1", seal=seal, end="2024-09-30")) == 122


def _v1_manifest(tmp_path, entries, **top):
    doc = {"schema_version": 1, "base_dir": str(tmp_path), "loadable_verdicts": ["TRUSTED", "TRUSTED-WITH-CAVEAT"],
           "files": {}}
    doc.update(top)
    for rel, e in entries.items():
        full = {"path_rel": rel, "file": Path(rel).name, "kind": "parquet", "sha256": _sha(tmp_path / rel),
                "verdict": "TRUSTED-WITH-CAVEAT", "loadable": True, "caveat": {},
                "seal": {"sealed_from": "2025-01-01", "burnt_from": None, "fwd_from": "2026-08-04"}}
        full.update(e)
        doc["files"][rel] = full
    return TrustConfig.from_dict(doc, "test_manifest")


def test_schema_v1_manifest_quarantined_unlisted_and_unknown_files_are_refused(parquet, tmp_path):
    (tmp_path / "storeA").mkdir(); (tmp_path / "storeB").mkdir()
    a, b = tmp_path / "storeA" / "EURUSD_D1.parquet", tmp_path / "storeB" / "EURUSD_D1.parquet"
    a.write_bytes(parquet.read_bytes()); b.write_bytes(parquet.read_bytes())
    cfg = _v1_manifest(tmp_path, {"storeA/EURUSD_D1.parquet": {},
                                  "storeB/EURUSD_D1.parquet": {"verdict": "QUARANTINED", "loadable": False}})
    cfg.check(a, _sha(a))                                                  # path_rel key, base_dir applied
    with pytest.raises(UntrustedDataError, match="loadable=false"):
        cfg.check(b, _sha(b))                                              # same basename, quarantined
    c = tmp_path / "EURUSD_D1.parquet"                                     # not in the manifest at all
    c.write_bytes(parquet.read_bytes())
    with pytest.raises(UntrustedDataError, match="not listed"):
        load_bars(c, "EURUSD", "D1", seal=SEAL, trust=cfg, end="2024-12-31")
    a.write_bytes(parquet.read_bytes() + b"x")                              # changed since the audit
    with pytest.raises(UntrustedDataError, match="SHA-256"):
        load_bars(a, "EURUSD", "D1", seal=SEAL, trust=cfg, end="2024-12-31")


def test_schema_version_newer_than_supported_is_refused(parquet):
    with pytest.raises(UntrustedDataError, match="schema_version"):
        TrustConfig.from_dict({"schema_version": 2, "files": {}})
    TrustConfig.from_dict({"schema_version": 1, "files": {}, "some_future_field": 1})   # unknown top-level ignored


def test_exness_hourly_rows_before_the_cutoff_are_dropped(tmp_path):
    """Exness H1 exports carry daily bars at 00:00 before 2021-07-19: the caveat drops them."""
    csv = tmp_path / "exness" / "EURUSD_H1.csv"
    csv.parent.mkdir()
    rows = ["time_server_raw,open,high,low,close,tick_volume,spread,real_volume"]
    rows += [f"2021-07-1{d} 00:00:00,1.18,1.19,1.17,1.185,10,0,0" for d in (5, 6, 7)]     # daily, not hourly
    rows += [f"2021-07-19 0{h}:00:00,1.18,1.19,1.17,1.185,10,0,0" for h in range(3)]
    rows += ["2025-02-03 00:00:00,1.03,1.04,1.02,1.03,10,0,0"]                               # sealed
    csv.write_text("\n".join(rows) + "\n")
    cfg = _v1_manifest(tmp_path, {"exness/EURUSD_H1.csv": {
        "kind": "csv", "caveat": {"usable_from": "2021-07-19", "usable_to": "2024-12-31"}}})
    d = load_bars(csv, "EURUSD", "H1", seal=SEAL, trust=cfg, clip_sealed=True)
    assert len(d) == 3 and d.span[0].startswith("2021-07-19T00")
    assert d.rules_applied == {"usable_from": "2021-07-19", "usable_to": "2024-12-31"}
    # usable_to already removed the 2025 bar, so the seal has nothing left to refuse
    assert len(load_bars(csv, "EURUSD", "H1", seal=SEAL, trust=cfg, end="2025-12-31")) == 3


def test_discontinuities_are_recorded_as_bar_indices(tmp_path):
    p = tmp_path / "stk" / "NVDA_D1.csv"
    p.parent.mkdir()
    p.write_text("time_server_raw,open,high,low,close,tick_volume,spread,real_volume\n" + "\n".join(
        f"2021-07-{d:02d} 00:00:00,10,11,9,10,5,0,0" for d in range(12, 24)) + "\n")
    cfg = _v1_manifest(tmp_path, {"stk/NVDA_D1.csv": {"kind": "csv", "caveat": {
        "known_discontinuities": [{"date": "2021-07-19", "close_ratio": 4.1, "note": "split"}],
        "feed_mismatch_with_dukascopy": True}}})
    d = load_bars(p, "NVDA", "D1", seal=SEAL, trust=cfg)
    assert d.discontinuity_bars == (7,) and d.feed_mismatch
    assert d.slice(5, 12).discontinuity_bars == (2,)


def test_exness_csv_export_loads(tmp_path):
    csv = tmp_path / "EURUSD_D1.csv"
    csv.write_text("time_server_raw,open,high,low,close,tick_volume,spread,real_volume\n"
                   "2024-03-04 00:00:00,1.1,1.2,1.0,1.15,100,0,0\n"
                   "2024-03-05 00:00:00,1.15,1.3,1.1,1.2,90,0,0\n")
    cfg = TrustConfig.from_dict({"files": [_entry(csv, loader_rules={"clip_to": "2024-12-31"})]})
    d = load_bars(csv, "EURUSD", "D1", seal=SEAL, trust=cfg)
    assert len(d) == 2 and d.volume[0] == 100 and d.close[1] == 1.2


@pytest.mark.skipif(not REAL_MANIFEST.exists(), reason="data_trust.json not present")
def test_real_manifest_reads_and_vouches_for_the_demo_files():
    cfg = TrustConfig.load(REAL_MANIFEST)
    assert len(cfg.entries) > 90
    cache = Path("/Users/the1finix/Documents/GitHub/multi-pair-trading-agent/data/parquet")
    for sym in ("EURUSD", "GBPUSD", "USDCAD"):
        for tf in ("D1", "H4"):
            f = cache / f"{sym}_{tf}.parquet"
            if f.exists():
                e = cfg.check(f, _sha(f))
                assert e.status.upper().startswith("TRUSTED")
    q = [e for e in cfg.entries if e.status.upper() == "QUARANTINED"]
    assert q
    with pytest.raises(UntrustedDataError):
        cfg.check(Path(q[0].path), "0" * 64) if Path(q[0].path).exists() else (_ for _ in ()).throw(
            UntrustedDataError("file gone"))


@pytest.mark.skipif(not REAL_SEALS.exists(), reason="proposed_seals.json not present")
def test_real_proposed_seal_file_loads_and_matches_the_default_dates():
    cfg = SealConfig.load(REAL_SEALS)
    assert cfg.default_sealed_from == "2025-01-01" and len(cfg.files) > 40
    lo, hi = cfg.span("EURUSD_D1.parquet")
    assert pd.Timestamp(lo, unit="s", tz="UTC") == pd.Timestamp("2025-01-01", tz="UTC")
    merged = SealConfig.strictest(SealConfig.load(), cfg)
    assert merged.span("EURUSD_D1.parquet") == (lo, float("inf"))


def test_missing_trust_file_means_unchecked_not_trusted(parquet, monkeypatch, tmp_path):
    monkeypatch.setenv("H2026_DATA_TRUST", str(tmp_path / "does_not_exist.json"))
    assert TrustConfig.load() is None
    d = load_bars(parquet, "EURUSD", "D1", seal=SEAL, end="2024-12-31")
    assert d.trust == "unchecked"
    (tmp_path / "t.json").write_text(json.dumps({"files": {"EURUSD_D1.parquet": "SUSPECT"}}))
    monkeypatch.setenv("H2026_DATA_TRUST", str(tmp_path / "t.json"))
    with pytest.raises(UntrustedDataError):
        load_bars(parquet, "EURUSD", "D1", seal=SEAL, end="2024-12-31")


@pytest.mark.parametrize("doc", [
    {"default_sealed_from": "2025-01-01", "files": {"EURUSD_D1.parquet": {"sealed_from": "2024-09-01"}}},
    {"files": {"EURUSD_D1.parquet": "2024-09-01"}},
    {"files": {"EURUSD_D1.parquet": [{"from": "2024-09-01", "to": "2024-10-01"}]}},
    {"seals": [{"file": "/a/b/EURUSD_D1.parquet", "sealed_from": "2024-09-01", "sealed_to": "2024-10-01"}]},
    {"spans": [{"name": "EURUSD_D1.parquet", "start": "2024-09-01", "end": "2024-10-01"}]},
])
def test_seal_file_shapes_are_accepted(doc, parquet):
    cfg = SealConfig.from_dict(doc)
    with pytest.raises(SealedSpanError):
        load_bars(parquet, "EURUSD", "D1", seal=cfg, end="2024-09-30")      # inside the listed span
    assert len(load_bars(parquet, "EURUSD", "D1", seal=cfg, end="2024-08-31")) == 92


def test_interior_span_seals_only_its_window_and_default_still_applies(parquet):
    cfg = SealConfig.from_dict({"files": {"EURUSD_D1.parquet": [{"sealed_from": "2024-08-01", "sealed_to": "2024-08-31"}]}})
    d = load_bars(parquet, "EURUSD", "D1", seal=cfg, start="2024-09-01", end="2024-12-31")
    assert len(d) == 122                                   # after the interior window, before 2025
    with pytest.raises(SealedSpanError):
        load_bars(parquet, "EURUSD", "D1", seal=cfg, start="2024-07-15", end="2024-08-15")
    with pytest.raises(SealedSpanError):
        load_bars(parquet, "EURUSD", "D1", seal=cfg, start="2024-12-01")   # default 2025 seal still on
    # only an explicit unseal_default drops the 2025 default for that file
    off = SealConfig.from_dict({"files": {"EURUSD_D1.parquet": {"unseal_default": True}}})
    assert len(load_bars(parquet, "EURUSD", "D1", seal=off)) == 274


def test_strictest_merges_configs():
    a = SealConfig.from_dict({"files": {"X.parquet": "2024-06-01"}})
    b = SealConfig.from_dict({"default_sealed_from": "2024-01-01", "files": {"X.parquet": [{"sealed_from": "2020-01-01", "sealed_to": "2020-12-31"}]}})
    m = SealConfig.strictest(a, b)
    assert m.default_sealed_from == "2024-01-01" and len(m.files["X.parquet"]) == 2


# ------------------------------------------------------------------ DSR comparability groups
def reg_g(led, group, params, sharpe, seed):
    rng = np.random.default_rng(seed)
    days = (np.arange(300) + 19000) * 86400
    return led.register_trial(study_id="S", strategy_id="x", params=params, instruments=["EURUSD"],
                              timeframe=group["timeframe"], data_spans=[{"first": "a", "last": "b"}],
                              touched_sealed=False, gate={"passed": True}, status="ok",
                              stats={"sharpe_per_obs": sharpe}, group=group,
                              daily_returns=(days, rng.normal(0, 0.1, 300)))


def test_dsr_uses_only_comparable_trials_and_reports_programme_as_sensitivity(tmp_path):
    from h2026.ledger import params_hash
    led = Ledger(tmp_path / "l.jsonl")
    gd1 = {"timeframe": "D1", "instruments": ["EURUSD"], "span": ["2015", "2024"], "cost_contract": {"c": 1}}
    gh4 = {"timeframe": "H4", "instruments": ["EURUSD"], "span": ["2015", "2024"], "cost_contract": {"c": 1}}
    for i, sh in enumerate((0.01, 0.03, -0.02)):
        reg_g(led, gd1, {"a": i}, sh, i)
    for i, sh in enumerate((0.20, -0.15, 0.30, -0.25)):
        reg_g(led, gh4, {"b": i}, sh, 10 + i)
    r = np.random.default_rng(9).normal(0.02, 1, 500)
    out = led.deflated_sharpe(r, study_id="S", group_id=params_hash(gd1), include_current=True)
    assert out["scope"] == "group" and out["n_trials"] == 4            # 3 D1 + current, not the 4 H4 trials
    assert out["programme"]["n_trials"] == 8                           # whole study + current
    assert out["var_sharpe"] != out["programme"]["var_sharpe"]
    assert out["var_sharpe"] == pytest.approx(
        float(np.var([0.01, 0.03, -0.02, out["sharpe_per_obs"]], ddof=1)))
    # a group nobody shares: N = 1, the note says so
    gnew = dict(gd1, cost_contract={"c": 2})
    lone = led.deflated_sharpe(r, study_id="S", group_id=params_hash(gnew), include_current=True)
    assert lone["n_trials"] == 1 and "no earlier trial shares this group" in lone["note"]


def test_pbo_respects_the_group(tmp_path):
    from h2026.ledger import params_hash
    led = Ledger(tmp_path / "l.jsonl")
    ga = {"timeframe": "D1", "instruments": ["EURUSD"], "span": ["a", "b"], "cost_contract": {"c": 1}}
    gb = dict(ga, cost_contract={"c": 2})
    for i in range(5):
        reg_g(led, ga, {"a": i}, 0.01, i)
    for i in range(3):
        reg_g(led, gb, {"b": i}, 0.01, 20 + i)
    assert led.pbo("S", "D1", ["EURUSD"], group_id=params_hash(ga))["n_configs"] == 5
    assert led.pbo("S", "D1", ["EURUSD"], group_id=params_hash(gb))["n_configs"] == 3
    assert led.pbo("S", "D1", ["EURUSD"])["n_configs"] == 8             # ungrouped = old behaviour


@pytest.mark.skipif(not (REAL_MANIFEST.exists() and REAL_SEALS.exists()), reason="real manifest or seal file absent")
def test_real_manifest_and_seal_file_together_on_real_files():
    """The real data_trust.json (schema v1, keyed by path_rel) and proposed_seals.json."""
    cfg = TrustConfig.load(REAL_MANIFEST)
    seals = SealConfig.strictest(SealConfig.load(), SealConfig.load(REAL_SEALS))
    cache = Path("/Users/the1finix/Documents/GitHub/multi-pair-trading-agent/data/parquet")
    f = cache / "EURUSD_D1.parquet"
    e = cfg.check(f, _sha(f))
    assert e.status == "TRUSTED-WITH-CAVEAT" and e.burnt_from == "2025-01-01" and e.path == str(f.resolve())
    assert seals.burnt_from(f) == "2025-01-01"
    with pytest.raises(BurntSpanError):                           # whole file: burnt tail refused
        load_bars(f, "EURUSD", "D1", seal=seals, trust=cfg)
    d = load_bars(f, "EURUSD", "D1", seal=seals, trust=cfg, clip_sealed=True)
    assert d.span[1].startswith("2024-12-31") and not d.touched_burnt and d.trust == "TRUSTED-WITH-CAVEAT"
    with pytest.raises(SealedSpanError):                          # validation_only alone cannot open the seal
        load_bars(f, "EURUSD", "D1", seal=seals, trust=cfg, validation_only=True)
    # quarantined store copies with the same basename are refused by path
    q = [x for x in cfg.entries if x.status == "QUARANTINED" and x.path and Path(x.path).exists()]
    assert q
    with pytest.raises(UntrustedDataError, match="loadable=false"):
        cfg.check(Path(q[0].path), _sha(Path(q[0].path)))


@pytest.mark.skipif(not REAL_MANIFEST.exists(), reason="data_trust.json not present")
def test_real_exness_hourly_export_drops_the_pre_cutoff_rows():
    cfg = TrustConfig.load(REAL_MANIFEST)
    f = REAL_MANIFEST.parent / "reviews" / "exness_probe_2026-11-20" / "bars" / "EURUSD_H1.csv"
    if not f.exists():
        pytest.skip("Exness export not present")
    raw = pd.read_csv(f)
    assert pd.to_datetime(raw.iloc[:, 0]).min() < pd.Timestamp("2021-07-19")        # the export has early rows
    d = load_bars(f, "EURUSD", "H1", seal=SealConfig.load(), trust=cfg, clip_sealed=True)
    assert d.span[0] >= "2021-07-19" and d.rules_applied.get("usable_from") == "2021-07-19"
    assert len(d) < len(raw)


def test_feed_mismatch_files_cannot_be_concatenated_with_another_feed(tmp_path):
    from dataclasses import replace
    from conftest import walk_bars
    from h2026.data import FeedMismatchError, concat_bars
    a = walk_bars(50, seed=1, tf="D1")
    b = walk_bars(50, seed=2, tf="D1", t0=int(a.time[-1]) + 86400)
    a = replace(a, source_file="A.parquet", file_sha256="a")
    b = replace(b, source_file="B.csv", file_sha256="b", feed_mismatch=True)
    with pytest.raises(FeedMismatchError):
        concat_bars(a, b)
    ok = concat_bars(a, replace(b, feed_mismatch=False))
    assert len(ok) == 100 and ok.discontinuity_bars == (50,)           # the join is treated as a gap
    with pytest.raises(ValueError, match="after the first ends"):
        concat_bars(a, a)
    same = concat_bars(replace(a, feed_mismatch=True), replace(b, source_file="A.parquet", file_sha256="a", feed_mismatch=True))
    assert len(same) == 100                                            # one file split in two is fine


@pytest.mark.skipif(not REAL_SEALS.exists(), reason="proposed_seals.json not present")
def test_default_seal_config_includes_the_proposed_file_and_only_tightens():
    cache = Path("/Users/the1finix/Documents/GitHub/multi-pair-trading-agent/data/parquet/EURUSD_D1.parquet")
    merged, own = SealConfig.load(), SealConfig.load(include_proposed=False)
    assert merged.burnt_from(cache) == "2025-01-01" and own.burnt_from(cache) is None
    assert merged.default_sealed_from == "2025-01-01"
    for name in own.files:                                    # nothing the base file sealed is lost
        assert len(merged.files[name]) >= len(own.files[name])
    assert merged.span("EURUSD_D1.parquet")[0] <= own.span("EURUSD_D1.parquet")[0]


# ------------------------------------------------------------------ burnt_spans.json, fwd_from, strict manifest
from h2026.data import BurntSpans, ForwardSpanError  # noqa: E402

REAL_BURNT = Path(__file__).resolve().parents[2] / "burnt_spans.json"


def _daily(tmp_path, name, start, end):
    idx = pd.date_range(start, end, freq="1D", tz="UTC")
    px = 1.1 + np.arange(len(idx)) * 1e-4
    p = tmp_path / name
    pd.DataFrame({"open": px, "high": px + 1e-3, "low": px - 1e-3, "close": px + 1e-4, "volume": 1.0},
                 index=idx).to_parquet(p)
    return p


def test_burnt_symbol_applies_to_every_timeframe_and_file_name(tmp_path):
    burnt = BurntSpans.from_dict({"entries": [{"symbol": "EURUSD", "burnt_from": "2024-10-01"}]})
    seal = SealConfig("2030-01-01", {})                         # nothing sealed: only the burnt rule bites
    files = [_daily(tmp_path, n, "2024-06-01", "2024-12-31")
             for n in ("EURUSD_D1.parquet", "EURUSD_H1.parquet", "renamed_feed.parquet")]
    for f in files:
        with pytest.raises(BurntSpanError):                     # a DEV request touching the span is refused
            load_bars(f, "EURUSD", "D1", seal=seal, burnt=burnt, trust=None)
        d = load_bars(f, "EURUSD", "D1", seal=seal, burnt=burnt, trust=None, end="2024-09-30")
        assert not d.touched_burnt
        v = load_bars(f, "EURUSD", "D1", seal=seal, burnt=burnt, trust=None, validation_only=True)
        assert v.touched_burnt and v.burnt_from == "2024-10-01"          # a VAL request is allowed and flagged
    other = load_bars(files[0], "GBPUSD", "D1", seal=seal, burnt=burnt, trust=None)    # another symbol: free
    assert not other.touched_burnt and len(other) == 214


def test_validation_run_through_the_pipeline_is_logged_and_dev_run_is_refused(tmp_path):
    from conftest import walk_bars
    from h2026.pipeline import run_study
    from h2026.strategies import Breakout
    d = walk_bars(700, seed=12, tf="D1", symbol="EURUSD", vol=0.006)
    f = tmp_path / "EURUSD_D1.parquet"
    pd.DataFrame({"open": d.open, "high": d.high, "low": d.low, "close": d.close, "volume": d.volume},
                 index=pd.to_datetime(d.time, unit="s", utc=True)).to_parquet(f)   # 2024-01-02 to 2025-11
    burnt = BurntSpans.from_dict({"entries": [{"symbol": "EURUSD", "burnt_from": "2024-07-01"}]})
    led = Ledger(tmp_path / "led.jsonl")
    kw = dict(study_id="B", strategy_id="breakout", params={}, factory=lambda d: Breakout(20),
              paths={"EURUSD": f}, timeframe="D1", ledger=led, seal=SealConfig("2030-01-01", {}),
              risk_usd=100, run_controls=False, clip_sealed=False, trust=None, burnt=burnt)
    with pytest.raises(BurntSpanError):
        run_study(**kw)
    assert led.trial_count() == 0                                  # refused before anything was counted
    rep = run_study(**kw, validation_only=True)
    t = led.trials(study_id="B")[0]
    assert t["validation_only"] is True and t["touched_burnt"] is True and t["final_test"] is False
    assert "VALIDATION-ONLY RUN: touches BURNT bars" in rep.to_text()


def test_forward_span_needs_final_test_and_an_open_seal_and_clean_data(tmp_path):
    f = _daily(tmp_path, "EURUSD_D1.parquet", "2026-06-01", "2026-09-30")
    seal = SealConfig.from_dict({"default_sealed_from": "2025-01-01", "forward_final_test_from": "2026-08-04"})
    led = Ledger(tmp_path / "led.jsonl")
    with pytest.raises(ForwardSpanError, match="forward final-test"):
        load_bars(f, "EURUSD", "D1", seal=seal, trust=None, burnt=None, ledger=led, study_id="F")
    d = load_bars(f, "EURUSD", "D1", seal=seal, trust=None, burnt=None, clip_sealed=True)
    assert len(d) == 0                                              # all of it is sealed (2025+) and forward
    with pytest.raises(SealedSpanError, match="open_seal"):         # final_test alone is not enough
        load_bars(f, "EURUSD", "D1", seal=seal, trust=None, burnt=None, final_test=True)
    led.open_seal("F", files=["EURUSD_D1.parquet"], reason="final test")
    # opening the seal does not open the forward span for a non-final request
    with pytest.raises(ForwardSpanError):
        load_bars(f, "EURUSD", "D1", seal=seal, trust=None, burnt=None, ledger=led, study_id="F")
    d = load_bars(f, "EURUSD", "D1", seal=seal, trust=None, burnt=None, ledger=led, study_id="F",
                  final_test=True)
    assert d.touched_forward and d.final_test and len(d) == 122
    # burnt data can never be a final test, even with every switch on
    burnt = BurntSpans.from_dict({"entries": [{"symbol": "EURUSD", "burnt_from": "2026-07-01"}]})
    with pytest.raises(BurntSpanError, match="never be part of a final test"):
        load_bars(f, "EURUSD", "D1", seal=seal, trust=None, burnt=burnt, ledger=led, study_id="F",
                  final_test=True, validation_only=True)


def test_fwd_from_in_the_manifest_entry_is_enforced(tmp_path):
    f = _daily(tmp_path, "EURUSD_D1.parquet", "2024-01-01", "2026-09-30")
    cfg = _v1_manifest(tmp_path, {"EURUSD_D1.parquet": {"seal": {
        "sealed_from": "2030-01-01", "burnt_from": None, "fwd_from": "2026-08-04"}}})
    with pytest.raises(ForwardSpanError):
        load_bars(f, "EURUSD", "D1", seal=SealConfig("2030-01-01", {}), trust=cfg, burnt=None)
    d = load_bars(f, "EURUSD", "D1", seal=SealConfig("2030-01-01", {}), trust=cfg, burnt=None, clip_sealed=True)
    assert d.span[1].startswith("2026-08-03")


def test_manifest_entry_without_loadable_true_or_without_sha_is_refused(tmp_path, parquet):
    base = {"schema_version": 1, "base_dir": str(parquet.parent)}
    ok = {"path_rel": parquet.name, "file": parquet.name, "verdict": "TRUSTED-WITH-CAVEAT",
          "loadable": True, "sha256": _sha(parquet), "caveat": {}, "seal": {}}
    TrustConfig.from_dict({**base, "files": {parquet.name: ok}}).check(parquet, _sha(parquet))
    for broken in ({"loadable": None}, {"sha256": None}, {"sha256": ""}):
        e = {**ok, **broken}
        if "loadable" in broken:
            e.pop("loadable")
        cfg = TrustConfig.from_dict({**base, "files": {parquet.name: e}})
        with pytest.raises(UntrustedDataError, match="fail closed"):
            cfg.check(parquet, _sha(parquet))
    # an unversioned legacy file stays permissive (the older shapes the tests use)
    TrustConfig.from_dict({"files": {parquet.name: {"verdict": "TRUSTED"}}}).check(parquet, _sha(parquet))


@pytest.mark.skipif(not (REAL_MANIFEST.exists() and REAL_SEALS.exists() and REAL_BURNT.exists()),
                    reason="real manifest, seal or burnt files absent")
def test_real_burnt_spans_xag_and_usdjpy_from_2023_and_the_majors_from_2025():
    bsp = BurntSpans.load(REAL_BURNT)
    assert bsp.burnt_from("XAGUSD") == "2023-01-01" and bsp.burnt_from("USDJPY") == "2023-01-01"
    for sym in ("EURUSD", "GBPUSD", "USDCAD", "AUDUSD", "NZDUSD", "USDCHF"):
        assert bsp.burnt_from(sym) == "2025-01-01"
    assert SealConfig.load().burnt_for_symbol("XAGUSD") == "2023-01-01"        # the seal file agrees
    tc = TrustConfig.load(REAL_MANIFEST)
    assert tc.burnt_for_symbol("XAGUSD") == "2023-01-01"                       # and so does the manifest
    f = REAL_MANIFEST.parent / "data" / "parquet_tier2" / "XAGUSD_H4.parquet"
    if f.exists():
        kw = dict(seal=SealConfig.load(), trust=tc, burnt=bsp)
        d = load_bars(f, "XAGUSD", "H4", end="2022-12-31", **kw)
        assert not d.touched_burnt
        with pytest.raises(BurntSpanError):                                   # 2023 is before the 2025 seal
            load_bars(f, "XAGUSD", "H4", end="2023-12-31", **kw)
        v = load_bars(f, "XAGUSD", "H4", end="2023-12-31", validation_only=True, **kw)
        assert v.touched_burnt and v.burnt_from == "2023-01-01"
    # every real entry is strict and passes: loadable true and an audited hash, or quarantined
    for e in tc.entries:
        assert e.strict and e.sha256
        assert (e.loadable is True) == (e.status.upper() in ("TRUSTED", "TRUSTED-WITH-CAVEAT"))


# ------------------------------------------------------------------ round 3: fail closed, forward before clipping, identity
from h2026.data import GuardConfigError  # noqa: E402

REAL_ROOT = REAL_MANIFEST.parent
REAL_FILE = REAL_ROOT / "data" / "parquet_tier2" / "XAUUSD_H4.parquet"


def test_forward_span_is_enforced_before_the_manifest_clip_from_removes_it(tmp_path):
    """The manifest's caveat clip_from IS the forward boundary: it must raise or be asked for."""
    f = _daily(tmp_path, "EURUSD_D1.parquet", "2026-06-01", "2026-09-30")
    cfg = _v1_manifest(tmp_path, {"EURUSD_D1.parquet": {"caveat": {"clip_from": "2026-08-04"},
                                                         "seal": {"sealed_from": "2030-01-01", "burnt_from": None, "fwd_from": None}}})
    common = dict(seal=SealConfig("2030-01-01", {}), trust=cfg, burnt=None)
    with pytest.raises(ForwardSpanError, match="forward final-test"):          # no silent clipping
        load_bars(f, "EURUSD", "D1", **common)
    d = load_bars(f, "EURUSD", "D1", clip_sealed=True, **common)                # explicit clip
    assert d.span[1].startswith("2026-08-03") and not d.touched_forward
    led = Ledger(tmp_path / "led.jsonl")
    with pytest.raises(SealedSpanError, match="open_seal"):
        load_bars(f, "EURUSD", "D1", final_test=True, start="2026-08-04", **common)
    led.open_seal("F", files=["EURUSD_D1.parquet"], reason="final")
    d = load_bars(f, "EURUSD", "D1", final_test=True, start="2026-08-04", ledger=led, study_id="F", **common)
    assert d.touched_forward and d.final_test and d.span[0].startswith("2026-08-04") and len(d) == 58
    with pytest.raises(ForwardSpanError, match="nothing to test"):               # a "final test" with no forward bar
        load_bars(f, "EURUSD", "D1", final_test=True, end="2026-07-01", ledger=led, study_id="F", **common)


@pytest.mark.skipif(not (REAL_MANIFEST.exists() and REAL_FILE.exists()), reason="real manifest or file absent")
def test_real_forward_bars_are_refused_to_dev_and_loadable_as_a_final_test(guarded, tmp_path):
    kw = dict(symbol="XAUUSD", timeframe="H4")
    with pytest.raises(ForwardSpanError):                                      # the real guards, no overrides
        load_bars(REAL_FILE, "XAUUSD", "H4", start="2026-07-01")
    d = load_bars(REAL_FILE, "XAUUSD", "H4", start="2026-07-01", clip_sealed=True)
    assert d.span[1] < "2026-08-04" and not d.touched_forward
    led = Ledger(tmp_path / "led.jsonl")
    led.open_seal("FT", files=["XAUUSD_H4.parquet"], reason="test")
    d = load_bars(REAL_FILE, "XAUUSD", "H4", start="2026-08-04", final_test=True, ledger=led, study_id="FT")
    assert d.touched_forward and d.final_test and len(d) >= 1 and d.span[0] >= "2026-08-04"


def test_trust_and_guard_overrides_fail_closed_outside_the_unguarded_context(guarded, tmp_path, monkeypatch):
    from h2026.pipeline import run_study
    from h2026.strategies import Breakout
    f = _daily(tmp_path, "EURUSD_D1.parquet", "2024-01-01", "2024-06-30")
    monkeypatch.setenv("H2026_DATA_TRUST", str(tmp_path / "typo_trust.json"))
    with pytest.raises(GuardConfigError, match="does not exist"):             # a typo is an error, not "unchecked"
        load_bars(f, "EURUSD", "D1")
    monkeypatch.delenv("H2026_DATA_TRUST")
    monkeypatch.setenv("H2026_BURNT_SPANS", str(tmp_path / "typo_burnt.json"))
    with pytest.raises(GuardConfigError, match="does not exist"):
        load_bars(f, "EURUSD", "D1")
    monkeypatch.delenv("H2026_BURNT_SPANS")
    for kw in (dict(trust=None), dict(burnt=None), dict(seal=SealConfig("2030-01-01", {})),
               dict(trust=TrustConfig.from_dict({"files": {}}))):
        with pytest.raises(GuardConfigError, match="unguarded"):
            load_bars(f, "EURUSD", "D1", **kw)
    with pytest.raises(GuardConfigError, match="unguarded"):                   # the pipeline has no way round it
        run_study(study_id="G", strategy_id="b", params={}, factory=lambda d: Breakout(20),
                  paths={"EURUSD": f}, timeframe="D1", ledger=Ledger(tmp_path / "l.jsonl"), trust=None)
    # a file that is not in the real manifest is refused even with no overrides at all
    with pytest.raises(UntrustedDataError, match="not listed"):
        load_bars(f, "EURUSD", "D1")
    from h2026.data import unguarded
    with unguarded():                                                          # the explicit test context
        assert len(load_bars(f, "EURUSD", "D1", trust=None, burnt=None, seal=SealConfig("2030-01-01", {}))) == 182


def test_missing_manifest_is_fatal_when_guarded(guarded, tmp_path, monkeypatch):
    import h2026.data as dm
    f = _daily(tmp_path, "EURUSD_D1.parquet", "2024-01-01", "2024-03-30")
    cfgdir = tmp_path / "a" / "b" / "config"
    cfgdir.mkdir(parents=True)
    (cfgdir / "seals.json").write_text('{"default_sealed_from": "2025-01-01", "files": {}}')
    monkeypatch.setattr(dm, "CONFIG_DIR", cfgdir)                              # no manifest anywhere
    with pytest.raises(GuardConfigError, match="no data_trust.json"):
        load_bars(f, "EURUSD", "D1")


def test_dev_run_study_does_not_clip_silently(tmp_path):
    from conftest import walk_bars
    from h2026.pipeline import run_study
    from h2026.strategies import Breakout
    d = walk_bars(700, seed=12, tf="D1", symbol="EURUSD", vol=0.006)
    f = tmp_path / "EURUSD_D1.parquet"
    pd.DataFrame({"open": d.open, "high": d.high, "low": d.low, "close": d.close, "volume": d.volume},
                 index=pd.to_datetime(d.time, unit="s", utc=True)).to_parquet(f)
    burnt = BurntSpans.from_dict({"entries": [{"symbol": "EURUSD", "burnt_from": "2024-07-01"}]})
    kw = dict(study_id="D", strategy_id="b", params={}, factory=lambda x: Breakout(20), paths={"EURUSD": f},
              timeframe="D1", ledger=Ledger(tmp_path / "l.jsonl"), seal=SealConfig("2030-01-01", {}),
              risk_usd=100, run_controls=False, trust=None, burnt=burnt)
    with pytest.raises(BurntSpanError):                       # default: no clip flag given
        run_study(**kw)
    rep = run_study(**kw, clip_sealed=True)                   # the explicit request works
    assert rep.spans[0]["last"].startswith("2024-06-30")


def test_manifest_symbol_and_timeframe_must_match_the_request(tmp_path, parquet):
    cfg = _v1_manifest(parquet.parent, {parquet.name: {"symbol": "EURUSD", "timeframe": "D1"}})
    kw = dict(seal=SEAL, trust=cfg, end="2024-12-31", burnt=None)
    assert len(load_bars(parquet, "EURUSD", "D1", **kw)) > 0
    with pytest.raises(UntrustedDataError, match="symbol 'EURUSD' but 'GBPUSD'"):
        load_bars(parquet, "GBPUSD", "D1", **kw)
    with pytest.raises(UntrustedDataError, match="timeframe 'D1' but 'H4'"):
        load_bars(parquet, "EURUSD", "H4", **kw)


@pytest.mark.skipif(not REAL_MANIFEST.exists(), reason="data_trust.json not present")
def test_real_file_under_the_wrong_symbol_is_refused(guarded):
    f = Path("/Users/the1finix/Documents/GitHub/multi-pair-trading-agent/data/parquet/EURUSD_D1.parquet")
    with pytest.raises(UntrustedDataError, match="symbol"):
        load_bars(f, "GBPUSD", "D1", clip_sealed=True)
    assert len(load_bars(f, "EURUSD", "D1", clip_sealed=True)) > 3000


def test_loader_reads_timestamps_first_and_filters_prices_at_read_time(parquet, monkeypatch):
    import pyarrow.parquet as pq
    calls = []
    real = pq.read_table
    monkeypatch.setattr(pq, "read_table", lambda *a, **k: calls.append(k) or real(*a, **k))
    d = load_bars(parquet, "EURUSD", "D1", seal=SEAL, trust=None, burnt=None,
                  start="2024-09-01", end="2024-09-30")
    assert len(d) == 30
    assert calls[0].get("columns") == ["__index_level_0__"] and "filters" not in calls[0]   # times only
    assert calls[1].get("filters") and len(calls[1]["filters"]) == 2                          # then a row filter
