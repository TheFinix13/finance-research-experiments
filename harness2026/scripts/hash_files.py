"""Print SHA-256 and line count for every harness file (for REVIEW_REQUEST.md)."""
import hashlib
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SKIP = {"__pycache__", ".pytest_cache", "archive_v0.1", "superseded_run1", "superseded_run2_trust_unchecked", "superseded_run3_pre_round3"}
rows = []
for p in sorted(ROOT.rglob("*")):
    if p.is_dir() or any(s in p.parts for s in SKIP) or p.suffix in {".pyc", ".npz"}:
        continue
    if p.name in {"REVIEW_REQUEST.md"}:
        continue
    b = p.read_bytes()
    rows.append((str(p.relative_to(ROOT)), hashlib.sha256(b).hexdigest(), b.count(b"\n")))
for r in rows:
    print(f"| `{r[0]}` | {r[2]} | `{r[1]}` |")
