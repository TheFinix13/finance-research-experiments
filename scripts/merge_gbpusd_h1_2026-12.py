"""Join the two TRUSTED-WITH-CAVEAT Dukascopy GBPUSD H1 files into one 2015-2024 series for the v2 round-1 card.

Same provenance on both sides (Dukascopy BID candles), so this is a single-feed concatenation, not a feed mix:
  - multi-pair-trading-agent/data/parquet/GBPUSD_H1.parquet          (2015-01-01 .. 2021-12-31)
  - data/parquet_intraday_2026-10-28/GBPUSD_H1.parquet               (2022-01-02 .. 2024-12-31)
The join is verified (no overlap, no duplicates, monotonic, the gap at the join is one New-Year weekend) and the result is
written to data/merged_2026-12-02/parquet/GBPUSD_H1.parquet with a sidecar note; scripts/data_audit.py and scripts/data_trust.py
register it like any other store.

usage: .venv/bin/python scripts/merge_gbpusd_h1_2026-12.py
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pandas as pd

REPO = Path(__file__).resolve().parent.parent
A = REPO.parent / "multi-pair-trading-agent" / "data" / "parquet" / "GBPUSD_H1.parquet"
B = REPO / "data" / "parquet_intraday_2026-10-28" / "GBPUSD_H1_2022-01-01_2025-01-01.parquet"
DST = REPO / "data" / "merged_2026-12-02" / "parquet"


def sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def main() -> None:
    a, b = pd.read_parquet(A), pd.read_parquet(B)
    cols = ["open", "high", "low", "close", "volume"]
    a, b = a[cols], b[cols]
    assert a.index.max() < b.index.min(), "the two files overlap; refusing to merge"
    m = pd.concat([a, b])
    assert m.index.is_monotonic_increasing and not m.index.duplicated().any()
    gap_h = (b.index.min() - a.index.max()).total_seconds() / 3600
    assert gap_h <= 72, f"the join gap is {gap_h:.0f} hours, more than a long weekend; refusing"
    DST.mkdir(parents=True, exist_ok=True)
    out = DST / "GBPUSD_H1.parquet"
    m.to_parquet(out)
    note = {"written": "2026-12-02", "purpose": "v2 round-1 card (session player): one full GBPUSD H1 series",
            "sources": [{"path": str(A), "sha256": sha(A), "last": str(a.index.max())},
                        {"path": str(B), "sha256": sha(B), "first": str(b.index.min())}],
            "join_gap_hours": gap_h, "rows": int(len(m)),
            "provenance": "Dukascopy BID candles on both sides (single feed; concatenation, not a mix)"}
    (DST.parent / "merge_note.json").write_text(json.dumps(note, indent=1))
    print(f"{out}: {len(m)} rows {m.index.min()} .. {m.index.max()}; join gap {gap_h:.0f} h")


if __name__ == "__main__":
    main()
