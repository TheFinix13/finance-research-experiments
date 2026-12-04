import json
from pathlib import Path

import numpy as np
import pytest

from strategy_factory import cli, policy, report
from strategy_factory.feeds import JsonlMirrorFeed
from strategy_factory.lake import DataLake
from strategy_factory.policy import PolicyError

from .helpers import World, ar1_bars

REPO = Path(__file__).resolve().parents[2]


def test_package_has_no_network_broker_or_llm_imports():
    assert policy.package_import_audit() == []


def test_import_audit_catches_a_forbidden_import(tmp_path):
    (tmp_path / "bad.py").write_text("import requests\nfrom anthropic import Anthropic\n")
    found = policy.package_import_audit(tmp_path)
    assert len(found) == 2


def test_bar_payloads_are_refused():
    policy.assert_no_bar_payload({"trades": [{"net_R": 0.1}] * 50, "mean": 0.1})
    with pytest.raises(PolicyError):
        policy.assert_no_bar_payload({"bars": [{"open": 1, "high": 2, "low": 1, "close": 2}]})
    with pytest.raises(PolicyError):
        policy.assert_no_bar_payload({"close": list(range(100))})
    with pytest.raises(PolicyError):
        policy.assert_no_bar_payload({"x": np.zeros(5000)})


def test_store_must_be_outside_tracked_repo():
    policy.assert_store_safe("/tmp/factory_state", REPO)
    policy.assert_store_safe(REPO / "strategy_factory" / "state", REPO)
    with pytest.raises(PolicyError):
        policy.assert_store_safe(REPO / "docs" / "state", REPO)


def test_bulk_fetch_is_off_unless_source_is_open(tmp_path):
    (tmp_path / "_manifests").mkdir()
    (tmp_path / "_manifests" / "SOURCES.json").write_text(json.dumps({
        "dukascopy": {"status": "HELD: wait", "redistribute": False},
        "binance_vision": {"status": "OK: public", "redistribute": True},
        "exness_mt5": {"status": "UNCHECKED"}}))
    assert not policy.bulk_fetch_allowed(tmp_path, "dukascopy")
    assert not policy.bulk_fetch_allowed(tmp_path, "exness_mt5")
    assert not policy.bulk_fetch_allowed(tmp_path, "nonexistent")
    assert policy.bulk_fetch_allowed(tmp_path, "binance_vision")
    assert not DataLake(tmp_path).fetch_allowed("dukascopy")


def test_lake_index_find_and_path_escape(tmp_path):
    m = tmp_path / "_manifests"
    m.mkdir()
    (m / "dukascopy.jsonl").write_text(
        json.dumps({"path": "dukascopy/tier2/EURUSD_H1_x.csv", "sha256": "ab" * 32, "rows": 5,
                    "first": "2020-01-01", "last": "2020-02-01", "licence_key": "dukascopy"}) + "\n")
    lake = DataLake(tmp_path)
    assert lake.exists()
    f = lake.find("EURUSD", "H1")
    assert len(f) == 1 and lake.find("GBPUSD", "H1") == []
    bad = type(f[0])("../../etc/passwd", "0" * 64, "EURUSD", "H1", "", "", 0, "")
    with pytest.raises(PolicyError):
        lake.path(bad)


def test_rekeyed_trust_keeps_hashes_and_verdicts(tmp_path):
    m = tmp_path / "lake" / "_manifests"
    m.mkdir(parents=True)
    sha = "cd" * 32
    (m / "x.jsonl").write_text(json.dumps({"path": "tier2/EURUSD_H1_a.csv", "sha256": sha, "rows": 3}) + "\n")
    lab = tmp_path / "trust.json"
    lab.write_text(json.dumps({"base_dir": "/old", "seals": {"sealed_from": "2025-01-01"}, "files": {
        "data/EURUSD_H1_a.csv": {"sha256": sha, "symbol": "EURUSD", "timeframe": "H1", "verdict": "ok",
                                 "path_rel": "data/EURUSD_H1_a.csv", "file": "EURUSD_H1_a.csv"},
        "data/GBPUSD_H1_b.csv": {"sha256": "ee" * 32, "symbol": "GBPUSD", "timeframe": "H1"}}}))
    out = DataLake(tmp_path / "lake").rekeyed_trust(lab, tmp_path / "out" / "trust.json")
    d = json.loads(out.read_text())
    assert list(d["files"]) == ["tier2/EURUSD_H1_a.csv"]
    assert d["files"]["tier2/EURUSD_H1_a.csv"]["sha256"] == sha and d["files"]["tier2/EURUSD_H1_a.csv"]["verdict"] == "ok"
    assert d["seals"] == {"sealed_from": "2025-01-01"} and d["base_dir"].endswith("lake")


def test_real_lake_is_only_read_never_fetched():
    lake = DataLake()
    if not lake.exists():
        pytest.skip("no private lake on this machine")
    assert not lake.fetch_allowed("dukascopy")
    assert isinstance(lake.index(), list)


def test_jsonl_mirror_feed_returns_closed_bars_only(tmp_path):
    bars = ar1_bars(50, 0.0, seed=1)
    p = tmp_path / "m.jsonl"
    with p.open("w") as fh:
        for i in range(len(bars)):
            fh.write(json.dumps({"symbol": "EURUSD", "timeframe": "H1", "time": int(bars.time[i]),
                                 "open": float(bars.open[i]), "high": float(bars.high[i]), "low": float(bars.low[i]),
                                 "close": float(bars.close[i]), "volume": 1}) + "\n")
        fh.write(json.dumps({"symbol": "EURUSD", "timeframe": "H1", "time": int(bars.time[-1]), "open": 9,
                             "high": 9, "low": 9, "close": 9, "volume": 1}) + "\n")  # duplicate keeps the last
    feed = JsonlMirrorFeed(p)
    d = feed.bars("EURUSD", "H1")
    assert len(d) == 50 and d.close[-1] == 9
    d2 = feed.bars("EURUSD", "H1", as_of=int(bars.time[10]) + 1800)  # bar 10 still forming
    assert len(d2) == 10
    with pytest.raises(FileNotFoundError):
        JsonlMirrorFeed(tmp_path / "none.jsonl").bars("EURUSD", "H1")


def test_reports_are_drafts_and_carry_no_bars(tmp_path):
    w = World(tmp_path, rho=0.35, seed=3).start()
    w.step(900)
    paths = report.write_reports(w.store, w.as_of(900))
    names = {p.name for p in paths}
    assert {"STATUS.md", "draft_ledger_rows.md", "GRAVEYARD.md"} <= names
    text = (w.store.root / "reports" / "draft_ledger_rows.md").read_text()
    assert "SF-T001" in text and "Not written to the lab" in text
    assert "SF-T001" in (w.store.root / "reports" / "STATUS.md").read_text()


def test_every_stored_event_is_free_of_bar_payloads(tmp_path):
    w = World(tmp_path, rho=0.35, seed=3).start()
    w.step(900)
    w.factory.handoff(w.sid, now=w.as_of(900))
    for e in w.store.events():
        policy.assert_no_bar_payload(e, "event")
    for r in w.store.tape(w.sid).rows():
        assert not ({"open", "high", "low", "close"} & set(r))


def test_cli_audit_status_and_kill_all(tmp_path, capsys):
    store = tmp_path / "s"
    assert cli.main(["audit"]) == 0
    assert cli.main(["--store", str(store), "status"]) == 0
    assert "Family size" in capsys.readouterr().out
    assert cli.main(["--store", str(store), "kill-all", "--reason", "test"]) == 0
    assert (store / "FACTORY_KILL").exists()
    assert cli.main(["--store", str(store), "verify"]) == 0
    with pytest.raises(PolicyError):
        cli.main(["--store", str(REPO / "docs" / "x"), "status"])
