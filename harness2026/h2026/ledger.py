"""Append-only trial ledger (JSONL) with a hash chain.

Every line is one JSON object with ``seq``, ``ts``, ``prev_hash`` and ``hash``
(sha256 of the line without its own hash). ``verify()`` recomputes the chain, so
an edited, deleted or reordered line is detected (it does not stop a determined
person rewriting the whole file; it makes silent edits visible).

Record types
  trial       one registered run: strategy id, parameters, instrument set,
              timeframe, data span per file (with file sha256), spans touched,
              whether sealed bars were touched, gate result, headline stats,
              and a pointer to the stored daily R series (for PBO and DSR).
  seal_open   one-time opening of sealed files for one study.

The trial count N used to deflate the Sharpe is the number of ``trial`` records
in the chosen scope, INCLUDING runs that failed the causality gate (an attempt
is a trial). Deflation uses ``purgedcv.deflated_sharpe_ratio`` (checked against
the Bailey and Lopez de Prado 2014 formula in the quant-validation notes) and
``purgedcv.probability_of_backtest_overfitting``.
"""
from __future__ import annotations

import hashlib
import json
import os
import time
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

try:                                       # POSIX: unchanged behaviour (flock on the ledger file itself)
    import fcntl
except ImportError:                        # Windows has no fcntl: the lock is taken with msvcrt on a sidecar file (see _exclusive)
    fcntl = None

import numpy as np

from .data import SealAlreadyOpened

HARNESS_VERSION = "0.1.0"


def params_hash(params: dict) -> str:
    return hashlib.sha256(json.dumps(params, sort_keys=True, default=str).encode()).hexdigest()[:16]


def _line_hash(rec: dict) -> str:
    body = {k: v for k, v in rec.items() if k != "hash"}
    return hashlib.sha256(json.dumps(body, sort_keys=True, default=str).encode()).hexdigest()


class LedgerError(Exception):
    pass


@contextmanager
def _exclusive(f, path: Path, timeout: float = 60.0):
    """Exclusive lock for one append. POSIX: ``flock`` on the open ledger file, exactly as before. Windows: ``msvcrt.locking`` on a SIDECAR file
    (``<ledger>.lock``), because a byte-range lock on the ledger itself would also stop other processes READING it while an append is in progress."""
    if fcntl is not None:
        fcntl.flock(f, fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(f, fcntl.LOCK_UN)
        return
    import msvcrt                           # only reached where fcntl does not exist
    lk = open(str(path) + ".lock", "a+")
    end = time.monotonic() + timeout
    try:
        while True:
            try:
                lk.seek(0)
                msvcrt.locking(lk.fileno(), msvcrt.LK_NBLCK, 1)
                break
            except OSError:
                if time.monotonic() >= end:
                    raise LedgerError(f"{path.name} is locked by another process")
                time.sleep(0.05)
        try:
            yield
        finally:
            try:
                lk.seek(0)
                msvcrt.locking(lk.fileno(), msvcrt.LK_UNLCK, 1)
            except OSError:
                pass
    finally:
        lk.close()


class Ledger:
    def __init__(self, path: str | Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.returns_dir = self.path.parent / (self.path.stem + "_returns")
        if not self.path.exists():
            self.path.touch()

    # ------------------------------------------------------------------ io
    def records(self) -> list[dict]:
        out = []
        with open(self.path) as f:
            for line in f:
                line = line.strip()
                if line:
                    out.append(json.loads(line))
        return out

    def append(self, rec: dict) -> dict:
        """Append one record under an exclusive lock; returns it with seq and hashes."""
        with open(self.path, "a+") as f, _exclusive(f, self.path):
            f.seek(0)
            lines = [l for l in f.read().splitlines() if l.strip()]
            prev = json.loads(lines[-1])["hash"] if lines else "GENESIS"
            full = dict(rec)
            full.update(seq=len(lines) + 1, ts=time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                        harness_version=HARNESS_VERSION, prev_hash=prev)
            full["hash"] = _line_hash(full)
            f.seek(0, os.SEEK_END)
            f.write(json.dumps(full, sort_keys=True, default=str) + "\n")
            f.flush()
            os.fsync(f.fileno())
        return full

    def verify(self) -> tuple[bool, str]:
        prev = "GENESIS"
        for n, rec in enumerate(self.records(), 1):
            if rec.get("seq") != n:
                return False, f"line {n}: seq is {rec.get('seq')}"
            if rec.get("prev_hash") != prev:
                return False, f"line {n}: prev_hash does not match the previous line"
            if _line_hash(rec) != rec.get("hash"):
                return False, f"line {n}: content hash mismatch (line was edited)"
            prev = rec["hash"]
        return True, "ok"

    # ------------------------------------------------------------------ trials
    def trials(self, *, study_id: str | None = None, strategy_id: str | None = None,
               timeframe: str | None = None, group_id: str | None = None) -> list[dict]:
        out = []
        for r in self.records():
            if r.get("type") != "trial":
                continue
            if study_id is not None and r.get("study_id") != study_id:
                continue
            if strategy_id is not None and r.get("strategy_id") != strategy_id:
                continue
            if timeframe is not None and r.get("timeframe") != timeframe:
                continue
            if group_id is not None and r.get("group_id") != group_id:
                continue
            out.append(r)
        return out

    def trial_count(self, **scope) -> int:
        return len(self.trials(**scope))

    def register_trial(self, *, study_id: str, strategy_id: str, params: dict,
                       instruments: list[str], timeframe: str, data_spans: list[dict],
                       touched_sealed: bool, gate: dict, status: str,
                       stats: dict | None = None,
                       daily_returns: tuple[np.ndarray, np.ndarray] | None = None,
                       group: dict | None = None, validation_only: bool = False,
                       touched_burnt: bool = False, final_test: bool = False,
                       touched_forward: bool = False, note: str = "") -> dict:
        """Append a trial. ``daily_returns`` = (day_epoch_seconds, net_R_per_day)."""
        rec = dict(type="trial", study_id=study_id, strategy_id=strategy_id, params=params,
                   params_hash=params_hash(params), instruments=sorted(instruments),
                   timeframe=timeframe, data_spans=data_spans,
                   spans_touched=[[d["first"], d["last"]] for d in data_spans],
                   touched_sealed=touched_sealed, gate=gate, status=status,
                   stats=stats or {}, note=note, validation_only=validation_only,
                   touched_burnt=touched_burnt, final_test=final_test,
                   touched_forward=touched_forward)
        if group is not None:
            rec["group"] = group
            rec["group_id"] = params_hash(group)
        if daily_returns is not None:
            days, vals = daily_returns
            self.returns_dir.mkdir(parents=True, exist_ok=True)
            tmp_name = f"{study_id}_{params_hash(params)}_{int(time.time() * 1e6)}.npz"
            fp = self.returns_dir / tmp_name
            np.savez_compressed(fp, days=np.asarray(days, dtype=np.int64),
                                r=np.asarray(vals, dtype=float))
            rec["returns_file"] = fp.name
            rec["returns_sha256"] = hashlib.sha256(fp.read_bytes()).hexdigest()
        return self.append(rec)

    def load_returns(self, trial: dict) -> tuple[np.ndarray, np.ndarray]:
        fp = self.returns_dir / trial["returns_file"]
        if hashlib.sha256(fp.read_bytes()).hexdigest() != trial["returns_sha256"]:
            raise LedgerError(f"returns file {fp.name} does not match its ledger hash")
        z = np.load(fp)
        return z["days"], z["r"]

    # ------------------------------------------------------------------ seals
    def seal_is_open(self, study_id: str, filename: str) -> bool:
        for r in self.records():
            if r.get("type") == "seal_open" and r.get("study_id") == study_id \
                    and filename in r.get("files", []):
                return True
        return False

    def open_seal(self, study_id: str, files: list[str], reason: str,
                  prereg_ref: str = "") -> dict:
        """One-time opening of sealed spans for ``study_id``. Logged. A second call
        for the same study raises ``SealAlreadyOpened`` whatever the files."""
        if not study_id or not files or not reason:
            raise ValueError("open_seal needs a study_id, an explicit file list and a reason")
        for r in self.records():
            if r.get("type") == "seal_open" and r.get("study_id") == study_id:
                raise SealAlreadyOpened(f"study {study_id!r} already opened its seal "
                                        f"(ledger seq {r['seq']}); one opening per study")
        return self.append(dict(type="seal_open", study_id=study_id, files=list(files),
                                reason=reason, prereg_ref=prereg_ref))

    # ------------------------------------------------------------------ validation stats
    def _dsr_for(self, r: np.ndarray, trial_sharpes: list[float], n_existing: int,
                 include_current: bool, n_trials: int | None) -> dict:
        from purgedcv import deflated_sharpe_ratio, probabilistic_sharpe_ratio
        n_obs = len(r)
        sr_obs = float(r.mean() / r.std(ddof=1))
        sharpes = [x for x in trial_sharpes if np.isfinite(x)]
        if include_current:
            sharpes = sharpes + [sr_obs]
        n = n_trials if n_trials is not None else n_existing + (1 if include_current else 0)
        n = max(1, int(n))
        note = ""
        if len(sharpes) >= 2:
            var_sr = float(np.var(sharpes, ddof=1))
        else:
            var_sr = 1.0 / n_obs
            note = "var(Sharpe) across trials unavailable: used 1/n_obs floor"
        if var_sr <= 0:
            var_sr = 1.0 / n_obs
            note = "zero var(Sharpe) across trials: used 1/n_obs floor"
        if n == 1:
            dsr = float(probabilistic_sharpe_ratio(r, benchmark_skill=0.0))
        else:
            dsr = float(deflated_sharpe_ratio(r, n, var_sr))
        return dict(dsr=dsr, n_trials=n, var_sharpe=var_sr, sharpe_per_obs=sr_obs, note=note)

    def deflated_sharpe(self, returns: np.ndarray, *, study_id: str | None = None,
                        group_id: str | None = None, n_trials: int | None = None,
                        include_current: bool = True) -> dict:
        """DSR of ``returns`` (per-observation, i.e. daily) with N and var(Sharpe) taken from
        the trials that are COMPARABLE with this one.

        Primary figure (``dsr``, ``n_trials``): trials of the same study that share the
        ``group_id`` (timeframe, instrument set, span, return frequency and cost contract;
        see ``pipeline.make_group``). Sharpes from other timeframes, universes, spans or
        cost contracts do not form one trial distribution, so they are not pooled here.
        Sensitivity (``programme``): every trial of the study, whatever its group, reported
        beside the primary figure and never in place of it.

        ``include_current`` counts the run being evaluated as one more trial (call BEFORE
        ``register_trial``, so the DSR stored with the trial already includes it). With one
        trial the correction is nil (DSR = probabilistic Sharpe vs 0). With fewer than two
        Sharpes a floor of 1/n_obs is used for the variance and the note says so."""
        r = np.asarray(returns, dtype=float)
        if len(r) < 10 or np.std(r) == 0:
            return dict(dsr=float("nan"), n_trials=n_trials or 0, var_sharpe=float("nan"),
                        note="too few or constant observations", programme={}, scope="none")
        def sharpes(ts):
            return [t["stats"]["sharpe_per_obs"] for t in ts
                    if "sharpe_per_obs" in t.get("stats", {})]
        prog_ts = self.trials(study_id=study_id) if study_id else []
        if group_id is not None:
            g_ts = self.trials(study_id=study_id, group_id=group_id)
            primary = self._dsr_for(r, sharpes(g_ts), len(g_ts), include_current, n_trials)
            primary["scope"] = "group"
            if len(g_ts) == 0 and include_current:
                primary["note"] = (primary["note"] + "; " if primary["note"] else "") + \
                    "no earlier trial shares this group (timeframe, universe, span, cost contract)"
        else:
            primary = self._dsr_for(r, sharpes(prog_ts), len(prog_ts), include_current, n_trials)
            primary["scope"] = "study (no group given)"
        if study_id and group_id is not None:
            prog = self._dsr_for(r, sharpes(prog_ts), len(prog_ts), include_current, None)
            primary["programme"] = {k: prog[k] for k in ("dsr", "n_trials", "var_sharpe")}
        else:
            primary["programme"] = {}
        return primary

    def pbo(self, study_id: str, timeframe: str, instruments: list[str], *,
            n_splits: int = 8, group_id: str | None = None) -> dict:
        """Probability of backtest overfitting across the study's trials that share the
        same instrument set and timeframe, and, when ``group_id`` is given, the same span
        and cost contract (so their daily series are comparable)."""
        from purgedcv import probability_of_backtest_overfitting
        want = sorted(instruments)
        ts = [t for t in self.trials(study_id=study_id, timeframe=timeframe, group_id=group_id)
              if t["instruments"] == want and t.get("returns_file")]
        # one row per distinct parameter set (latest wins)
        by_hash = {t["params_hash"]: t for t in ts}
        ts = list(by_hash.values())
        if len(ts) < 2:
            return dict(pbo=float("nan"), n_configs=len(ts), note="need at least 2 configurations")
        series = [self.load_returns(t) for t in ts]
        days = np.unique(np.concatenate([d for d, _ in series]))
        mat = np.zeros((len(ts), len(days)))
        for k, (d, r) in enumerate(series):
            mat[k, np.searchsorted(days, d)] = r
        if mat.shape[1] < n_splits:
            return dict(pbo=float("nan"), n_configs=len(ts), note="too few observations")
        res = probability_of_backtest_overfitting(mat, n_splits=n_splits)
        return dict(pbo=float(res.pbo), n_configs=len(ts), n_combos=int(res.n_combos),
                    slope=float(res.slope), note="")
