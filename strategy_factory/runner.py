"""The shadow runner: frozen rule, closed bars, lab engine, trade tape. Never an order.

Each cycle, for every (instrument, timeframe) of a spec: take the closed bars from the feed,
replay the frozen rule from ``warmup_bars`` before the shadow start with the lab's own fill
engine and cost model, and keep the trades that ENTERED at or after the shadow start and have
CLOSED. A trade still open at the last bar is not counted. The replay is deterministic, so a
second cycle over the same bars gives the same trades; a cycle over more bars gives the same
earlier trades plus new ones. If an earlier trade ever comes back different (a causality leak
the admission gate missed, or a revised bar), the tape refuses it and the caller kills the spec.

Demo mode adds one thing: when the rule has just issued an entry at the last closed bar, the
runner writes a would-send intent to ``intents.jsonl`` with ``sent: false``. Sending is the job of
the explorer's own guarded path. The factory has no broker code.
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field

import numpy as np

from . import _harness  # noqa: F401
from h2026.costs import CostModel
from h2026.data import BarData
from h2026.engine import Trade, run_engine
from h2026.instruments import InstrumentSpec, get_spec

from .rules import strategy_factory
from .store import FactoryStore, SHADOW, Tape


class CostContractError(RuntimeError):
    pass


class TapeConflict(RuntimeError):
    pass


def cost_fingerprint(costs: CostModel, symbols, specs: dict[str, InstrumentSpec] | None = None) -> str:
    specs = {s: (specs or {}).get(s) or get_spec(s) for s in sorted(symbols)}
    return costs.fingerprint(specs)


def trade_row(spec_id: str, t: Trade, data: BarData, source: str = "shadow") -> dict:
    """One tape row. Costs in R are split so the gate can double them honestly."""
    risk = t.risk_nominal_usd
    cost_usd = t.spread_usd + t.slippage_usd + t.commission_usd
    swap_charge = -min(t.swap_usd, 0.0)
    net2 = t.gross_usd - 2.0 * cost_usd + (2.0 * t.swap_usd if t.swap_usd < 0 else t.swap_usd)
    net_lo = t.gross_usd - cost_usd + t.swap_lo_usd
    sig_idx = max(t.entry_index - 1, 0)
    sig_time = int(data.time[sig_idx]) if len(data.time) > sig_idx else int(t.entry_time)
    return {
        "spec_id": spec_id, "source": source, "symbol": t.symbol, "timeframe": data.timeframe,
        "side": t.side, "entry_time": int(t.entry_time), "exit_time": int(t.exit_time),
        "signal_time": sig_time, "signal_hour": int((sig_time % 86400) // 3600),
        "bars_held": int(t.bars_held), "exit_reason": t.exit_reason, "tag": t.tag,
        "stop_distance": float(t.stop_distance),
        "target_distance": None if t.target_distance is None else float(t.target_distance),
        "gross_R": float(t.gross_R), "net_R": float(t.net_R),
        "cost_R": float((cost_usd + swap_charge) / risk) if risk else 0.0,
        "net_R_2x": float(net2 / risk) if risk else 0.0,
        "net_R_swap_lo": float(net_lo / risk) if risk else 0.0,
    }


@dataclass
class PairResult:
    symbol: str
    timeframe: str
    n_bars: int
    last_bar_time: int | None
    n_forward_bars: int
    n_closed: int
    n_entry_orders: int
    n_rejected: int
    provenance: dict = field(default_factory=dict)


@dataclass
class CycleResult:
    spec_id: str
    pairs: list[PairResult]
    n_new_rows: int
    n_rows_total: int
    intents: list[dict] = field(default_factory=list)

    @property
    def rejection_frac(self) -> float:
        orders = sum(p.n_entry_orders for p in self.pairs)
        rej = sum(p.n_rejected for p in self.pairs)
        return rej / (orders + rej) if (orders + rej) else 0.0

    @property
    def n_rejected(self) -> int:
        return sum(p.n_rejected for p in self.pairs)

    @property
    def n_orders(self) -> int:
        return sum(p.n_entry_orders for p in self.pairs)


def replay_pair(spec, data: BarData, ispec: InstrumentSpec, costs: CostModel):
    """Run the frozen rule on one series. Returns (trades_counted, result, window_offset)."""
    start = spec.shadow_start_epoch
    idx0 = int(np.searchsorted(data.time, start, side="left"))
    ws = max(0, idx0 - spec.warmup_bars)
    sub = data.slice(ws, len(data))
    strat = strategy_factory(spec)(sub)
    res = run_engine(sub, strat, ispec, costs, risk_usd=spec.risk_usd, close_at_end=False)
    counted = [t for t in res.trades if t.entry_time >= start]
    return counted, res, ws, sub, idx0 - ws


class ShadowRunner:
    def __init__(self, store: FactoryStore, feed, costs: CostModel,
                 specs: dict[str, InstrumentSpec] | None = None, emit_intents: bool = False):
        self.store, self.feed, self.costs = store, feed, costs
        self.ispecs = specs or {}
        self.emit_intents = emit_intents

    def _ispec(self, symbol: str) -> InstrumentSpec:
        return self.ispecs.get(symbol) or get_spec(symbol)

    def check_contract(self, spec) -> None:
        fp = cost_fingerprint(self.costs, spec.symbols, {s: self._ispec(s) for s in spec.symbols})
        if fp != spec.cost_fingerprint:
            raise CostContractError(
                f"{spec.spec_id}: the cost table now in force ({fp[:12]}) is not the one the spec was priced "
                f"on ({spec.cost_fingerprint[:12]}). Register the idea again against the new table.")

    def run(self, spec_id: str, as_of: int | None = None) -> CycleResult:
        if self.store.killed_globally():
            raise RuntimeError("FACTORY_KILL is present: the shadow runner does not run")
        if self.store.status(spec_id) != SHADOW:
            raise RuntimeError(f"{spec_id} is not in the shadow state")
        spec = self.store.spec(spec_id)
        self.check_contract(spec)
        rows: list[dict] = []
        pairs: list[PairResult] = []
        intents: list[dict] = []
        for symbol, tf in spec.universe:
            data = self.feed.bars(symbol, tf, as_of)
            ispec = self._ispec(symbol)
            counted, res, ws, sub, idx0_sub = replay_pair(spec, data, ispec, self.costs)
            rows.extend(trade_row(spec_id, t, sub) for t in counted)
            start = spec.shadow_start_epoch
            enter_orders = [o for o in res.order_log if json.loads(o[2])["kind"] == "enter"
                            and o[1] + sub.tf_seconds >= start]
            rejected = [r for r in res.rejections if r[0] >= idx0_sub and r[1].startswith("rejected_")
                        and r[1] != "rejected_in_position"]
            pairs.append(PairResult(
                symbol, tf, len(data), int(data.time[-1]) if len(data) else None,
                int(len(data) - (idx0_sub + ws)) if len(data) else 0, len(counted),
                len(enter_orders), len(rejected),
                {"file": data.source_file.split("/")[-1], "sha256": data.file_sha256, "trust": data.trust,
                 "first": int(data.time[0]) if len(data) else None,
                 "last": int(data.time[-1]) if len(data) else None, "kind": data.kind}))
            if self.emit_intents and res.order_log and len(sub):
                bi, bt, ojson = res.order_log[-1]
                o = json.loads(ojson)
                if bi == len(sub) - 1 and o["kind"] == "enter" and bt >= start - sub.tf_seconds:
                    intents.append({"spec_id": spec_id, "symbol": symbol, "timeframe": tf, "side": o["side"],
                                    "stop_distance": o["stop_distance"], "target_distance": o["target_distance"],
                                    "decision_bar_open": int(bt), "mode": "would_send", "sent": False})
        tape = self.store.tape(spec_id)
        added = self._append(tape, rows)
        if intents:
            self._write_intents(intents)
        return CycleResult(spec_id, pairs, added, len(tape), intents)

    @staticmethod
    def _append(tape: Tape, rows: list[dict]) -> int:
        have = {(r["symbol"], r["timeframe"], r["entry_time"], r["source"]): r for r in tape.rows()}
        fresh = []
        for r in rows:
            k = (r["symbol"], r["timeframe"], r["entry_time"], r["source"])
            old = have.get(k)
            if old is None:
                fresh.append(r)
            elif abs(old["net_R"] - r["net_R"]) > 1e-9 or old["exit_time"] != r["exit_time"]:
                raise TapeConflict(f"trade {k} came back different: net_R {old['net_R']:.6f} then {r['net_R']:.6f}")
        return tape.append(fresh)

    def _write_intents(self, intents: list[dict]) -> None:
        path = self.store.root / "intents.jsonl"
        seen = set()
        if path.exists():
            for line in path.read_text().splitlines():
                if line.strip():
                    r = json.loads(line)
                    seen.add((r["spec_id"], r["symbol"], r["timeframe"], r["decision_bar_open"]))
        with open(path, "a") as f:
            for r in intents:
                k = (r["spec_id"], r["symbol"], r["timeframe"], r["decision_bar_open"])
                if k not in seen:
                    f.write(json.dumps(r, sort_keys=True) + "\n")
