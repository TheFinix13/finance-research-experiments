"""harness2026: the shared research harness. Demo and research only; no broker code."""
from .causality import CausalityError, GateResult, prefix_parity, require_causal
from .costs import CostModel
from .data import (BarData, BurntSpanError, FeedMismatchError, SealAlreadyOpened, SealConfig,
                   SealedSpanError, TrustConfig, UntrustedDataError, concat_bars, load_bars)
from .engine import Bar, Context, Order, Strategy, Trade, run_engine
from .instruments import (DEFAULT_SPECS, InstrumentSpec, LotBelowMinimum, get_spec,
                          lots_for_risk)
from .ledger import Ledger
from .pipeline import run_study
from .report import Report

__all__ = [n for n in dir() if not n.startswith("_")]
