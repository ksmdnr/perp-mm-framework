"""Inventory-skew quoting strategy.

The strategy quotes symmetrically around a *fair* price that is shaded
away from accumulating inventory::

    fair = mid * (1 - skew_coeff * position / max_position)
    bid  = fair * (1 - half_spread)
    ask  = fair * (1 + half_spread)

Holding a long position (``position > 0``) pulls both quotes down: the
ask becomes more attractive to buyers (helping us sell) and the bid
less attractive to sellers (slowing further accumulation).  A short
position shades quotes up symmetrically.

Quote sizes also taper on the inventory-increasing side once the
position passes a soft limit, reaching zero at the hard limit, so the
strategy on its own can never quote its way through ``max_position``.
The risk manager independently enforces the same bound.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Optional

from .book import OrderBook
from .config import Config


@dataclass(frozen=True)
class QuoteSet:
    """One two-sided quote.  A zero quantity means "do not quote that side"."""

    bid_price: float
    bid_qty: float
    ask_price: float
    ask_qty: float
    fair_price: float


def _round_down(value: float, increment: float) -> float:
    return math.floor(value / increment + 1e-9) * increment


def _round_up(value: float, increment: float) -> float:
    return math.ceil(value / increment - 1e-9) * increment


class InventorySkewStrategy:
    """Standard inventory-skew market maker.

    Args:
        config: Validated configuration (spread, sizes, limits, ticks).
        skew_coeff: Fair-price shift at full inventory, as a fraction
            of mid.  The default (0.002) shades quotes by 20 bps when
            the position reaches ``max_position``.
        soft_limit_fraction: Fraction of ``max_position`` beyond which
            the inventory-increasing side starts tapering to zero.
    """

    def __init__(
        self,
        config: Config,
        skew_coeff: float = 0.002,
        soft_limit_fraction: float = 0.7,
    ):
        if skew_coeff < 0:
            raise ValueError(f"skew_coeff must be >= 0, got {skew_coeff}")
        if not (0 < soft_limit_fraction < 1):
            raise ValueError(
                f"soft_limit_fraction must be in (0, 1), got {soft_limit_fraction}"
            )
        self._config = config
        self._skew_coeff = skew_coeff
        self._soft_limit_fraction = soft_limit_fraction

    @property
    def skew_coeff(self) -> float:
        return self._skew_coeff

    def fair_price(self, mid: float, position: float) -> float:
        """Inventory-shaded fair price for a given mid and position."""
        inventory_ratio = position / self._config.max_position
        inventory_ratio = max(-1.0, min(1.0, inventory_ratio))
        return mid * (1.0 - self._skew_coeff * inventory_ratio)

    def _side_qty(self, position: float, side: str) -> float:
        """Quote quantity for one side given the current position.

        The side that would grow |position| tapers linearly from full
        size at the soft limit to zero at the hard limit, and is always
        capped so a fill cannot breach ``max_position``.  The reducing
        side always quotes full size.
        """
        cfg = self._config
        base = cfg.order_size
        soft = self._soft_limit_fraction * cfg.max_position
        if side == "BUY":
            if position <= soft:
                qty = base
            elif position >= cfg.max_position:
                qty = 0.0
            else:
                qty = base * (cfg.max_position - position) / (cfg.max_position - soft)
            qty = min(qty, cfg.max_position - position)
        else:  # SELL
            if position >= -soft:
                qty = base
            elif position <= -cfg.max_position:
                qty = 0.0
            else:
                qty = base * (cfg.max_position + position) / (cfg.max_position - soft)
            qty = min(qty, cfg.max_position + position)
        qty = _round_down(max(qty, 0.0), cfg.step_size)
        # Normalise float dust from the floor division.
        return round(qty, 10)

    def quote(self, book: OrderBook, position: float) -> Optional[QuoteSet]:
        """Produce quotes for ``book`` at ``position``, or ``None``.

        Returns ``None`` when the book is unusable (missing a side or
        crossed); callers should pull quotes in that case rather than
        quote blind.
        """
        if not book.is_usable():
            return None
        mid = book.mid()
        assert mid is not None  # is_usable guarantees a mid
        cfg = self._config
        fair = self.fair_price(mid, position)
        half_spread = cfg.half_spread_bps / 10_000.0
        # Bids round down and asks round up so rounding never tightens
        # the intended spread.
        bid_price = round(_round_down(fair * (1.0 - half_spread), cfg.tick_size), 10)
        ask_price = round(_round_up(fair * (1.0 + half_spread), cfg.tick_size), 10)
        if bid_price <= 0 or ask_price <= bid_price:
            return None
        return QuoteSet(
            bid_price=bid_price,
            bid_qty=self._side_qty(position, "BUY"),
            ask_price=ask_price,
            ask_qty=self._side_qty(position, "SELL"),
            fair_price=fair,
        )
