"""The loader must follow MANIFEST_SPEC.md (schema_version 1) against the REAL manifest."""
import json
from pathlib import Path

import pytest

from h2026.data import TrustConfig, UntrustedDataError

ROOT = Path(__file__).resolve().parents[2]
MANIFEST = ROOT / "data_trust.json"
pytestmark = pytest.mark.skipif(not MANIFEST.exists(), reason="data_trust.json not present")


@pytest.fixture(scope="module")
def tc():
    return TrustConfig.load(MANIFEST)


@pytest.fixture(scope="module")
def raw():
    return json.loads(MANIFEST.read_text())


def test_all_entries_are_keyed_by_unique_full_path(tc, raw):
    paths = [e.path for e in tc.entries]
    assert len(paths) == len(set(paths)) == len(raw["files"])


def test_quarantined_files_are_refused(tc, raw):
    q = [k for k, v in raw["files"].items() if v["verdict"] == "QUARANTINED"]
    assert q, "expected quarantined entries in the manifest"
    base = Path(raw["base_dir"]).expanduser()
    for k in q:
        with pytest.raises(UntrustedDataError):
            tc.check(base / k, raw["files"][k]["sha256"])


def test_unknown_file_is_refused(tc, tmp_path):
    with pytest.raises(UntrustedDataError):
        tc.lookup(tmp_path / "EURUSD_H1.parquet")


def test_caveat_rules_are_really_parsed(tc, raw):
    base = Path(raw["base_dir"]).expanduser()
    hits = {k: v for k, v in raw["files"].items() if (v.get("caveat") or {}).get("usable_from")}
    assert hits, "expected a usable_from caveat (Exness hourly 2021-07-19)"
    k, v = next(iter(hits.items()))
    e = tc.lookup(base / k)
    assert e.rules.get("usable_from") == v["caveat"]["usable_from"]


def test_burnt_span_comes_from_the_manifest(tc, raw):
    base = Path(raw["base_dir"]).expanduser()
    burnt = [k for k, v in raw["files"].items() if (v.get("seal") or {}).get("burnt_from")]
    assert burnt
    assert tc.lookup(base / burnt[0]).burnt_from


def test_newer_schema_is_refused():
    with pytest.raises(UntrustedDataError):
        TrustConfig.from_dict({"schema_version": 2, "files": {}}, "x")


def test_sha_mismatch_is_refused(tc, raw):
    base = Path(raw["base_dir"]).expanduser()
    k = next(k for k, v in raw["files"].items() if v["verdict"].startswith("TRUSTED"))
    with pytest.raises(UntrustedDataError):
        tc.check(base / k, "0" * 64)
