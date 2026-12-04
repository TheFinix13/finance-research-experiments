"""Instrument specification: everything the engine needs to price one CFD.

All default specs in ``DEFAULT_SPECS`` are PLACEHOLDERS written from public
descriptions (Exness help pages read on 19 Nov 2026 give contract size 100,000
for forex majors, 100 shares for stock CFDs and so on). They are not measured.
Replace them from the MT5 ``symbol_info`` of the demo account (read-only) and
set ``source`` to ``"mt5_symbol_info:<date>"``. Reports print the source.

Price units: every price distance in the harness is in *price units* (for
EURUSD 0.0001 is one pip). Conversion to account currency (USD) goes through
``value_per_price_unit``.

Conversion modes (how one price unit of profit per lot becomes USD):
  usd_quote  quote currency is USD (EURUSD, XAUUSD, US500, BTCUSD): contract_size
  usd_base   base currency is USD (USDCAD, USDJPY, USDCHF): contract_size / price
  fixed      anything else: tick_value_per_lot / tick_size, a stated constant
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field, replace
from decimal import Decimal, ROUND_FLOOR

WEEK = 7 * 86400
MINUTE = 60


def _week_start(ts: float) -> float:
    """Epoch seconds of the Monday 00:00 UTC that starts the week of ``ts``.

    1970-01-01 was a Thursday, so Monday is 3 days earlier than Thursday."""
    return ts - ((ts + 3 * 86400) % WEEK)


def weekly_windows(*windows: tuple[int, str, int, str]) -> tuple[tuple[int, int], ...]:
    """Build open windows as (start, end) minutes since Monday 00:00 UTC.

    Each window is (start_weekday, "HH:MM", end_weekday, "HH:MM"); Monday is 0.
    A window that wraps the week end (Sun 22:00 to Fri 22:00) is split."""
    out: list[tuple[int, int]] = []
    for d0, t0, d1, t1 in windows:
        h0, m0 = map(int, t0.split(":"))
        h1, m1 = map(int, t1.split(":"))
        a = d0 * 1440 + h0 * 60 + m0
        b = d1 * 1440 + h1 * 60 + m1
        if b > a:
            out.append((a, b))
        else:  # wraps the end of the week
            out.append((a, 7 * 1440))
            out.append((0, b))
    return tuple(sorted(out))


# Forex and metals: Sunday 22:00 UTC to Friday 22:00 UTC (placeholder; DST ignored).
HOURS_FX = weekly_windows((6, "22:00", 4, "22:00"))
# Crypto CFD: always open (maintenance breaks ignored).
HOURS_24_7 = ((0, 7 * 1440),)
# Index CFD placeholder: Monday 01:00 to Friday 21:00 UTC.
HOURS_INDEX = weekly_windows((0, "01:00", 4, "21:00"))
# US stock CFD placeholder: Monday to Friday 14:30 to 21:00 UTC, one window per day.
HOURS_US_STOCK = weekly_windows(*[(d, "14:30", d, "21:00") for d in range(5)])


class LotBelowMinimum(Exception):
    """The minimum tradable lot already risks more than the budget."""


@dataclass(frozen=True)
class InstrumentSpec:
    symbol: str
    asset_class: str                 # forex | metal | index | crypto | stock | energy
    pip_size: float                  # price move called one pip (or point)
    tick_size: float
    tick_value_per_lot: float        # USD per tick per 1.0 lot (used by 'fixed' mode, nominal otherwise)
    contract_size: float
    lot_min: float
    lot_step: float
    lot_max: float = 100.0
    conversion: str = "usd_quote"    # usd_quote | usd_base | fixed
    # Typical spread in pips: used only to build the default cost table.
    typical_spread_pips: float = 1.0
    # Slippage in pips on market entries and stop exits (one way).
    slippage_pips: float = 0.2
    # Swap in USD per lot per night held. Positive = credit, negative = charge.
    swap_long_per_lot_night: float = 0.0
    swap_short_per_lot_night: float = 0.0
    # Weekday (Mon=0) on which the swap is charged three times; None = never.
    swap_triple_weekday: int | None = 2
    # Rollover instant, minutes after 00:00 UTC (22:00 UTC = 1320).
    rollover_minute_utc: int = 1320
    commission_per_lot_per_side: float = 0.0
    hours: tuple[tuple[int, int], ...] = HOURS_FX
    source: str = "placeholder"

    # ---------------------------------------------------------------- price maths
    def value_per_price_unit(self, price: float) -> float:
        """USD profit per 1.0 lot for a price move of 1.0 (not one pip)."""
        if self.conversion == "usd_quote":
            return self.contract_size
        if self.conversion == "usd_base":
            if price <= 0:
                raise ValueError("price must be positive for usd_base conversion")
            return self.contract_size / price
        if self.conversion == "fixed":
            return self.tick_value_per_lot / self.tick_size
        raise ValueError(f"unknown conversion {self.conversion!r}")

    def pips(self, price_distance: float) -> float:
        return price_distance / self.pip_size

    def price(self, pips: float) -> float:
        return pips * self.pip_size

    def pnl_usd(self, price_move: float, lots: float, ref_price: float) -> float:
        """USD profit for a signed price move (already side-adjusted)."""
        return price_move * lots * self.value_per_price_unit(ref_price)

    # ---------------------------------------------------------------- hours
    def is_open_during(self, t0: float, t1: float) -> bool:
        """True if the market is open for any part of [t0, t1) (epoch seconds)."""
        if t1 <= t0:
            t1 = t0 + 1
        base = _week_start(t0)
        for shift in (-WEEK, 0, WEEK):
            ws = base + shift
            for a, b in self.hours:
                lo, hi = ws + a * MINUTE, ws + b * MINUTE
                if lo < t1 and hi > t0:
                    return True
        return False

    # ---------------------------------------------------------------- swap
    def swap_nights(self, t_entry: float, t_exit: float) -> list[tuple[float, int]]:
        """Rollover instants crossed in (t_entry, t_exit], with the charge multiplier.

        A rollover on ``swap_triple_weekday`` counts three times (it pays for the
        weekend). Instants that fall on a Saturday or Sunday are skipped for
        instruments that have a triple day, because that day already covers them.
        Crypto-style specs (``swap_triple_weekday`` None) charge every calendar night."""
        out: list[tuple[float, int]] = []
        if t_exit <= t_entry:
            return out
        day0 = math.floor(t_entry / 86400) - 1
        day1 = math.floor(t_exit / 86400) + 1
        for d in range(day0, day1 + 1):
            inst = d * 86400 + self.rollover_minute_utc * MINUTE
            if not (t_entry < inst <= t_exit):
                continue
            weekday = int(((inst + 3 * 86400) % WEEK) // 86400)  # Mon=0
            if self.swap_triple_weekday is None:
                out.append((inst, 1))
            elif weekday >= 5:
                continue
            else:
                out.append((inst, 3 if weekday == self.swap_triple_weekday else 1))
        return out

    def swap_usd(self, side: int, lots: float, t_entry: float, t_exit: float) -> float:
        """Signed USD cash flow from swap (negative = cost)."""
        rate = self.swap_long_per_lot_night if side > 0 else self.swap_short_per_lot_night
        mult = sum(m for _, m in self.swap_nights(t_entry, t_exit))
        return rate * lots * mult

    # ---------------------------------------------------------------- sizing
    def round_lots_down(self, raw_lots: float) -> float:
        """Round down to the lot step with decimal arithmetic (no float edge cases)."""
        step = Decimal(str(self.lot_step))
        raw = Decimal(repr(float(raw_lots))) + Decimal("1e-12")  # guard 0.0299999999 style input
        n = (raw / step).to_integral_value(rounding=ROUND_FLOOR)
        return float(n * step)

    def with_(self, **kw) -> "InstrumentSpec":
        return replace(self, **kw)


def lots_for_risk(spec: InstrumentSpec, risk_usd: float, stop_distance: float,
                  price: float) -> float:
    """Lots that lose ``risk_usd`` if the stop (``stop_distance`` in price units) is hit.

    The result is rounded DOWN to the lot step and capped at ``lot_max``.
    Raises ``LotBelowMinimum`` when even ``lot_min`` risks more than the budget
    (no rounding up, ever)."""
    if risk_usd <= 0:
        raise ValueError("risk_usd must be positive")
    if stop_distance <= 0:
        raise ValueError("stop_distance must be positive")
    loss_per_lot = stop_distance * spec.value_per_price_unit(price)
    lots = spec.round_lots_down(risk_usd / loss_per_lot)
    if lots < spec.lot_min - 1e-12:
        min_risk = spec.lot_min * loss_per_lot
        raise LotBelowMinimum(
            f"{spec.symbol}: minimum lot {spec.lot_min} risks {min_risk:.2f} USD "
            f"which exceeds the budget of {risk_usd:.2f} USD")
    return min(lots, spec.round_lots_down(spec.lot_max))


def _fx(symbol, conv="usd_quote", pip=0.0001, spread=0.8, swap_l=-6.0, swap_s=2.0):
    return InstrumentSpec(
        symbol=symbol, asset_class="forex", pip_size=pip, tick_size=pip / 10,
        tick_value_per_lot=(100000 * pip / 10) if conv == "usd_quote" else 1.0,
        contract_size=100000, lot_min=0.01, lot_step=0.01, lot_max=200.0,
        conversion=conv, typical_spread_pips=spread, slippage_pips=0.2,
        swap_long_per_lot_night=swap_l, swap_short_per_lot_night=swap_s)


DEFAULT_SPECS: dict[str, InstrumentSpec] = {
    "EURUSD": _fx("EURUSD", spread=0.8, swap_l=-6.5, swap_s=2.5),
    "GBPUSD": _fx("GBPUSD", spread=1.0, swap_l=-5.0, swap_s=1.0),
    "USDCAD": _fx("USDCAD", conv="usd_base", spread=1.2, swap_l=2.0, swap_s=-6.0),
    "USDJPY": _fx("USDJPY", conv="usd_base", pip=0.01, spread=1.0, swap_l=8.0, swap_s=-12.0),
    "XAUUSD": InstrumentSpec(
        "XAUUSD", "metal", pip_size=0.1, tick_size=0.01, tick_value_per_lot=1.0,
        contract_size=100, lot_min=0.01, lot_step=0.01, lot_max=100.0,
        typical_spread_pips=2.5, slippage_pips=0.5,
        swap_long_per_lot_night=-25.0, swap_short_per_lot_night=8.0),
    "US500": InstrumentSpec(
        "US500", "index", pip_size=0.1, tick_size=0.01, tick_value_per_lot=0.01,
        contract_size=1, lot_min=0.1, lot_step=0.1, lot_max=100.0,
        typical_spread_pips=5.0, slippage_pips=1.0, hours=HOURS_INDEX,
        swap_long_per_lot_night=-1.5, swap_short_per_lot_night=0.3),
    "BTCUSD": InstrumentSpec(
        "BTCUSD", "crypto", pip_size=1.0, tick_size=0.01, tick_value_per_lot=0.01,
        contract_size=1, lot_min=0.01, lot_step=0.01, lot_max=30.0,
        typical_spread_pips=25.0, slippage_pips=10.0, hours=HOURS_24_7,
        swap_triple_weekday=None,
        swap_long_per_lot_night=-30.0, swap_short_per_lot_night=-30.0),
    "AAPL": InstrumentSpec(
        "AAPL", "stock", pip_size=0.01, tick_size=0.01, tick_value_per_lot=1.0,
        contract_size=100, lot_min=0.01, lot_step=0.01, lot_max=100.0,
        typical_spread_pips=8.0, slippage_pips=3.0, hours=HOURS_US_STOCK,
        swap_long_per_lot_night=-0.8, swap_short_per_lot_night=-0.2),
}


def get_spec(symbol: str) -> InstrumentSpec:
    try:
        return DEFAULT_SPECS[symbol]
    except KeyError as e:
        raise KeyError(f"no spec for {symbol}; add one from MT5 symbol_info") from e
