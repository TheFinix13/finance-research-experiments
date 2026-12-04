"""The factory store: lab ledger underneath, factory events on top, tapes beside.

Layout under the store root (kept out of git; it holds results, never price bars):

    ledger.jsonl      h2026 hash-chained ledger; factory events carry type "factory_*"
    graveyard.jsonl   h2026 hash-chained ledger of every candidate that ended badly
    tapes/<id>.jsonl  closed shadow and demo trades, one JSON row each, append-only
    handoff/V1|V2/    hand-off packages for the receiving agent
    reports/          rendered status and graveyard pages, draft lab-ledger rows

The multiple-testing count is read from the same ledger the lab uses, so a lab trial of the
same rule raises the count here without any copy.
"""
from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable

from . import _harness  # noqa: F401
from h2026.ledger import Ledger

from .canon import sha256_text
from .spec import FactorySpec

REGISTERED, SHADOW, EVALUATED, KILLED, EXPIRED, HANDED_OFF, APPROVED, GRAVEYARD_FAIL = (
    "registered", "shadow", "evaluated", "killed", "expired", "handed_off", "approved", "admission_failed")

ACTIVE_STATES = (REGISTERED, SHADOW)
TERMINAL_BAD = (KILLED, EXPIRED, GRAVEYARD_FAIL)


class StoreError(RuntimeError):
    pass


class Tape:
    """Append-only trade rows for one spec. The ledger records the hash of its prefix."""

    def __init__(self, path: Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)

    def rows(self) -> list[dict]:
        if not self.path.exists():
            return []
        out = []
        with open(self.path) as f:
            for line in f:
                line = line.strip()
                if line:
                    out.append(json.loads(line))
        return out

    def keys(self) -> set:
        return {(r["symbol"], r["timeframe"], r["entry_time"], r["source"]) for r in self.rows()}

    def append(self, rows: Iterable[dict]) -> int:
        existing = self.keys()
        n = 0
        with open(self.path, "a") as f:
            for r in rows:
                k = (r["symbol"], r["timeframe"], r["entry_time"], r["source"])
                if k in existing:
                    continue
                f.write(json.dumps(r, sort_keys=True) + "\n")
                existing.add(k)
                n += 1
        return n

    def prefix_sha256(self, n: int | None = None) -> str:
        lines = [l for l in (self.path.read_text().splitlines() if self.path.exists() else []) if l.strip()]
        if n is not None:
            lines = lines[:n]
        return sha256_text("\n".join(lines))

    def __len__(self) -> int:
        return len(self.rows())


class FactoryStore:
    def __init__(self, root: str | Path, lab_ledger: Ledger | None = None):
        self.root = Path(root)
        for sub in ("tapes", "handoff/V1", "handoff/V2", "reports"):
            (self.root / sub).mkdir(parents=True, exist_ok=True)
        self.ledger = Ledger(self.root / "ledger.jsonl")
        self.grave = Ledger(self.root / "graveyard.jsonl")
        self.lab_ledger = lab_ledger          # the lab's own trial ledger, read for prior looks

    # ------------------------------------------------------------------ events
    def events(self, kind: str | None = None, spec_id: str | None = None) -> list[dict]:
        out = []
        for r in self.ledger.records():
            t = r.get("type", "")
            if not t.startswith("factory_"):
                continue
            if kind and t != f"factory_{kind}":
                continue
            if spec_id and r.get("spec_id") != spec_id:
                continue
            out.append(r)
        return out

    def append(self, kind: str, spec_id: str | None, **payload) -> dict:
        rec = {"type": f"factory_{kind}", **({"spec_id": spec_id} if spec_id else {}), **payload}
        return self.ledger.append(rec)

    # ------------------------------------------------------------------ specs
    def registered(self) -> dict[str, dict]:
        return {e["spec_id"]: e for e in self.events("registered")}

    def spec(self, spec_id: str) -> FactorySpec:
        e = self.registered().get(spec_id)
        if e is None:
            raise KeyError(spec_id)
        return FactorySpec.from_dict(e["spec"])

    def spec_hash(self, spec_id: str) -> str:
        return self.registered()[spec_id]["spec_hash"]

    def status(self, spec_id: str) -> str:
        st = None
        for e in self.events(spec_id=spec_id):
            k = e["type"][len("factory_"):]
            if k == "registered":
                st = REGISTERED
            elif k == "admitted" and st == REGISTERED:
                st = SHADOW
            elif k == "admission_failed":
                st = GRAVEYARD_FAIL
            elif k == "evaluated" and st in ACTIVE_STATES:
                st = EVALUATED
            elif k == "kill" and st in ACTIVE_STATES:
                st = KILLED
            elif k == "expired" and st in ACTIVE_STATES:
                st = EXPIRED
            elif k == "handoff" and st == EVALUATED:
                st = HANDED_OFF
            elif k == "approved" and st == HANDED_OFF:
                st = APPROVED
        if st is None:
            raise KeyError(spec_id)
        return st

    def all_status(self) -> dict[str, str]:
        return {sid: self.status(sid) for sid in self.registered()}

    def active(self) -> list[str]:
        return [s for s, st in self.all_status().items() if st in ACTIVE_STATES]

    def shadowing(self) -> list[str]:
        return [s for s, st in self.all_status().items() if st == SHADOW]

    def evaluation(self, spec_id: str) -> dict | None:
        for e in self.events("evaluated", spec_id):
            return e
        return None

    def verdict(self, spec_id: str) -> str | None:
        e = self.evaluation(spec_id)
        return e["result"]["verdict"] if e else None

    # ------------------------------------------------------------------ tapes
    def tape(self, spec_id: str) -> Tape:
        return Tape(self.root / "tapes" / f"{spec_id}.jsonl")

    def verify_tape(self, spec_id: str) -> tuple[bool, str]:
        """Every checkpoint's recorded prefix hash must still match the tape on disk."""
        tape = self.tape(spec_id)
        for e in self.events("checkpoint", spec_id):
            n = e["n_rows"]
            if len(tape) < n:
                return False, f"tape has {len(tape)} rows but checkpoint seq {e['seq']} recorded {n}"
            if tape.prefix_sha256(n) != e["tape_sha256"]:
                return False, f"tape prefix of {n} rows no longer matches checkpoint seq {e['seq']}"
        return True, "ok"

    # ------------------------------------------------------------------ integrity
    def verify(self) -> tuple[bool, str]:
        for name, led in (("ledger", self.ledger), ("graveyard", self.grave)):
            ok, msg = led.verify()
            if not ok:
                return False, f"{name}: {msg}"
        for sid in self.registered():
            ok, msg = self.verify_tape(sid)
            if not ok:
                return False, f"{sid}: {msg}"
        return True, "ok"

    # ------------------------------------------------------------------ global kill
    @property
    def kill_file(self) -> Path:
        return self.root / "FACTORY_KILL"

    def killed_globally(self) -> bool:
        return self.kill_file.exists()
