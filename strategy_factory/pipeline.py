"""The factory: one object that drives a spec from registration to a hand-off.

    register   spec intake and the start of the count
    admit      causality gate and data checks on spent history; then the shadow state
    cycle      shadow run -> checkpoint -> kill rules -> expiry -> the one gate
    handoff    package for V1 or V2 (promotion.py)

Everything takes ``now`` as epoch seconds so a replay is exactly repeatable. No step has a
route to a broker, a network or a model.
"""
from __future__ import annotations

import time
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from . import _harness  # noqa: F401
from h2026.causality import prefix_parity
from h2026.costs import CostModel
from h2026.instruments import get_spec

from . import graveyard, promotion
from .evaluate import evaluate
from .intake import FORWARD_FROM, IntakeResult, intake
from .kill import check_kill, expired
from .policy import assert_no_bar_payload
from .rules import strategy_factory
from .runner import CostContractError, ShadowRunner, TapeConflict
from .spec import FactorySpec, iso_utc
from .store import ACTIVE_STATES, REGISTERED, SHADOW, FactoryStore, Tape


@dataclass
class FactoryConfig:
    lab_root: str | None = None
    max_active: int = 20
    forward_from: str = FORWARD_FROM
    min_history_bars: int = 400
    gate_kwargs: dict | None = None      # passed to the causality gate (tests lower its cost)


class Factory:
    def __init__(self, store: FactoryStore, feed, costs: CostModel, *, config: FactoryConfig | None = None,
                 history_feed=None, ispecs=None, emit_intents: bool = False):
        self.store, self.feed, self.costs = store, feed, costs
        self.cfg = config or FactoryConfig()
        self.history_feed = history_feed
        self.ispecs = ispecs or {}
        self.runner = ShadowRunner(store, feed, costs, ispecs, emit_intents=emit_intents)

    @staticmethod
    def _now(now: int | None) -> int:
        return int(time.time()) if now is None else int(now)

    def _ispec(self, symbol: str):
        return self.ispecs.get(symbol) or get_spec(symbol)

    # ------------------------------------------------------------------ register
    def register(self, spec, *, now: int | None = None) -> IntakeResult:
        now = self._now(now)
        res = intake(self.store, spec, lab_root=self.cfg.lab_root, now=now, costs=self.costs,
                     ispecs=self.ispecs, forward_from=self.cfg.forward_from)
        return res

    # ------------------------------------------------------------------ admit
    def admit(self, spec_id: str, *, now: int | None = None) -> dict:
        now = self._now(now)
        if self.store.killed_globally():
            raise RuntimeError("FACTORY_KILL is present")
        if self.store.status(spec_id) != REGISTERED:
            raise RuntimeError(f"{spec_id} is not in the registered state")
        if len(self.store.shadowing()) >= self.cfg.max_active:
            raise RuntimeError(f"{self.cfg.max_active} specs already in shadow: the factory is at its budget")
        spec = self.store.spec(spec_id)
        hist = self.history_feed or self.feed
        problems: list[str] = []
        gates = {}
        try:
            self.runner.check_contract(spec)
        except CostContractError as exc:
            problems.append(str(exc))
        factory = strategy_factory(spec)
        for symbol, tf in spec.universe:
            try:
                data = hist.bars(symbol, tf)
            except FileNotFoundError as exc:
                problems.append(f"no admission history for {symbol} {tf}: {exc}")
                continue
            if len(data) < self.cfg.min_history_bars:
                problems.append(f"{symbol} {tf}: {len(data)} history bars, need {self.cfg.min_history_bars}")
                continue
            g = prefix_parity(factory, data, self._ispec(symbol), self.costs, risk_usd=spec.risk_usd,
                              **(self.cfg.gate_kwargs or {}))
            gates[f"{symbol}:{tf}"] = {"passed": g.passed, "status": g.status, "summary": g.summary(),
                                       "orders_sha256": g.full_orders_sha256, "n_orders": g.n_orders_full}
            if not g.passed:
                problems.append(f"causality gate failed for {symbol} {tf}: {g.summary()}")
        if problems:
            self.store.append("admission_failed", spec_id, problems=problems, gates=gates, at=iso_utc(now))
            graveyard.bury(self.store, spec, "admission_failed", problems, now=now)
            return {"admitted": False, "problems": problems, "gates": gates}
        self.store.append("admitted", spec_id, gates=gates, at=iso_utc(now))
        return {"admitted": True, "problems": [], "gates": gates}

    # ------------------------------------------------------------------ one cycle
    def cycle(self, spec_id: str, *, as_of: int | None = None, now: int | None = None) -> dict:
        now = self._now(now)
        out: dict = {"spec_id": spec_id, "events": []}
        if self.store.killed_globally():
            out["skipped"] = "FACTORY_KILL"
            return out
        if self.store.status(spec_id) != SHADOW:
            out["skipped"] = f"state {self.store.status(spec_id)}"
            return out
        spec = self.store.spec(spec_id)
        try:
            res = self.runner.run(spec_id, as_of=as_of)
        except TapeConflict as exc:
            return self._kill(spec, [{"rule": "tape_conflict", "detail": str(exc)}], now, out)
        except CostContractError as exc:
            self.store.append("halt", spec_id, reason=str(exc), at=iso_utc(now))
            out["halted"] = str(exc)
            return out
        tape = self.store.tape(spec_id)
        rows = tape.rows()
        pairs = [{"symbol": p.symbol, "timeframe": p.timeframe, "n_bars": p.n_bars,
                  "last_bar_time": p.last_bar_time, "n_forward_bars": p.n_forward_bars, "n_closed": p.n_closed,
                  "provenance": p.provenance} for p in res.pairs]
        self.store.append("checkpoint", spec_id, n_rows=len(rows), tape_sha256=tape.prefix_sha256(),
                          n_new=res.n_new_rows, pairs=pairs, n_orders=res.n_orders, n_rejected=res.n_rejected,
                          rejection_frac=res.rejection_frac, at=iso_utc(now))
        out.update(n_rows=len(rows), n_new=res.n_new_rows, intents=len(res.intents))
        tape_ok, tape_msg = self.store.verify_tape(spec_id)
        hits = check_kill(spec, rows, now=now, rejection_frac=res.rejection_frac, n_orders=res.n_orders,
                          tape_ok=tape_ok, tape_msg=tape_msg)
        if hits:
            return self._kill(spec, [h.to_dict() for h in hits], now, out)
        if expired(spec, rows, now=now, shadow_started=spec.shadow_start_epoch):
            n = sum(1 for r in rows if r["source"] == "shadow")
            reason = (f"expired after {spec.kill.max_shadow_days} days with {n} of {spec.n_gate} shadow trades: "
                      "the idea trades too rarely to be tested at this size")
            self.store.append("expired", spec_id, n=n, reason=reason, at=iso_utc(now))
            graveyard.bury(self.store, spec, "parked_insufficient_n", [reason], now=now, n=n)
            out["expired"] = True
            return out
        result = evaluate(self.store, spec_id, self.feed, self.costs, self.ispecs, now=now)
        if result is not None:
            out["evaluated"] = {"verdict": result["verdict"], "q_adj": result["q_adj"], "n": result["n"]}
            if not result["passed"]:
                fails = [f"{k}: {msg}" for k, (ok, msg) in result["checks"].items() if not ok]
                graveyard.bury(self.store, spec, result["verdict"], fails, now=now, result=result, n=result["n"])
        return out

    def _kill(self, spec: FactorySpec, hits: list[dict], now: int, out: dict) -> dict:
        self.store.append("kill", spec.spec_id, hits=hits, at=iso_utc(now))
        graveyard.bury(self.store, spec, "killed", [f"{h['rule']}: {h['detail']}" for h in hits], now=now,
                       n=len([r for r in self.store.tape(spec.spec_id).rows() if r["source"] == "shadow"]))
        out["killed"] = hits
        return out

    def cycle_all(self, *, as_of: int | None = None, now: int | None = None) -> list[dict]:
        return [self.cycle(sid, as_of=as_of, now=now) for sid in self.store.shadowing()]

    # ------------------------------------------------------------------ manual controls
    def kill(self, spec_id: str, reason: str, by: str, *, now: int | None = None) -> None:
        now = self._now(now)
        if self.store.status(spec_id) not in ACTIVE_STATES:
            raise RuntimeError(f"{spec_id} is not active")
        spec = self.store.spec(spec_id)
        self._kill(spec, [{"rule": "manual", "detail": f"{by}: {reason}"}], now, {})

    def engage_global_kill(self, reason: str) -> Path:
        self.store.kill_file.write_text(reason + "\n")
        return self.store.kill_file

    # ------------------------------------------------------------------ demo evidence
    def ingest_demo_rows(self, spec_id: str, rows: list[dict]) -> int:
        """Realised demo fills, same row shape as the shadow tape with source 'demo'. They feed the
        cost-blowup kill rule; the gate itself uses the shadow replay only."""
        need = {"symbol", "timeframe", "entry_time", "exit_time", "net_R", "gross_R", "cost_R"}
        clean = []
        for r in rows:
            if not need <= set(r):
                raise ValueError(f"demo row missing {sorted(need - set(r))}")
            clean.append({**r, "spec_id": spec_id, "source": "demo", "net_R_2x": r.get("net_R_2x", r["net_R"]),
                          "bars_held": r.get("bars_held", 0), "side": r.get("side", 0)})
        assert_no_bar_payload(clean, "demo rows")
        return self.store.tape(spec_id).append(clean)

    # ------------------------------------------------------------------ promotion
    def handoff(self, spec_id: str, *, now: int | None = None) -> Path:
        return promotion.handoff(self.store, spec_id, now=self._now(now))

    def approve(self, spec_id: str, by: str, note: str, *, now: int | None = None) -> dict:
        return promotion.approve(self.store, spec_id, by, note, now=self._now(now))
