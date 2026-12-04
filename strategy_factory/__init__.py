"""V3 strategy factory: the operating pipeline on top of the finance-research lab.

Deterministic, no network, no broker, no language model. Reads specs that the lab
pre-registered, shadows them on closed bars, counts every test, keeps a graveyard,
and writes hand-off files for V1 or V2. It never changes a live setting.
"""
from __future__ import annotations

__version__ = "0.1.0"
