"""Rule registry: the deterministic code a spec points at, frozen by hash.

A rule is a builder ``params -> (BarData -> h2026 Strategy)``. The registry stores a hash of
the builder's syntax tree (comments and layout do not change it) together with the source of
any listed dependency classes. A spec carries that hash. If the code is edited after
registration, the runner refuses to run it and the idea has to be registered again.

Limit: helpers called from inside a rule but not listed in ``deps`` are not in the hash.
Keep rules self-contained, or list the helpers.
"""
from __future__ import annotations

import ast
import inspect
import textwrap
from dataclasses import dataclass
from typing import Callable

import numpy as np

from . import _harness  # noqa: F401
from h2026.data import BarData
from h2026.engine import Bar, Context, Order, Strategy
from h2026.strategies import Breakout

from .canon import sha256_text

RuleBuilder = Callable[[dict], Callable[[BarData], Strategy]]


class RuleError(KeyError):
    pass


def _tree_text(obj) -> str:
    src = textwrap.dedent(inspect.getsource(obj))
    return ast.dump(ast.parse(src), include_attributes=False)


@dataclass(frozen=True)
class RegisteredRule:
    rule_id: str
    build: RuleBuilder
    code_sha256: str


RULES: dict[str, RegisteredRule] = {}


def register_rule(rule_id: str, deps: tuple = ()):
    def deco(builder: RuleBuilder) -> RuleBuilder:
        text = "|".join([rule_id, _tree_text(builder)] + [_tree_text(d) for d in deps])
        RULES[rule_id] = RegisteredRule(rule_id, builder, sha256_text(text))
        return builder
    return deco


def get_rule(rule_id: str) -> RegisteredRule:
    try:
        return RULES[rule_id]
    except KeyError:
        raise RuleError(f"rule {rule_id!r} is not registered in this process") from None


def rule_hash(rule_id: str) -> str:
    return get_rule(rule_id).code_sha256


def strategy_factory(spec) -> Callable[[BarData], Strategy]:
    """The harness ``StrategyFactory`` for a spec. Refuses a rule whose code hash has moved."""
    rule = get_rule(spec.rule_id)
    if rule.code_sha256 != spec.rule_code_sha256:
        raise RuleError(f"rule {spec.rule_id!r} code hash {rule.code_sha256[:12]} differs from the "
                        f"hash frozen in {spec.spec_id} ({spec.rule_code_sha256[:12]}): the rule was "
                        "edited after registration, register it again as a new spec")
    return rule.build(dict(spec.rule_params))


# --------------------------------------------------------------------------- built-in rules
@register_rule("h2026_breakout", deps=(Breakout,))
def _build_breakout(params: dict):
    return lambda data: Breakout(**params)


class ClockWindow(Strategy):
    """Hold ``side`` from the open at ``entry_hour`` UTC to the open at ``exit_hour`` UTC, on
    weekdays. Stop is ``stop_atr_mult`` x ATR(``atr_n``) at the decision bar. Uses closed bars
    only; the hour of the NEXT open comes from the clock, not from future prices."""
    strategy_id = "clock_window"

    def __init__(self, side: int = -1, entry_hour: int = 7, exit_hour: int = 16,
                 stop_atr_mult: float = 3.0, atr_n: int = 14, tf_seconds: int = 3600):
        super().__init__(side=side, entry_hour=entry_hour, exit_hour=exit_hour,
                         stop_atr_mult=stop_atr_mult, atr_n=atr_n, tf_seconds=tf_seconds)
        self.side, self.eh, self.xh = side, entry_hour, exit_hour
        self.sm, self.an, self.tf = stop_atr_mult, atr_n, tf_seconds

    def on_bar(self, bar: Bar, ctx: Context):
        nxt = bar.time + self.tf
        hour = int((nxt % 86400) // 3600)
        if ctx.position is not None:
            return Order.close("clock_exit") if hour == self.xh else None
        if hour != self.eh:
            return None
        h = ctx.history
        n = len(h)
        if n < self.an + 1:
            return None
        pc = h.close[n - 1 - self.an:n - 1]
        tr = np.maximum(h.high[n - self.an:n], pc) - np.minimum(h.low[n - self.an:n], pc)
        atr = float(tr.mean())
        if atr <= 0:
            return None
        return Order.enter(self.side, self.sm * atr, tag="clock_window")


@register_rule("clock_window", deps=(ClockWindow,))
def _build_clock(params: dict):
    return lambda data: ClockWindow(tf_seconds=data.tf_seconds, **params)
