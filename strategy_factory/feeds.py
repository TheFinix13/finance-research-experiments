"""Bar feeds: where the runner gets closed bars.

The runner only ever reads. Live bars come from a mirror file that another process writes (the
explorer's terminal export on the PC, copied or mounted read-only). The factory never connects to
a terminal. ``as_of`` hides the bar still forming: a bar is closed when its open plus its length is
at or before ``as_of``.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Protocol

import numpy as np

from . import _harness  # noqa: F401
from h2026.data import TF_SECONDS, BarData

from .spec import parse_utc


class BarFeed(Protocol):
    def bars(self, symbol: str, timeframe: str, as_of: int | None = None) -> BarData: ...


def _closed_only(data: BarData, as_of: int | None) -> BarData:
    if as_of is None:
        return data
    keep = int(np.searchsorted(data.time + data.tf_seconds, as_of, side="right"))
    return data.slice(0, keep)


class MemoryFeed:
    """A dict of ready BarData. Used by tests, replays and the admission checks."""

    def __init__(self, data: dict[tuple, BarData]):
        self._d = dict(data)

    def bars(self, symbol: str, timeframe: str, as_of: int | None = None) -> BarData:
        try:
            return _closed_only(self._d[(symbol, timeframe)], as_of)
        except KeyError:
            raise FileNotFoundError(f"no bars for {symbol} {timeframe} in the feed") from None

    def pairs(self) -> list[tuple]:
        return sorted(self._d)


class JsonlMirrorFeed:
    """Bars from a JSON-lines mirror: {"symbol","timeframe","time","open","high","low","close","volume"}.

    ``time`` is epoch seconds or an ISO UTC string and is the bar OPEN. Duplicates keep the last
    row seen; the file is read fresh on every call, so a growing mirror needs no restart."""

    def __init__(self, path: str | Path):
        self.path = Path(path)

    def _rows(self, symbol: str, timeframe: str) -> list[tuple]:
        by_t: dict[int, tuple] = {}
        if not self.path.exists():
            return []
        with open(self.path) as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                r = json.loads(line)
                if r["symbol"] != symbol or r["timeframe"] != timeframe:
                    continue
                t = r["time"]
                t = int(t) if isinstance(t, (int, float)) else parse_utc(t)
                by_t[t] = (t, float(r["open"]), float(r["high"]), float(r["low"]),
                           float(r["close"]), float(r.get("volume", 0.0)))
        return [by_t[t] for t in sorted(by_t)]

    def bars(self, symbol: str, timeframe: str, as_of: int | None = None) -> BarData:
        rows = self._rows(symbol, timeframe)
        if not rows:
            raise FileNotFoundError(f"no bars for {symbol} {timeframe} in {self.path}")
        a = np.array(rows, dtype=float)
        data = BarData(symbol, timeframe, TF_SECONDS[timeframe], a[:, 0].astype(np.int64),
                       a[:, 1], a[:, 2], a[:, 3], a[:, 4], a[:, 5], source_file=str(self.path),
                       trust="mirror", kind="jsonl_mirror")
        return _closed_only(data, as_of)
