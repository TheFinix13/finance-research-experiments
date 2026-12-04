"""Read-only access to the private data lake (``~/DataLake``) through the lab's guards.

The lab loader (``h2026.data.load_bars``) is the only door to price files: trust manifest,
SHA-256 check, sealed, burnt and forward spans. The lake holds the same bytes as the repo's
data folders, but the lab's ``data_trust.json`` is keyed by the old repo paths. Rather than edit
the lab manifest, the factory derives a lake-keyed copy (same hashes, verdicts, caveats and
seals; only the path changes) and points the loader at it with ``H2026_DATA_TRUST``. A file
whose hash is not in the lab manifest gets no entry, so the loader refuses it: fail closed.

Nothing here writes to the lake, fetches anything, or copies bars out of it.
"""
from __future__ import annotations

import contextlib
import json
import os
import re
from dataclasses import dataclass
from pathlib import Path

from . import _harness  # noqa: F401
from .feeds import _closed_only
from .policy import DEFAULT_LAKE, PolicyError, bulk_fetch_allowed

FILE_RE = re.compile(r"^([A-Z0-9]+)_(M1|M5|M15|M30|H1|H4|D1|W1)(?:[_.]|$)")


@dataclass(frozen=True)
class LakeFile:
    relpath: str
    sha256: str
    symbol: str
    timeframe: str
    first: str
    last: str
    rows: int
    licence_key: str


class DataLake:
    def __init__(self, root: str | Path = DEFAULT_LAKE):
        self.root = Path(root)

    def exists(self) -> bool:
        return (self.root / "_manifests").exists()

    def index(self) -> list[LakeFile]:
        out: list[LakeFile] = []
        mdir = self.root / "_manifests"
        if not mdir.exists():
            return out
        for mf in sorted(mdir.glob("*.jsonl")):
            for line in mf.read_text().splitlines():
                if not line.strip():
                    continue
                r = json.loads(line)
                m = FILE_RE.match(Path(r["path"]).name)
                if not m:
                    continue
                out.append(LakeFile(r["path"], r["sha256"], m.group(1), m.group(2),
                                    str(r.get("first", "")), str(r.get("last", "")),
                                    int(r.get("rows", 0)), r.get("licence_key", "")))
        return out

    def find(self, symbol: str, timeframe: str) -> list[LakeFile]:
        return [f for f in self.index() if f.symbol == symbol and f.timeframe == timeframe]

    def path(self, f: LakeFile) -> Path:
        p = (self.root / f.relpath).resolve()
        if self.root.resolve() not in p.parents:
            raise PolicyError(f"{p} is outside the lake")
        return p

    def fetch_allowed(self, source: str) -> bool:
        return bulk_fetch_allowed(self.root, source)

    def coverage(self, pairs) -> dict[tuple, list[LakeFile]]:
        return {(s, t): self.find(s, t) for s, t in pairs}

    def rekeyed_trust(self, lab_trust_path: str | Path, out_path: str | Path) -> Path:
        """Write a lake-keyed copy of the lab trust manifest for the lake files it knows."""
        lab = json.loads(Path(lab_trust_path).read_text())
        by_sha: dict[str, list[dict]] = {}
        for e in (lab["files"].values() if isinstance(lab["files"], dict) else lab["files"]):
            if e.get("sha256"):
                by_sha.setdefault(e["sha256"].lower(), []).append(e)
        files: dict[str, dict] = {}
        for lf in self.index():
            for e in by_sha.get(lf.sha256.lower(), []):
                if e.get("symbol") != lf.symbol or e.get("timeframe") != lf.timeframe:
                    continue
                ne = dict(e)
                ne["path_rel"] = lf.relpath
                ne["file"] = Path(lf.relpath).name
                files[lf.relpath] = ne
                break
        doc = {k: v for k, v in lab.items() if k not in ("files", "base_dir")}
        doc.update(base_dir=str(self.root), files=files,
                   derived_from=str(lab_trust_path), derived_note="lake-keyed copy; same hashes, verdicts, caveats, seals")
        out = Path(out_path)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(doc, indent=1, sort_keys=True))
        return out


@contextlib.contextmanager
def trust_manifest(path: str | Path):
    """Point the lab loader at ``path`` for the duration (the loader's own supported switch)."""
    old = os.environ.get("H2026_DATA_TRUST")
    os.environ["H2026_DATA_TRUST"] = str(path)
    try:
        yield
    finally:
        if old is None:
            os.environ.pop("H2026_DATA_TRUST", None)
        else:
            os.environ["H2026_DATA_TRUST"] = old


class LakeFeed:
    """Closed historical bars from the lake, through ``load_bars`` with ``clip_sealed=True``.

    Used for admission checks (causality gate, window invariance) on data the lab has already
    spent. It never reaches the sealed, burnt or forward spans."""

    def __init__(self, lake: DataLake, trust_path: str | Path, *, start: str | None = None,
                 end: str | None = None, prefer: tuple = ("tier2", "agent_cache", "intraday", "merged")):
        self.lake, self.trust_path, self.start, self.end, self.prefer = lake, Path(trust_path), start, end, prefer

    def _pick(self, symbol: str, timeframe: str) -> LakeFile:
        cands = self.lake.find(symbol, timeframe)
        if not cands:
            raise FileNotFoundError(f"no lake file for {symbol} {timeframe}")
        def rank(f: LakeFile):
            for i, key in enumerate(self.prefer):
                if key in f.relpath:
                    return (i, -f.rows)
            return (len(self.prefer), -f.rows)
        return sorted(cands, key=rank)[0]

    def bars(self, symbol: str, timeframe: str, as_of: int | None = None):
        from h2026.data import load_bars
        f = self._pick(symbol, timeframe)
        with trust_manifest(self.trust_path):
            data = load_bars(self.lake.path(f), symbol, timeframe, clip_sealed=True,
                             start=self.start, end=self.end)
        return _closed_only(data, as_of)
