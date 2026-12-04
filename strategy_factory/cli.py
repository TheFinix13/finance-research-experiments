"""Command line for the strategy factory. No network, no subprocess, no model calls.

    python -m strategy_factory --store DIR --lab-root LAB --costs costs.json --mirror bars.jsonl status

``--store`` defaults to ``$FACTORY_STORE`` or ``strategy_factory/state`` under the repo (git-ignored).
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
from pathlib import Path

from . import _harness, graveyard, policy, report
from .store import FactoryStore

REPO = _harness.REPO_ROOT


def _store(args) -> FactoryStore:
    root = Path(args.store or os.environ.get("FACTORY_STORE") or REPO / "strategy_factory" / "state")
    policy.assert_store_safe(root, REPO)
    lab_ledger = None
    if args.lab_ledger:
        from h2026.ledger import Ledger
        lab_ledger = Ledger(args.lab_ledger)
    return FactoryStore(root, lab_ledger=lab_ledger)


def _factory(args, store: FactoryStore):
    from h2026.costs import CostModel
    from .feeds import JsonlMirrorFeed
    from .pipeline import Factory, FactoryConfig
    if not args.costs:
        raise SystemExit("--costs is required: a measured cost table (h2026 CostModel JSON)")
    if not args.mirror:
        raise SystemExit("--mirror is required: the read-only JSONL bar mirror to shadow on")
    costs = CostModel.from_json(args.costs)
    cfg = FactoryConfig(lab_root=args.lab_root, max_active=args.max_active)
    return Factory(store, JsonlMirrorFeed(args.mirror), costs, config=cfg, emit_intents=args.intents)


def _print(obj) -> None:
    print(json.dumps(obj, indent=1, sort_keys=True, default=str))


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="strategy_factory", description=__doc__)
    ap.add_argument("--store")
    ap.add_argument("--lab-root", default=str(REPO))
    ap.add_argument("--lab-ledger", help="the lab's hash-chained ledger, read only, to count earlier trials")
    ap.add_argument("--costs", help="measured cost table JSON")
    ap.add_argument("--mirror", help="JSONL bar mirror (read only)")
    ap.add_argument("--max-active", type=int, default=20)
    ap.add_argument("--intents", action="store_true", help="write would-send intents (demo only, never sent)")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("status")
    sub.add_parser("verify")
    sub.add_parser("audit")
    sub.add_parser("graveyard")
    sub.add_parser("report")
    p = sub.add_parser("intake"); p.add_argument("spec")
    p = sub.add_parser("admit"); p.add_argument("spec_id")
    p = sub.add_parser("run"); p.add_argument("spec_id", nargs="?")
    p = sub.add_parser("handoff"); p.add_argument("spec_id")
    p = sub.add_parser("approve"); p.add_argument("spec_id"); p.add_argument("--by", required=True)
    p.add_argument("--note", required=True)
    p = sub.add_parser("kill"); p.add_argument("spec_id"); p.add_argument("--by", required=True)
    p.add_argument("--reason", required=True)
    p = sub.add_parser("kill-all"); p.add_argument("--reason", required=True)
    args = ap.parse_args(argv)
    now = int(time.time())

    if args.cmd == "audit":
        bad = policy.package_import_audit()
        _print({"forbidden_imports": bad, "ok": not bad})
        return 1 if bad else 0

    store = _store(args)
    if args.cmd == "status":
        print(report.status_markdown(store, now))
    elif args.cmd == "verify":
        ok, msg = store.verify()
        print(msg)
        return 0 if ok else 1
    elif args.cmd == "graveyard":
        print(graveyard.render_markdown(store))
    elif args.cmd == "report":
        for p in report.write_reports(store, now):
            print(p)
    elif args.cmd == "kill-all":
        print(_factory_less_kill(store, args.reason))
    else:
        fac = _factory(args, store)
        if args.cmd == "intake":
            r = fac.register(args.spec if not args.spec.endswith(".json") else Path(args.spec), now=now)
            _print({"ok": r.ok, "spec_id": r.spec_id, "problems": r.problems, "warnings": r.warnings})
            return 0 if r.ok else 1
        if args.cmd == "admit":
            out = fac.admit(args.spec_id, now=now)
            _print(out)
            return 0 if out["admitted"] else 1
        if args.cmd == "run":
            outs = [fac.cycle(args.spec_id, now=now)] if args.spec_id else fac.cycle_all(now=now)
            _print(outs)
        elif args.cmd == "handoff":
            print(fac.handoff(args.spec_id, now=now))
        elif args.cmd == "approve":
            _print(fac.approve(args.spec_id, args.by, args.note, now=now))
        elif args.cmd == "kill":
            fac.kill(args.spec_id, args.reason, args.by, now=now)
            print("killed")
    return 0


def _factory_less_kill(store: FactoryStore, reason: str) -> Path:
    store.kill_file.write_text(reason + "\n")
    return store.kill_file


if __name__ == "__main__":
    sys.exit(main())
