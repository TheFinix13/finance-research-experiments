"""Cross-check the engine's trades on the real demo data with vectorbt and the reference scan."""
import sys
from pathlib import Path
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from h2026 import CostModel, get_spec, load_bars, run_engine
from h2026.crosscheck import reference_exit_compare, vectorbt_pnl_compare
from h2026.strategies import Breakout

CACHE = Path("/Users/the1finix/Documents/GitHub/multi-pair-trading-agent/data/parquet")
costs = CostModel()
print("Engine trades versus (a) vectorbt P&L at the same fills, (b) a numpy reference of the stop/target rules")
print("Breakout(20) / H4 Breakout(120), risk 100 USD, placeholder costs, data before 2025-01-01\n")
for tf, lb in (("D1", 20), ("H4", 120)):
    for sym in ("EURUSD", "GBPUSD", "USDCAD"):
        d = load_bars(CACHE / f"{sym}_{tf}.parquet", sym, tf, clip_sealed=True)
        spec = get_spec(sym)
        r = run_engine(d, Breakout(lb, 10 if tf == "D1" else 60), spec, costs, risk_usd=100.0)
        v = vectorbt_pnl_compare(d, r.trades, spec)
        x = reference_exit_compare(d, r.trades, spec, costs)
        print(f"{sym} {tf}: trades {len(r.trades)}")
        print(f"   vectorbt: {v['n_trades']} compared ({v['n_same_bar_excluded']} same-bar excluded), "
              f"max abs diff {v['max_abs_diff_usd']:.2e} USD, engine total {v['total_engine_usd']:.2f}, "
              f"vectorbt total {v['total_vectorbt_usd']:.2f}, ok={v['ok']}")
        print(f"   reference scan: {x['level_exits_checked']} stop/target exits and "
              f"{x['strategy_exits_checked']} strategy exits checked, mismatches {x['mismatches']}, ok={x['ok']}")
