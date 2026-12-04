"""Bar data container, loader and sealed-span guard.

``load_bars`` is the only door to price files that the harness uses. A file's
sealed span comes from ``config/seals.json`` (2025-01-01 onward by default).
If the requested range contains any bar inside the sealed span, ``load_bars``
raises ``SealedSpanError`` unless

  * ``clip_sealed=True`` (the caller explicitly asks for the unsealed part
    only; the sealed bars are dropped before anything is returned), or
  * the ledger shows an ``open_seal(study_id, files=[...])`` for this file.

Trust. If a trust manifest exists (``config/data_trust.json``, else the repository's
``data_trust.json``, or ``$H2026_DATA_TRUST``), only files it lists as TRUSTED or
TRUSTED-WITH-CAVEAT can be loaded, matched by resolved path (or by basename for entries
without a path), with the audited SHA-256 and with the entry's ``loader_rules`` applied
(usable_from, clip_from, clip_to, drop_flat_zero_volume, drop_zero_volume, drop_off_grid;
an unknown rule fails closed). QUARANTINED, unlisted, or changed files raise
``UntrustedDataError``. ``burnt_from`` marks bars that may be used for validation only. If no
manifest exists, spans carry ``trust: "unchecked"`` so reports show it.

Limits (stated in the README): this guards the harness, not the disk. A
script that calls ``pandas.read_parquet`` on the file directly bypasses it.
"""
from __future__ import annotations

import contextlib
import contextvars
import hashlib
import json
from dataclasses import dataclass, field, replace
from pathlib import Path

import numpy as np
import pandas as pd

CONFIG_DIR = Path(__file__).resolve().parent.parent / "config"
TF_SECONDS = {"M1": 60, "M5": 300, "M15": 900, "M30": 1800, "H1": 3600,
              "H4": 14400, "D1": 86400, "W1": 604800}


class SealedSpanError(Exception):
    """A request would return bars inside a sealed span."""


class SealAlreadyOpened(Exception):
    """open_seal was called a second time for the same study."""


class BurntSpanError(Exception):
    """The request contains bars marked BURNT (validation only) and validation_only was not set."""


class GuardConfigError(Exception):
    """A guard file is unavailable (trust manifest, burnt spans) or a guard override was used
    outside ``unguarded()``: the harness refuses rather than load unchecked."""


class ForwardSpanError(Exception):
    """The request reaches the forward final-test span (fwd_from) without final_test=True and an open seal."""


class FeedMismatchError(Exception):
    """Two files of the same symbol from different feeds were combined into one series."""


class UntrustedDataError(Exception):
    """The file is not listed as TRUSTED in data_trust.json (or its hash differs)."""


def _ts(x) -> float:
    t = pd.Timestamp(x)
    if t.tzinfo is None:
        t = t.tz_localize("UTC")
    return float(t.timestamp())


_UNGUARDED: contextvars.ContextVar = contextvars.ContextVar("h2026_unguarded", default=False)


@contextlib.contextmanager
def unguarded():
    """TEST-ONLY context. Inside it ``load_bars`` and ``run_study`` accept a custom seal, a custom
    or absent trust manifest and absent burnt spans (synthetic files, unit tests). Outside it any
    such override raises ``GuardConfigError`` and a missing manifest refuses to load."""
    token = _UNGUARDED.set(True)
    try:
        yield
    finally:
        _UNGUARDED.reset(token)


def _first(d: dict, *keys, default=None):
    for k in keys:
        if k in d and d[k] not in (None, ""):
            return d[k]
    return default


def _name(entry: dict) -> str | None:
    v = _first(entry, "file", "path", "name", "filename")
    return Path(v).name if v else None


@dataclass(frozen=True)
class SealConfig:
    """Sealed spans per file. A file's sealed set is the UNION of the default span
    (``default_sealed_from`` onward) and any spans listed for it, so a listing can only
    make a file stricter; ``unseal_default: true`` on a file entry is the one explicit way
    to drop the default for that file.

    Accepted input shapes (the proposed seal file may use any of them):
      {"default_sealed_from": "2025-01-01", "files": {"X.parquet": {"sealed_from": d, "sealed_to": d}}}
      {"files": {"X.parquet": "2024-06-01"}}                       (date string = sealed_from)
      {"files": {"X.parquet": [{"sealed_from": d, "sealed_to": d}, ...]}}      (several spans)
      {"seals" | "spans" | "files": [{"file": "X.parquet", "sealed_from": d, "sealed_to": d}, ...]}
    Date keys may be sealed_from/from/start and sealed_to/to/end."""
    default_sealed_from: str = "2025-01-01"
    files: dict = field(default_factory=dict)   # basename -> list of {"sealed_from", "sealed_to"}
    unseal_default: frozenset = frozenset()
    burnt: dict = field(default_factory=dict)   # basename -> burnt_from (validation only from there on)
    by_path: dict = field(default_factory=dict)  # path_rel -> list of spans (wins over basename)
    by_path_burnt: dict = field(default_factory=dict)
    forward_from: str | None = None              # forward final-test start for every file (never mined)
    fwd: dict = field(default_factory=dict)      # basename -> fwd_from
    by_path_fwd: dict = field(default_factory=dict)

    @classmethod
    def from_dict(cls, d: dict) -> "SealConfig":
        default = _first(d, "default_sealed_from", "default_from", default="2025-01-01")
        unseal: set[str] = set()

        fwd: dict[str, str] = {}

        def parse(raw, keyer, fwd_into=None):
            out: dict[str, list] = {}
            burnt: dict[str, str] = {}

            def add(name, item):
                if isinstance(item, str):
                    item = {"sealed_from": item}
                lo = _first(item, "sealed_from", "from", "start")
                hi = _first(item, "sealed_to", "to", "end")
                if item.get("unseal_default"):
                    unseal.add(name)
                if item.get("burnt_from"):
                    burnt[name] = min(burnt.get(name, "9999"), str(item["burnt_from"])[:10])
                if item.get("fwd_from") and fwd_into is not None:
                    fwd_into[name] = min(fwd_into.get(name, "9999"), str(item["fwd_from"])[:10])
                if lo or hi:
                    out.setdefault(name, []).append({"sealed_from": lo, "sealed_to": hi,
                                                     "note": item.get("note", "")})
                else:
                    out.setdefault(name, [])
            if isinstance(raw, dict):
                for name, v in raw.items():
                    for item in (v if isinstance(v, list) else [v]):
                        add(keyer(name), item)
            else:
                for entry in raw:
                    add(keyer(_first(entry, "path_rel", "file", "path", "name") or ""), entry)
            return out, burnt
        by_path_fwd: dict[str, str] = {}
        files, burnt = parse(_first(d, "files", "seals", "spans", "sealed_spans", default={}),
                             lambda n: Path(n).name, fwd)
        by_path, burnt_p = parse(d.get("files_by_path") or {}, str, by_path_fwd)
        return cls(default, files, frozenset(unseal), burnt, by_path, burnt_p,
                   d.get("forward_final_test_from"), fwd, by_path_fwd)

    @classmethod
    def load(cls, path: str | Path | None = None, include_proposed: bool = True) -> "SealConfig":
        """``path`` (default ``config/seals.json``), merged by ``strictest`` with the data-audit
        session's ``proposed_seals.json`` at the repository root when that file exists. The merge
        can only add sealed and burnt spans, never remove one, so applying a proposal is safe;
        pass ``include_proposed=False`` for the file alone."""
        p = Path(path) if path else CONFIG_DIR / "seals.json"
        base = cls.from_dict(json.loads(p.read_text()))
        prop = CONFIG_DIR.parent.parent / "proposed_seals.json"
        if include_proposed and path is None and prop.exists():
            return cls.strictest(base, cls.from_dict(json.loads(prop.read_text())))
        return base

    @staticmethod
    def strictest(*cfgs: "SealConfig") -> "SealConfig":
        """Union of several configs: a bar is sealed if any of them seals it."""
        default = min(c.default_sealed_from for c in cfgs)
        files: dict[str, list] = {}
        for c in cfgs:
            for k, v in c.files.items():
                files.setdefault(k, []).extend(v)
            if c.default_sealed_from != default:   # a looser default must not loosen the union
                pass
        burnt: dict[str, str] = {}
        by_path: dict[str, list] = {}
        by_path_burnt: dict[str, str] = {}
        for c in cfgs:
            for k, v in c.burnt.items():
                burnt[k] = min(burnt.get(k, "9999"), v)
            for k, v in c.by_path.items():
                by_path.setdefault(k, []).extend(v)
            for k, v in c.by_path_burnt.items():
                by_path_burnt[k] = min(by_path_burnt.get(k, "9999"), v)
        fwd: dict[str, str] = {}
        by_path_fwd: dict[str, str] = {}
        for c in cfgs:
            for k, v in c.fwd.items():
                fwd[k] = min(fwd.get(k, "9999"), v)
            for k, v in c.by_path_fwd.items():
                by_path_fwd[k] = min(by_path_fwd.get(k, "9999"), v)
        fwd_from = min([c.forward_from for c in cfgs if c.forward_from], default=None)
        return SealConfig(default, files, frozenset.intersection(*[c.unseal_default for c in cfgs]),
                          burnt, by_path, by_path_burnt, fwd_from, fwd, by_path_fwd)

    def _by_path_key(self, filename) -> str | None:
        full = Path(filename).resolve().as_posix()
        for key in self.by_path:
            if full.endswith("/" + key.lstrip("/")):
                return key
        return None

    def burnt_from(self, filename) -> str | None:
        """Earliest burnt_from recorded for the file (by path when known, else basename)."""
        k = self._by_path_key(filename)
        cands = [self.by_path_burnt.get(k)] if k else []
        cands.append(self.burnt.get(Path(filename).name))
        cands = [c for c in cands if c]
        return min(cands) if cands else None

    def burnt_for_symbol(self, symbol: str) -> str | None:
        """Earliest burnt_from of any file of this symbol (every timeframe and feed: the file
        names are SYMBOL_TF.ext)."""
        pre = f"{symbol}_"
        c = [v for k, v in list(self.burnt.items()) + [(Path(k).name, v) for k, v in self.by_path_burnt.items()]
             if k.startswith(pre)]
        return min(c) if c else None

    def forward_from_for(self, filename) -> str | None:
        k = self._by_path_key(filename) if Path(filename).exists() else None
        c = [self.forward_from, self.fwd.get(Path(filename).name), self.by_path_fwd.get(k) if k else None]
        c = [x for x in c if x]
        return min(c) if c else None

    def spans(self, filename: str) -> list[tuple[float, float]]:
        name = Path(filename).name
        out = []
        if name not in self.unseal_default:
            out.append((_ts(self.default_sealed_from), float("inf")))
        k = self._by_path_key(filename) if Path(filename).exists() else None
        raw = self.by_path[k] if k else self.files.get(name, [])
        for item in (raw if isinstance(raw, list) else [raw]):
            if isinstance(item, str):
                item = {"sealed_from": item}
            lo = _ts(item["sealed_from"]) if item.get("sealed_from") else -float("inf")
            hi = _ts(item["sealed_to"]) if item.get("sealed_to") else float("inf")
            out.append((lo, hi))
        return out or [(float("inf"), float("inf"))]

    def span(self, filename: str) -> tuple[float, float]:
        """Earliest sealed span (kept for callers that expect one)."""
        return min(self.spans(filename))


ALLOWED_VERDICTS = ("TRUSTED", "TRUSTED-WITH-CAVEAT")
KNOWN_RULES = {"usable_from", "usable_to", "clip_from", "clip_to", "drop_flat_zero_volume",
               "drop_zero_volume", "drop_off_grid"}
SUPPORTED_SCHEMA = 1


@dataclass(frozen=True)
class BurntSpans:
    """``burnt_spans.json``: the one place that says which instruments have burnt spans
    ({"entries": [{"symbol", "burnt_from", ...}]}). A burnt_from applies to EVERY timeframe and
    feed of the symbol, whatever the file is called. Burnt bars are validation-only."""
    by_symbol: dict = field(default_factory=dict)
    source: str = ""

    @classmethod
    def from_dict(cls, d: dict, source: str = "") -> "BurntSpans":
        out: dict[str, str] = {}
        for e in d.get("entries", []):
            if e.get("symbol") and e.get("burnt_from"):
                out[e["symbol"]] = min(out.get(e["symbol"], "9999"), str(e["burnt_from"])[:10])
        return cls(out, source)

    @classmethod
    def load(cls, path: str | Path | None = None) -> "BurntSpans | None":
        import os
        if path:
            cands = [Path(path)]
        elif os.environ.get("H2026_BURNT_SPANS"):
            cands = [Path(os.environ["H2026_BURNT_SPANS"])]
            if not cands[0].exists() and not _UNGUARDED.get():
                raise GuardConfigError(f"H2026_BURNT_SPANS={cands[0]} does not exist (typo?)")
        else:
            cands = [CONFIG_DIR / "burnt_spans.json", CONFIG_DIR.parent.parent / "burnt_spans.json"]
        for p in cands:
            if p.exists():
                return cls.from_dict(json.loads(p.read_text()), str(p))
        return None

    def burnt_from(self, symbol: str) -> str | None:
        return self.by_symbol.get(symbol)


@dataclass(frozen=True)
class TrustEntry:
    name: str
    path: str | None
    status: str
    sha256: str | None
    rules: dict
    burnt_from: str | None = None
    reason: str = ""
    loadable: bool | None = None
    sealed_from: str | None = None
    fwd_from: str | None = None
    discontinuities: tuple = ()
    feed_mismatch: bool = False
    kind: str = ""
    symbol: str = ""
    strict: bool = False          # schema-versioned manifest: loadable true and a sha256 are required
    timeframe: str = ""


@dataclass(frozen=True)
class TrustConfig:
    """Per-file trust verdicts from the data audit (``data_trust.json``).

    Real shape (written by the data-audit session): {"files": [{"file", "path", "sha256",
    "verdict": "TRUSTED" | "TRUSTED-WITH-CAVEAT" | "QUARANTINED", "loader_rules": {...},
    "burnt_from", "reason", ...}]}. Simpler shapes are also accepted: {"files": {"X.parquet":
    "TRUSTED"}}, {"X.parquet": {"status": ..., "sha256": ...}}, a list with "status"/"trust".
    Only TRUSTED and TRUSTED-WITH-CAVEAT (any case) or ``"trusted": true`` pass; entries are
    matched by resolved path when they carry one, so two files with the same basename in
    different stores are kept apart."""
    entries: tuple = ()
    source: str = ""

    @classmethod
    def from_dict(cls, d: dict, source: str = "") -> "TrustConfig":
        if isinstance(d, dict) and d.get("schema_version") is not None \
                and int(d["schema_version"]) > SUPPORTED_SCHEMA:
            raise UntrustedDataError(f"{source or 'data_trust.json'}: schema_version "
                                     f"{d['schema_version']} is newer than the loader's "
                                     f"{SUPPORTED_SCHEMA}; refusing to guess")
        base = Path(d["base_dir"]) if isinstance(d, dict) and d.get("base_dir") else None
        versioned = isinstance(d, dict) and d.get("schema_version") is not None
        raw = d.get("files", d) if isinstance(d, dict) else d
        ents: list[TrustEntry] = []

        def rules_of(v) -> dict:
            r = dict(v.get("loader_rules") or {})          # legacy key: unknown rules fail closed
            # schema v1 "caveat": unknown fields are ignored (MANIFEST_SPEC.md, rule 5); a new
            # data-cleaning rule would arrive with a higher schema_version, which is refused
            r.update({k: x for k, x in (v.get("caveat") or {}).items() if k in KNOWN_RULES})
            # null, false and empty values mean "no rule"
            return {k: x for k, x in r.items() if x not in (None, False, [], "")}

        def make(name, v, key=None):
            if isinstance(v, str):
                v = {"status": v}
            st = _first(v, "verdict", "status", "trust", "state")
            if st is None and "trusted" in v:
                st = "TRUSTED" if v["trusted"] else "UNTRUSTED"
            rel = _first(v, "path_rel") or (key if key and "/" in str(key) else None)
            p = _first(v, "path")
            if rel and base is not None:
                full = str((base / rel).resolve())
            elif p:
                full = str(Path(p).resolve())
            else:
                full = None
            seal = v.get("seal") or {}
            caveat = v.get("caveat") or {}
            return TrustEntry(
                Path(_first(v, "file", "name") or key or name or "").name, full, str(st),
                _first(v, "sha256", "file_sha256", "hash"), rules_of(v),
                seal.get("burnt_from") or v.get("burnt_from"), str(v.get("reason", "")),
                v.get("loadable"), seal.get("sealed_from") or v.get("sealed_from"),
                seal.get("fwd_from") or v.get("fwd_from"),
                tuple(tuple(sorted(x.items())) for x in caveat.get("known_discontinuities") or ()),
                bool(caveat.get("feed_mismatch_with_dukascopy")), str(v.get("kind", "")),
                str(v.get("symbol", "")), versioned, str(v.get("timeframe", "")))
        meta = {"version", "generated", "note", "notes", "written", "author", "rule", "spec",
                "schema_version", "base_dir", "key", "verdict_values", "loadable_verdicts"}
        if isinstance(raw, dict):
            for k, v in raw.items():
                if isinstance(v, (str, dict)) and k not in meta:
                    ents.append(make(k, v, k))
        else:
            for e in raw:
                if _name(e) or _first(e, "path_rel"):
                    ents.append(make(_name(e) or "", e))
        return cls(tuple(ents), source)

    @classmethod
    def load(cls, path: str | Path | None = None) -> "TrustConfig | None":
        """The trust manifest. Order: explicit path; $H2026_DATA_TRUST (if set it is the only
        place looked at, and a path that does not exist is an ERROR, not "no manifest");
        config/data_trust.json; the repository's data_trust.json. Returns None only when no
        candidate exists at all; ``load_bars`` treats that as fatal outside ``unguarded()``."""
        import os
        if path:
            cands = [Path(path)]
        elif os.environ.get("H2026_DATA_TRUST"):
            cands = [Path(os.environ["H2026_DATA_TRUST"])]
            if not cands[0].exists() and not _UNGUARDED.get():
                raise GuardConfigError(f"H2026_DATA_TRUST={cands[0]} does not exist (typo?); "
                                       "refusing to fall back to unchecked data")
        else:
            cands = [CONFIG_DIR / "data_trust.json", CONFIG_DIR.parent.parent / "data_trust.json"]
        for p in cands:
            if p.exists():
                return cls.from_dict(json.loads(p.read_text()), str(p))
        return None

    def burnt_for_symbol(self, symbol: str) -> str | None:
        c = [e.burnt_from for e in self.entries if e.symbol == symbol and e.burnt_from]
        return min(c) if c else None

    def lookup(self, path: Path) -> TrustEntry:
        full = str(path.resolve())
        for e in self.entries:
            if e.path == full:
                return e
        by_name = [e for e in self.entries if e.path is None and e.name == path.name]
        if len(by_name) == 1:
            return by_name[0]
        where = self.source or "data_trust.json"
        raise UntrustedDataError(f"{path.name}: {full} is not listed in {where}"
                                 + (" (ambiguous basename)" if len(by_name) > 1 else ""))

    def check(self, path: str | Path, sha256: str) -> TrustEntry:
        path = Path(path)
        e = self.lookup(path)
        where = self.source or "data_trust.json"
        if e.loadable is False:
            raise UntrustedDataError(f"{path.name}: loadable=false in {where} ({e.status})")
        if e.strict and (e.loadable is not True or not e.sha256):
            raise UntrustedDataError(f"{path.name}: schema-versioned manifest entry without "
                                     "loadable=true and an audited sha256: refusing (fail closed)")
        if e.status.strip().upper() not in ALLOWED_VERDICTS:
            raise UntrustedDataError(f"{path.name}: status {e.status!r} in {where} "
                                     "(only TRUSTED and TRUSTED-WITH-CAVEAT files can be loaded)")
        if e.sha256 and e.sha256.lower() != sha256.lower():
            raise UntrustedDataError(f"{path.name}: SHA-256 differs from the audited file "
                                     f"({sha256[:12]} vs {e.sha256[:12]})")
        unknown = set(e.rules) - KNOWN_RULES
        if unknown:
            raise UntrustedDataError(f"{path.name}: unknown loader rule(s) {sorted(unknown)}; "
                                     "refusing to load rather than guess")
        return e


def time_rules_mask(secs: np.ndarray, rules: dict, tf_seconds: int) -> np.ndarray:
    """Caveat rules that depend only on the timestamp. ``clip_from`` is NOT applied here: it is
    the forward final-test boundary and is enforced as ``fwd_from`` (so it can raise, and so
    ``final_test=True`` can load those bars)."""
    keep = np.ones(len(secs), dtype=bool)
    if "usable_from" in rules:
        keep &= secs >= _ts(rules["usable_from"])
    if "usable_to" in rules:
        keep &= secs < _ts(rules["usable_to"]) + 86400
    if "clip_to" in rules:
        keep &= secs < _ts(rules["clip_to"]) + 86400
    if rules.get("drop_off_grid"):
        keep &= (secs % tf_seconds) == 0
    return keep


def price_rules_mask(o, h, l, c, v, rules: dict) -> np.ndarray:
    keep = np.ones(len(o), dtype=bool)
    if rules.get("drop_zero_volume"):
        keep &= ~(v == 0)
    if rules.get("drop_flat_zero_volume"):
        keep &= ~((v == 0) & (o == h) & (h == l) & (l == c))
    return keep


def apply_loader_rules(secs: np.ndarray, o, h, l, c, v, rules: dict, tf_seconds: int) -> np.ndarray:
    """Boolean mask of bars that survive the manifest's loader rules."""
    keep = np.ones(len(secs), dtype=bool)
    if "usable_from" in rules:
        keep &= secs >= _ts(rules["usable_from"])
    if "usable_to" in rules:                       # bars after the END of this day are dropped
        keep &= secs < _ts(rules["usable_to"]) + 86400
    if "clip_from" in rules:                       # bars at or after this instant are dropped
        keep &= secs < _ts(rules["clip_from"])
    if "clip_to" in rules:                         # bars after the END of this day are dropped
        keep &= secs < _ts(rules["clip_to"]) + 86400
    if rules.get("drop_zero_volume"):
        keep &= ~(v == 0)
    if rules.get("drop_flat_zero_volume"):
        keep &= ~((v == 0) & (o == h) & (h == l) & (l == c))
    if rules.get("drop_off_grid"):
        keep &= (secs % tf_seconds) == 0
    return keep


@dataclass(frozen=True)
class BarData:
    symbol: str
    timeframe: str
    tf_seconds: int
    time: np.ndarray        # epoch seconds, int64, bar OPEN time
    open: np.ndarray
    high: np.ndarray
    low: np.ndarray
    close: np.ndarray
    volume: np.ndarray
    source_file: str = ""
    file_sha256: str = ""
    touched_sealed: bool = False
    trust: str = "unchecked"          # the manifest's verdict, or "unchecked" when none exists
    burnt_from: str | None = None     # bars from here on may be used for validation only
    touched_burnt: bool = False
    trust_reason: str = ""
    rules_applied: dict = field(default_factory=dict)
    discontinuity_bars: tuple = ()    # bar indices at which the series jumps (treated as gaps)
    feed_mismatch: bool = False
    kind: str = ""
    touched_forward: bool = False     # bars from fwd_from on (the forward final test) were loaded
    final_test: bool = False

    def __len__(self) -> int:
        return len(self.time)

    def slice(self, a: int, b: int) -> "BarData":
        return replace(self, time=self.time[a:b].copy(), open=self.open[a:b].copy(),
                       high=self.high[a:b].copy(), low=self.low[a:b].copy(),
                       close=self.close[a:b].copy(), volume=self.volume[a:b].copy(),
                       discontinuity_bars=tuple(i - a for i in self.discontinuity_bars if a <= i < b))

    def prefix(self, n: int) -> "BarData":
        return self.slice(0, n)

    def replace_arrays(self, **arrs) -> "BarData":
        return replace(self, **arrs)

    @property
    def span(self) -> tuple[str, str]:
        if len(self) == 0:
            return ("", "")
        f = lambda t: pd.Timestamp(int(t), unit="s", tz="UTC").isoformat()
        return f(self.time[0]), f(self.time[-1])

    @classmethod
    def from_frame(cls, df: pd.DataFrame, symbol: str, timeframe: str, **kw) -> "BarData":
        secs = _epoch_seconds(pd.DatetimeIndex(df.index))
        vol = df["volume"].to_numpy(float) if "volume" in df else np.zeros(len(df))
        return cls(symbol, timeframe, TF_SECONDS[timeframe], np.asarray(secs, dtype=np.int64),
                   df["open"].to_numpy(float), df["high"].to_numpy(float),
                   df["low"].to_numpy(float), df["close"].to_numpy(float), vol, **kw)


def _epoch_seconds(idx: pd.DatetimeIndex) -> np.ndarray:
    """UTC epoch seconds (int64) whatever the index unit (pandas 3 keeps s, ms, us)."""
    if idx.tz is None:
        idx = idx.tz_localize("UTC")
    naive = idx.tz_convert("UTC").tz_localize(None)
    return naive.to_numpy().astype("datetime64[s]").astype(np.int64)


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _parquet_index_name(path: Path) -> str | None:
    import pyarrow.parquet as pq
    md = pq.ParquetFile(path).schema_arrow.pandas_metadata or {}
    cols = [c for c in md.get("index_columns", []) if isinstance(c, str)]
    return cols[0] if len(cols) == 1 else None


def _read_times(path: Path):
    """Timestamps (epoch seconds) of every row WITHOUT reading the price columns, plus the
    full frame for CSV (small Exness exports are read whole)."""
    if path.suffix.lower() == ".csv":
        df = pd.read_csv(path)
        df.index = pd.to_datetime(df[df.columns[0]], utc=True)
        if "volume" not in df:
            df["volume"] = df["tick_volume"] if "tick_volume" in df else 0.0
        df = df[["open", "high", "low", "close", "volume"]]
        return _epoch_seconds(pd.DatetimeIndex(df.index)), df
    import pyarrow.parquet as pq
    name = _parquet_index_name(path)
    if name is not None:
        t = pq.read_table(path, columns=[name])
        ts = t.column(0).to_numpy(zero_copy_only=False)
        ts = np.asarray(ts).astype("datetime64[s]").astype(np.int64)      # the stored index is UTC
        return ts, None
    df = pd.read_parquet(path)
    return _epoch_seconds(pd.DatetimeIndex(df.index)), df


def _read_prices(path: Path, secs_all: np.ndarray, rows: np.ndarray, frame) -> pd.DataFrame:
    """Prices for the wanted rows only. Parquet with a named index: a row filter on the time
    bounds of the wanted rows (the reader decodes row groups; filtered rows are never returned
    and never reach a DataFrame). Otherwise the frame already read, subset."""
    if frame is not None:
        return frame.iloc[rows].sort_index()
    import pyarrow.parquet as pq
    name = _parquet_index_name(path)
    lo = pd.Timestamp(int(secs_all[rows].min()), unit="s", tz="UTC")
    hi = pd.Timestamp(int(secs_all[rows].max()), unit="s", tz="UTC")
    t = pq.read_table(path, filters=[(name, ">=", lo), (name, "<=", hi)])
    df = t.to_pandas().sort_index()
    if df.index.tz is None:
        df.index = df.index.tz_localize("UTC")
    got = _epoch_seconds(pd.DatetimeIndex(df.index))
    return df.loc[np.isin(got, secs_all[rows])]


def _resolve_guards(seal, trust, burnt):
    """Guard files for one load. Overrides (a custom seal, a custom or absent manifest, absent
    burnt spans) are test-only: outside ``unguarded()`` they raise, and a missing manifest or
    burnt-spans file is fatal."""
    ung = _UNGUARDED.get()
    if not ung and (seal is not None or not (isinstance(trust, str) and trust == "auto")
                    or not (isinstance(burnt, str) and burnt == "auto")):
        raise GuardConfigError(
            "seal, trust and burnt overrides are only allowed inside h2026.data.unguarded() "
            "(tests); a research run uses the repository's manifest, seal file and burnt spans")
    seal = seal or SealConfig.load()
    tcfg = TrustConfig.load() if isinstance(trust, str) and trust == "auto" else trust
    bsp = BurntSpans.load() if isinstance(burnt, str) and burnt == "auto" else burnt
    if not ung:
        if tcfg is None:
            raise GuardConfigError("no data_trust.json found: refusing to load unchecked data")
        if bsp is None:
            raise GuardConfigError("no burnt_spans.json found: refusing to load without the burnt spans")
    return seal, tcfg, bsp


def load_bars(path: str | Path, symbol: str, timeframe: str, *,
              seal: SealConfig | None = None, ledger=None, study_id: str | None = None,
              start: str | None = None, end: str | None = None,
              clip_sealed: bool = False, validation_only: bool = False, final_test: bool = False,
              trust: "TrustConfig | None | str" = "auto",
              burnt: "BurntSpans | None | str" = "auto") -> BarData:
    """Load bars from a parquet (or Exness CSV) file under every guard.

    Order: (1) guard files and overrides (``GuardConfigError`` if the manifest or burnt spans are
    missing, or an override is used outside ``unguarded()``); (2) trust manifest: path, SHA-256,
    verdict, and that the entry's symbol and timeframe equal the arguments; (3) the timestamps
    only; (4) time-based caveat rules and the request range; (5) the guards, on the REQUESTED bars
    before anything is clipped by a caveat: sealed, burnt (``burnt_from`` from the manifest, the
    seal file or ``burnt_spans.json``, for every timeframe of the symbol) and the forward
    final-test span (``fwd_from``, which includes the manifest's ``clip_from``); (6) only then the
    prices of the surviving rows are read and the price-based rules applied.

    A request that reaches a guarded span RAISES unless it says what it wants: ``clip_sealed=True``
    drops sealed, burnt and forward bars; ``validation_only=True`` allows burnt bars (after an
    open seal if they are also sealed); ``final_test=True`` with an open seal loads forward bars,
    and refuses burnt data and a file with no forward bar. ``start`` and ``end`` are inclusive."""
    path = Path(path)
    seal, tcfg, bsp = _resolve_guards(seal, trust, burnt)
    sha = _sha256(path)
    entry = tcfg.check(path, sha) if tcfg is not None else None     # raises before any bar is read
    if entry is not None:
        for what, want, got in (("symbol", entry.symbol, symbol), ("timeframe", entry.timeframe, timeframe)):
            if want and want != got:
                raise UntrustedDataError(f"{path.name}: the manifest says {what} {want!r} but "
                                         f"{got!r} was requested")
    tf_s = TF_SECONDS[timeframe]
    secs, frame = _read_times(path)
    rules = entry.rules if entry else {}
    keep = time_rules_mask(secs, rules, tf_s)
    lo_req = _ts(start) if start else -float("inf")
    hi_req = _ts(end) if end else float("inf")
    keep &= (secs >= lo_req) & (secs <= hi_req)

    spans = list(seal.spans(path.name))
    if entry and entry.sealed_from:
        spans.append((_ts(entry.sealed_from), float("inf")))
    in_seal = np.zeros(len(secs), dtype=bool)
    for s_lo, s_hi in spans:
        in_seal |= keep & (secs >= s_lo) & (secs < s_hi)
    burnt_from = min([b for b in (entry.burnt_from if entry else None, seal.burnt_from(path),
                                  seal.burnt_for_symbol(symbol),
                                  tcfg.burnt_for_symbol(symbol) if tcfg else None,
                                  bsp.burnt_from(symbol) if bsp else None) if b], default=None)
    # the manifest's clip_from IS the forward boundary: it is enforced here, not silently applied
    fwd_from = min([f for f in (entry.fwd_from if entry else None, rules.get("clip_from"),
                                seal.forward_from_for(path)) if f], default=None)
    in_burnt = keep & (secs >= _ts(burnt_from)) if burnt_from else np.zeros(len(secs), dtype=bool)
    in_fwd = keep & (secs >= _ts(fwd_from)) if fwd_from else np.zeros(len(secs), dtype=bool)
    seal_open = bool(ledger and study_id and ledger.seal_is_open(study_id, path.name))

    if final_test and in_burnt.any():
        raise BurntSpanError(f"{path.name}: burnt bars (from {burnt_from}) can never be part of a "
                             "final test")
    if final_test and not in_fwd.any():
        raise ForwardSpanError(f"{path.name}: final_test=True but the request contains no bar from "
                               f"fwd_from {fwd_from or '(none set)'}: nothing to test")
    if in_fwd.any() and not final_test:
        if clip_sealed:
            keep &= ~in_fwd
        else:
            raise ForwardSpanError(
                f"{path.name}: {int(in_fwd.sum())} bars from {fwd_from} are the forward final-test "
                "span (never mined). Only final_test=True with an open seal can load them; "
                "clip_sealed=True drops them.")
    if final_test and not seal_open:
        raise SealedSpanError(f"{path.name}: final_test needs ledger.open_seal(study_id, files=[...]) first")
    in_burnt &= keep
    in_seal &= keep
    if in_burnt.any() and not validation_only:
        if clip_sealed:
            keep &= ~in_burnt
        else:
            raise BurntSpanError(
                f"{path.name}: {int(in_burnt.sum())} bars from {burnt_from} are BURNT (validation "
                "only, never a final test). Pass validation_only=True after an open_seal, or "
                "clip_sealed=True to drop them.")
    in_seal &= keep
    if in_seal.any() and not seal_open:
        if clip_sealed:
            keep &= ~in_seal
        else:
            raise SealedSpanError(
                f"{path.name}: request {start or 'start'}..{end or 'end'} contains "
                f"{int(in_seal.sum())} sealed bars (sealed from "
                f"{pd.Timestamp(int(secs[in_seal].min()), unit='s', tz='UTC').date()}). "
                f"Use clip_sealed=True or ledger.open_seal(study_id, files=[...]).")

    rows = np.flatnonzero(keep)
    if len(rows):
        out = _read_prices(path, secs, rows, frame)
        osecs = _epoch_seconds(pd.DatetimeIndex(out.index))
        pm = price_rules_mask(out["open"].to_numpy(float), out["high"].to_numpy(float),
                              out["low"].to_numpy(float), out["close"].to_numpy(float),
                              out["volume"].to_numpy(float) if "volume" in out else np.zeros(len(out)),
                              rules)
        out, osecs = out.loc[pm], osecs[pm]
    else:
        out, osecs = pd.DataFrame({c: [] for c in ("open", "high", "low", "close", "volume")},
                                  index=pd.DatetimeIndex([], tz="UTC")), np.array([], dtype=np.int64)
    touched_seal = bool(len(osecs) and any(((osecs >= lo) & (osecs < hi)).any() for lo, hi in spans))
    touched_burnt = bool(burnt_from and (osecs >= _ts(burnt_from)).any())
    touched_fwd = bool(fwd_from and (osecs >= _ts(fwd_from)).any())
    disc = []
    if entry:
        for item in entry.discontinuities:
            date = dict(item).get("date")
            if date:
                i = int(np.searchsorted(osecs, _ts(date)))
                if 0 < i < len(osecs):
                    disc.append(i)
    return BarData.from_frame(out, symbol, timeframe, source_file=path.name, file_sha256=sha,
                              touched_sealed=touched_seal,
                              trust=entry.status.strip().upper() if entry else "unchecked",
                              burnt_from=burnt_from, touched_burnt=touched_burnt,
                              trust_reason=entry.reason[:300] if entry else "",
                              rules_applied=dict(rules), discontinuity_bars=tuple(sorted(set(disc))),
                              feed_mismatch=bool(entry and entry.feed_mismatch),
                              touched_forward=touched_fwd, final_test=bool(final_test),
                              kind=entry.kind if entry else path.suffix.lstrip("."))


def concat_bars(a: BarData, b: BarData) -> BarData:
    """Join two BarData of one symbol and timeframe into one series, in time order.

    Refuses (``FeedMismatchError``) when either carries ``feed_mismatch`` (its manifest entry
    says it must not be combined with the Dukascopy file of the same symbol) and the two come
    from different files, and when the pieces overlap in time or differ in symbol or timeframe.
    A discontinuity is recorded at the join if the pieces are different files."""
    if (a.symbol, a.timeframe) != (b.symbol, b.timeframe):
        raise ValueError("concat_bars needs the same symbol and timeframe")
    if (a.feed_mismatch or b.feed_mismatch) and (a.source_file, a.file_sha256) != (b.source_file, b.file_sha256):
        raise FeedMismatchError(
            f"{a.symbol} {a.timeframe}: {a.source_file} and {b.source_file} come from different feeds "
            "and the manifest forbids combining them in one series")
    if len(a) and len(b) and b.time[0] <= a.time[-1]:
        raise ValueError("concat_bars: the second piece must start after the first ends")
    join = (len(a),) if (len(a) and len(b)) else ()
    return replace(a, time=np.concatenate([a.time, b.time]), open=np.concatenate([a.open, b.open]),
                   high=np.concatenate([a.high, b.high]), low=np.concatenate([a.low, b.low]),
                   close=np.concatenate([a.close, b.close]), volume=np.concatenate([a.volume, b.volume]),
                   discontinuity_bars=tuple(a.discontinuity_bars) + join
                   + tuple(i + len(a) for i in b.discontinuity_bars),
                   touched_sealed=a.touched_sealed or b.touched_sealed,
                   touched_burnt=a.touched_burnt or b.touched_burnt)
