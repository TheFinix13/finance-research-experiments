"""Data policy guards (docs/dukascopy-data-policy.md, 4 Dec 2026).

What the policy asks of the factory, in code:

* No network, no fetching. The package has no downloader; ``package_import_audit`` proves that
  no module imports a network, broker or language-model library.
* Vendor bars stay in the private lake. Nothing the factory writes (hand-off packages, reports,
  ledger rows) may carry a price series: ``assert_no_bar_payload`` refuses it. Results (tables,
  statistics, trade-level R) are allowed; raw or lightly transformed bars are not.
* The store of results stays out of git: inside the repository it must sit in the ignored
  ``strategy_factory/state`` folder.
* A source held for fetching (Dukascopy: HELD) can never be the target of a data request.
"""
from __future__ import annotations

import ast
import json
from pathlib import Path

DEFAULT_LAKE = Path.home() / "DataLake"

FORBIDDEN_IMPORTS = frozenset({
    "socket", "ssl", "http", "urllib", "urllib3", "requests", "httpx", "aiohttp", "ftplib",
    "smtplib", "telnetlib", "xmlrpc", "websocket", "websockets", "boto3", "botocore",
    "MetaTrader5", "dukascopy_python", "dukascopy", "ccxt", "yfinance", "anthropic", "openai",
    "google", "cohere", "litellm", "langchain", "subprocess",
})

BAR_KEYS = frozenset({"open", "high", "low", "close"})
MAX_PLAIN_SEQUENCE = 500


class PolicyError(RuntimeError):
    pass


def assert_no_bar_payload(obj, where: str = "payload") -> None:
    """Refuse anything that looks like a price series: rows with open/high/low/close, or a long
    numeric array under a price-like key. Trade-level results pass."""
    try:
        import numpy as np
        arr_type = np.ndarray
    except Exception:  # pragma: no cover
        arr_type = ()

    def walk(x, path):
        if isinstance(x, arr_type):
            if x.size > MAX_PLAIN_SEQUENCE:
                raise PolicyError(f"{where}: array of {x.size} values at {path}; price series may not leave the lake")
            return
        if isinstance(x, dict):
            if BAR_KEYS <= {str(k).lower() for k in x}:
                raise PolicyError(f"{where}: a bar-like record (open, high, low, close) at {path}")
            for k, v in x.items():
                if str(k).lower() in BAR_KEYS and isinstance(v, (list, tuple)) and len(v) > 20:
                    raise PolicyError(f"{where}: price column {k!r} with {len(v)} values at {path}")
                walk(v, f"{path}.{k}")
        elif isinstance(x, (list, tuple)):
            if len(x) > MAX_PLAIN_SEQUENCE and all(isinstance(i, (int, float)) for i in x[:50]):
                raise PolicyError(f"{where}: numeric sequence of {len(x)} values at {path}")
            for i, v in enumerate(x[:2000]):
                walk(v, f"{path}[{i}]")

    walk(obj, where)


def assert_store_safe(store_root: str | Path, repo_root: str | Path) -> None:
    """The result store must not sit in a tracked part of the repository."""
    root = Path(store_root).resolve()
    repo = Path(repo_root).resolve()
    try:
        rel = root.relative_to(repo)
    except ValueError:
        return                                  # outside the repository: fine
    allowed = Path("strategy_factory") / "state"
    if not (rel == allowed or allowed in rel.parents):
        raise PolicyError(f"store root {root} is inside the repository outside {allowed}; "
                          "results must live in the ignored state folder or outside the repo")


def package_import_audit(pkg_dir: str | Path | None = None) -> list[str]:
    """Imports of forbidden libraries in the factory package. Empty list means clean."""
    pkg = Path(pkg_dir) if pkg_dir else Path(__file__).resolve().parent
    bad: list[str] = []
    for py in sorted(pkg.rglob("*.py")):
        if "tests" in py.parts:
            continue
        tree = ast.parse(py.read_text(), filename=str(py))
        for node in ast.walk(tree):
            names: list[str] = []
            if isinstance(node, ast.Import):
                names = [a.name for a in node.names]
            elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
                names = [node.module]
            for n in names:
                if n.split(".")[0] in FORBIDDEN_IMPORTS:
                    bad.append(f"{py.name}: imports {n}")
    return bad


def source_status(lake_root: str | Path, source: str) -> dict:
    p = Path(lake_root) / "_manifests" / "SOURCES.json"
    if not p.exists():
        return {"status": "UNKNOWN", "redistribute": False}
    return json.loads(p.read_text()).get(source, {"status": "UNKNOWN", "redistribute": False})


def bulk_fetch_allowed(lake_root: str | Path, source: str) -> bool:
    """True only for a source whose recorded status says it is open for fetching. HELD,
    UNCHECKED and UNKNOWN are all no."""
    st = str(source_status(lake_root, source).get("status", "UNKNOWN")).upper()
    return st.startswith("OK")
