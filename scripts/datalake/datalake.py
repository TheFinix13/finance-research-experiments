#!/usr/bin/env python3
"""Private data-lake manifest tool.

Vendor-licensed market data stays in a private folder outside git (default ~/DataLake, override
with DATALAKE_ROOT). Git keeps only a manifest per source in data_manifest/<source>.jsonl:
relative path, bytes, SHA-256, rows, first and last bar, columns, licence key and acquisition note.

Commands
  add     SOURCE FILE... --dest SUBDIR --origin TEXT [--licence-key K]   copy into the lake, write manifest rows
  scan    SOURCE DIR --origin TEXT [--licence-key K]                      manifest rows for files already in the lake
  verify  [SOURCE]                                                         re-hash lake files against the manifest
  guard                                                                    fail if git tracks restricted market data

Nothing here touches the network or deletes anything.
"""
from __future__ import annotations

import argparse
import datetime as dt
import fnmatch
import hashlib
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
MANIFEST_DIR = REPO / "data_manifest"
LAKE = Path(os.environ.get("DATALAKE_ROOT", Path.home() / "DataLake")).expanduser()

RESTRICTED_GLOBS = [
    "data/**/*.parquet",
    "data/**/*.bi5",
    "data/**/*.feather",
    "data/**/*.csv",
    "data/**/*.zip",
    "**/cache/**/*.bi5",
]
# Small, hand-built or open-licence files that are allowed in git even under data/.
ALLOWED_TRACKED = [
    "data/calendars/*",
    "data/calendars_*/*",
    "data/**/MANIFEST.md",
    "data/**/*MANIFEST*.json",
]


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def describe_parquet(path: Path) -> dict:
    try:
        import pandas as pd
    except ImportError:
        return {}
    try:
        df = pd.read_parquet(path)
    except Exception as exc:  # noqa: BLE001
        return {"read_error": str(exc)[:120]}
    out = {"rows": int(len(df)), "columns": [str(c) for c in df.columns]}
    idx = df["time"] if "time" in df.columns else df.index
    if len(df) and str(idx.dtype).startswith("datetime"):
        out["first"], out["last"] = str(idx.min()), str(idx.max())
    return out


def manifest_path(source: str) -> Path:
    return MANIFEST_DIR / f"{source}.jsonl"


def load_manifest(source: str) -> dict[str, dict]:
    p = manifest_path(source)
    if not p.exists():
        return {}
    rows = [json.loads(line) for line in p.read_text().splitlines() if line.strip()]
    return {r["path"]: r for r in rows}


def save_manifest(source: str, rows: dict[str, dict]) -> None:
    MANIFEST_DIR.mkdir(exist_ok=True)
    lines = [json.dumps(rows[k], sort_keys=True) for k in sorted(rows)]
    manifest_path(source).write_text("\n".join(lines) + "\n")


def make_row(rel: str, path: Path, args: argparse.Namespace) -> dict:
    row = {
        "path": rel,
        "bytes": path.stat().st_size,
        "sha256": sha256(path),
        "licence_key": args.licence_key,
        "origin": args.origin,
        "recorded": dt.date.today().isoformat(),
    }
    if path.suffix == ".parquet":
        row.update(describe_parquet(path))
    return row


def cmd_add(args: argparse.Namespace) -> int:
    rows = load_manifest(args.source)
    dest_dir = LAKE / args.source / args.dest
    dest_dir.mkdir(parents=True, exist_ok=True)
    for f in map(Path, args.files):
        target = dest_dir / f.name
        if target.exists() and sha256(target) != sha256(f):
            print(f"REFUSE: {target} exists with different content", file=sys.stderr)
            return 2
        if not target.exists():
            shutil.copy2(f, target)
            target.chmod(0o444)
        rel = str(target.relative_to(LAKE))
        rows[rel] = make_row(rel, target, args)
        print(f"added {rel}")
    save_manifest(args.source, rows)
    return 0


def cmd_scan(args: argparse.Namespace) -> int:
    rows = load_manifest(args.source)
    base = Path(args.dir).expanduser().resolve()
    for f in sorted(p for p in base.rglob("*") if p.is_file()):
        rel = str(f.relative_to(LAKE))
        rows[rel] = make_row(rel, f, args)
    save_manifest(args.source, rows)
    print(f"{len(rows)} rows in {manifest_path(args.source)}")
    return 0


def cmd_verify(args: argparse.Namespace) -> int:
    sources = [args.source] if args.source else sorted(p.stem for p in MANIFEST_DIR.glob("*.jsonl"))
    bad = 0
    for source in sources:
        rows = load_manifest(source)
        for rel, row in rows.items():
            p = LAKE / rel
            if not p.exists():
                print(f"MISSING  {rel}")
                bad += 1
            elif sha256(p) != row["sha256"]:
                print(f"CHANGED  {rel}")
                bad += 1
        print(f"{source}: {len(rows)} rows checked")
    print("OK" if not bad else f"{bad} problem(s)")
    return 1 if bad else 0


def tracked_files() -> list[str]:
    out = subprocess.run(["git", "ls-files"], cwd=REPO, capture_output=True, text=True, check=True)
    return out.stdout.splitlines()


def matches(path: str, patterns: list[str]) -> bool:
    return any(fnmatch.fnmatch(path, p) or fnmatch.fnmatch(path, p.replace("**/", "")) for p in patterns)


def cmd_guard(_: argparse.Namespace) -> int:
    hits = [f for f in tracked_files() if matches(f, RESTRICTED_GLOBS) and not matches(f, ALLOWED_TRACKED)]
    for h in hits:
        print(f"RESTRICTED DATA TRACKED: {h}")
    print("OK: no restricted market data is tracked" if not hits else f"{len(hits)} file(s): run git rm --cached on them")
    return 1 if hits else 0


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name in ("add", "scan"):
        p = sub.add_parser(name)
        p.add_argument("source")
        if name == "add":
            p.add_argument("files", nargs="+")
            p.add_argument("--dest", required=True)
        else:
            p.add_argument("dir")
        p.add_argument("--origin", required=True)
        p.add_argument("--licence-key", default=None)
    v = sub.add_parser("verify")
    v.add_argument("source", nargs="?")
    sub.add_parser("guard")
    args = ap.parse_args()
    if args.cmd in ("add", "scan", "verify") and not LAKE.exists():
        print(f"data lake not found at {LAKE}", file=sys.stderr)
        return 2
    return {"add": cmd_add, "scan": cmd_scan, "verify": cmd_verify, "guard": cmd_guard}[args.cmd](args)


if __name__ == "__main__":
    sys.exit(main())
