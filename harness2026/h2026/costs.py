"""Cost model: spread by instrument and hour, slippage, swap, commission.

The data we hold are BID bars only, so the ask is always bid + spread. The
default spread table is a PLACEHOLDER: the spec's typical spread multiplied by
an hour-of-day profile. It is replaced by measured values with
``CostModel.from_json`` once the demo-account logger has produced a table.
Every report prints ``source`` and whether the table is measured.

Conventions (see engine.py for the fill rules that use them):
  * long entry pays the spread at entry; short entry pays it at exit
    (one spread per round trip, always);
  * slippage is charged on market entries and on stop and market exits, one way,
    always against the trade. Targets are limit orders: no slippage, no
    price improvement beyond a gap through the level;
  * swap is charged per night held from the spec (triple on the spec's day);
  * commission is per lot per side.
"""
from __future__ import annotations

import csv
import hashlib
import json
from dataclasses import dataclass, field
from pathlib import Path

from .instruments import DEFAULT_SPECS, InstrumentSpec

# Multiplier on the typical spread by UTC hour. Shape (not size) is the usual
# retail pattern: wide around the 22:00 UTC rollover and in the thin Asian
# hours, tightest in the London and New York overlap. Placeholder, not measured.
HOUR_PROFILE = {
    0: 1.6, 1: 1.5, 2: 1.4, 3: 1.3, 4: 1.2, 5: 1.1, 6: 1.1, 7: 1.0,
    8: 0.9, 9: 0.9, 10: 0.9, 11: 0.9, 12: 0.8, 13: 0.8, 14: 0.8, 15: 0.8,
    16: 0.9, 17: 1.0, 18: 1.1, 19: 1.2, 20: 1.3, 21: 1.8, 22: 3.0, 23: 2.0,
}


def default_hour_table(spec: InstrumentSpec) -> dict[int, float]:
    return {h: round(spec.typical_spread_pips * m, 4) for h, m in HOUR_PROFILE.items()}


@dataclass
class CostModel:
    spread_tables: dict[str, dict[int, float]] = field(default_factory=dict)  # pips by hour
    slippage_pips: dict[str, float] = field(default_factory=dict)
    commission_per_lot_per_side: dict[str, float] = field(default_factory=dict)
    source: str = "placeholder:default_hour_profile"
    measured: bool = False         # True only for tick-level fill measurements
    cost_multiplier: float = 1.0   # stress knob: 2.0 doubles spread and slippage
    kind: str = ""                 # "placeholder" | "bar_field" | "measured"; "" derives from `measured`
    skipped_symbols: tuple = ()    # symbols in a source file with no InstrumentSpec to convert points

    # ------------------------------------------------------------------ lookups
    def hour_table(self, spec: InstrumentSpec) -> dict[int, float]:
        t = self.spread_tables.get(spec.symbol)
        return t if t is not None else default_hour_table(spec)

    def spread_pips(self, spec: InstrumentSpec, t_open: float, tf_seconds: int) -> float:
        """Spread in pips for a fill at ``t_open`` on a bar of ``tf_seconds``.

        Intraday bars use the hour the fill happens in. Daily and longer bars
        use the mean of the 24 hourly values (a fill at a daily bar's open has
        no meaningful hour)."""
        table = self.hour_table(spec)
        if tf_seconds >= 86400:
            val = sum(table.values()) / len(table)
        else:
            val = table[int((t_open % 86400) // 3600)]
        return val * self.cost_multiplier

    def spread_price(self, spec: InstrumentSpec, t_open: float, tf_seconds: int) -> float:
        return self.spread_pips(spec, t_open, tf_seconds) * spec.pip_size

    def slippage_price(self, spec: InstrumentSpec) -> float:
        pips = self.slippage_pips.get(spec.symbol, spec.slippage_pips)
        return pips * spec.pip_size * self.cost_multiplier

    def commission_per_side(self, spec: InstrumentSpec) -> float:
        return self.commission_per_lot_per_side.get(
            spec.symbol, spec.commission_per_lot_per_side)

    # ------------------------------------------------------------------ io
    @classmethod
    def from_json(cls, path: str | Path) -> "CostModel":
        """Load a measured table: {"source":..., "measured":true,
        "spreads": {"EURUSD": {"0": 0.9, ...}}, "slippage_pips": {...},
        "commission_per_lot_per_side": {...}}."""
        d = json.loads(Path(path).read_text())
        return cls(
            spread_tables={s: {int(h): float(v) for h, v in t.items()}
                           for s, t in d.get("spreads", {}).items()},
            slippage_pips={k: float(v) for k, v in d.get("slippage_pips", {}).items()},
            commission_per_lot_per_side={
                k: float(v) for k, v in d.get("commission_per_lot_per_side", {}).items()},
            source=d.get("source", f"file:{path}"),
            measured=bool(d.get("measured", False)),
        )

    @property
    def cost_kind(self) -> str:
        return self.kind or ("measured" if self.measured else "placeholder")

    def describe(self) -> str:
        k = self.cost_kind
        label = {"measured": "MEASURED",
                 "bar_field": "EXNESS BAR SPREAD FIELD (a bar-level quote, not tick-level fills; "
                              "slippage, swap and commission are still placeholders)",
                 "placeholder": "PLACEHOLDER (not measured)"}.get(k, k)
        cover = (f"; tables for {','.join(sorted(self.spread_tables))}, any other symbol uses the "
                 "placeholder profile") if self.spread_tables else ""
        return f"cost table: {label}; source={self.source}; stress x{self.cost_multiplier:g}{cover}"

    def with_multiplier(self, m: float) -> "CostModel":
        return CostModel(self.spread_tables, self.slippage_pips,
                         self.commission_per_lot_per_side, self.source,
                         self.measured, m, self.kind, self.skipped_symbols)

    @classmethod
    def from_exness_csv(cls, path: str | Path, stat: str = "median",
                        specs: dict[str, InstrumentSpec] | None = None) -> "CostModel":
        """Spread by UTC hour from the Exness demo Standard BAR SPREAD FIELD
        (``output/exness_spread_by_hour.csv``: symbol, hour_utc, median_spread_points,
        p90_spread_points, point_size, basis). Points are converted to pips with the
        instrument's ``pip_size``; symbols without an InstrumentSpec are skipped and listed.
        ``stat`` is "median" (the default) or "p90" (a stress reading). This is the spread
        recorded on H1 bars, not the spread paid at a fill: slippage, swap and commission are
        unchanged placeholders."""
        specs = specs or DEFAULT_SPECS
        col = {"median": "median_spread_points", "p90": "p90_spread_points"}[stat]
        tables: dict[str, dict[int, float]] = {}
        skipped: set[str] = set()
        basis = ""
        for r in csv.DictReader(open(path)):
            sym = r["symbol"]
            basis = r.get("basis", basis)
            if sym not in specs:
                skipped.add(sym)
                continue
            pips = float(r[col]) * float(r["point_size"]) / specs[sym].pip_size
            tables.setdefault(sym, {})[int(r["hour_utc"])] = round(pips, 6)
        tables = {s: t for s, t in tables.items() if len(t) == 24}
        return cls(spread_tables=tables, source=f"{Path(path).name}:{stat}_by_utc_hour; {basis}",
                   measured=False, kind="bar_field", skipped_symbols=tuple(sorted(skipped)))

    def fingerprint(self, specs: dict[str, InstrumentSpec]) -> str:
        """Hash of the numbers that actually price a trade: spread table, slippage, commission,
        stress multiplier and the instrument specs, for the given symbols. Two runs with the same
        label but different values get different fingerprints."""
        from dataclasses import asdict
        payload = {"mult": self.cost_multiplier, "kind": self.cost_kind, "symbols": {}}
        for sym, sp in sorted(specs.items()):
            payload["symbols"][sym] = dict(
                spread=[round(self.spread_pips(sp, h * 3600, 3600) / self.cost_multiplier, 9)
                        for h in range(24)],
                slippage=self.slippage_price(sp), commission=self.commission_per_side(sp),
                spec=asdict(sp))
        return hashlib.sha256(json.dumps(payload, sort_keys=True, default=str).encode()).hexdigest()[:16]
