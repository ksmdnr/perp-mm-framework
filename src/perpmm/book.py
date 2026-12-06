"""Order-book model and analytics.

An :class:`OrderBook` is an immutable snapshot: bids sorted by price
descending, asks ascending, each level a ``(price, quantity)`` pair.
All analytics are pure functions of the snapshot, which keeps them
trivial to unit-test against hand-computed values.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Iterable, List, Optional, Sequence, Tuple

PriceLevel = Tuple[float, float]


def _clean_levels(levels: Iterable[Sequence], *, reverse: bool) -> List[PriceLevel]:
    """Parse raw levels into sorted ``(price, qty)`` floats, dropping empties."""
    parsed: List[PriceLevel] = []
    for level in levels:
        price = float(level[0])
        qty = float(level[1])
        if price > 0 and qty > 0:
            parsed.append((price, qty))
    parsed.sort(key=lambda item: item[0], reverse=reverse)
    return parsed


@dataclass(frozen=True)
class OrderBook:
    """A single order-book snapshot for one symbol.

    Attributes:
        symbol: Market symbol, e.g. ``"BTCUSDT"``.
        bids: Bid levels ``(price, qty)``, best (highest) first.
        asks: Ask levels ``(price, qty)``, best (lowest) first.
        timestamp_ms: Snapshot time in epoch milliseconds.
        last_update_id: Exchange update id when available, else ``None``.
    """

    symbol: str
    bids: Tuple[PriceLevel, ...] = ()
    asks: Tuple[PriceLevel, ...] = ()
    timestamp_ms: int = field(default_factory=lambda: int(time.time() * 1000))
    last_update_id: Optional[int] = None

    # -- construction -----------------------------------------------------

    @classmethod
    def from_levels(
        cls,
        symbol: str,
        bids: Iterable[Sequence],
        asks: Iterable[Sequence],
        timestamp_ms: Optional[int] = None,
    ) -> "OrderBook":
        """Build a book from raw level sequences, sorting and cleaning them."""
        return cls(
            symbol=symbol,
            bids=tuple(_clean_levels(bids, reverse=True)),
            asks=tuple(_clean_levels(asks, reverse=False)),
            timestamp_ms=int(time.time() * 1000) if timestamp_ms is None else timestamp_ms,
        )

    @classmethod
    def from_api_payload(
        cls,
        symbol: str,
        payload: dict,
        timestamp_ms: Optional[int] = None,
    ) -> "OrderBook":
        """Parse a Binance-FAPI-style depth payload.

        Expected shape::

            {"lastUpdateId": 123, "E": 1700000000000,
             "bids": [["100.0", "1.5"], ...],
             "asks": [["100.5", "2.0"], ...]}

        The event time is taken from ``E`` (falling back to ``T``) when
        ``timestamp_ms`` is not given explicitly.
        """
        if not isinstance(payload, dict):
            raise ValueError(f"depth payload must be a dict, got {type(payload).__name__}")
        raw_bids = payload.get("bids", payload.get("b", []))
        raw_asks = payload.get("asks", payload.get("a", []))
        ts = timestamp_ms
        if ts is None:
            for key in ("E", "T", "timestamp", "time"):
                if payload.get(key) is not None:
                    ts = int(payload[key])
                    break
        update_id = payload.get("lastUpdateId", payload.get("u"))
        return cls(
            symbol=symbol,
            bids=tuple(_clean_levels(raw_bids, reverse=True)),
            asks=tuple(_clean_levels(raw_asks, reverse=False)),
            timestamp_ms=int(time.time() * 1000) if ts is None else int(ts),
            last_update_id=None if update_id is None else int(update_id),
        )

    # -- top of book ------------------------------------------------------

    def best_bid(self) -> Optional[float]:
        """Highest bid price, or ``None`` when the bid side is empty."""
        return self.bids[0][0] if self.bids else None

    def best_ask(self) -> Optional[float]:
        """Lowest ask price, or ``None`` when the ask side is empty."""
        return self.asks[0][0] if self.asks else None

    def mid(self) -> Optional[float]:
        """Mid price ``(best_bid + best_ask) / 2``, or ``None`` if either side is empty."""
        bid, ask = self.best_bid(), self.best_ask()
        if bid is None or ask is None:
            return None
        return (bid + ask) / 2.0

    def spread_bps(self) -> Optional[float]:
        """Top-of-book spread in basis points relative to mid, or ``None``."""
        bid, ask, mid = self.best_bid(), self.best_ask(), self.mid()
        if bid is None or ask is None or mid is None or mid <= 0:
            return None
        return (ask - bid) / mid * 10_000.0

    def is_crossed(self) -> bool:
        """True when best bid >= best ask (a malformed or crossed book)."""
        bid, ask = self.best_bid(), self.best_ask()
        return bid is not None and ask is not None and bid >= ask

    def is_usable(self) -> bool:
        """True when both sides exist and the book is not crossed."""
        return self.mid() is not None and not self.is_crossed()

    # -- depth analytics --------------------------------------------------

    def depth_imbalance(self, levels: int = 5) -> float:
        """Order-book imbalance over the top ``levels`` levels.

        Returns ``(bid_qty - ask_qty) / (bid_qty + ask_qty)`` in
        ``[-1, 1]``: positive means bid-heavy, negative ask-heavy.
        Returns ``0.0`` when both sides are empty.
        """
        if levels <= 0:
            raise ValueError(f"levels must be > 0, got {levels}")
        bid_qty = sum(qty for _, qty in self.bids[:levels])
        ask_qty = sum(qty for _, qty in self.asks[:levels])
        total = bid_qty + ask_qty
        if total <= 0:
            return 0.0
        return (bid_qty - ask_qty) / total

    def vwap(self, side: str, qty: float) -> Optional[float]:
        """Volume-weighted average price to trade ``qty`` against ``side``.

        ``side="ask"`` walks the ask side (the cost of buying ``qty``);
        ``side="bid"`` walks the bid side (the proceeds of selling
        ``qty``).  ``"buy"``/``"sell"`` are accepted as aliases.
        Returns ``None`` when the visible depth cannot fill ``qty``.
        """
        if qty <= 0:
            raise ValueError(f"qty must be > 0, got {qty}")
        normalized = side.lower()
        if normalized in ("ask", "buy"):
            levels = self.asks
        elif normalized in ("bid", "sell"):
            levels = self.bids
        else:
            raise ValueError(f"side must be 'bid'/'ask' (or 'sell'/'buy'), got {side!r}")
        remaining = qty
        notional = 0.0
        for price, level_qty in levels:
            take = min(level_qty, remaining)
            notional += price * take
            remaining -= take
            if remaining <= 1e-12:
                return notional / qty
        return None

    # -- freshness --------------------------------------------------------

    def age_ms(self, now_ms: Optional[int] = None) -> int:
        """Age of the snapshot in milliseconds relative to ``now_ms``."""
        now = int(time.time() * 1000) if now_ms is None else now_ms
        return now - self.timestamp_ms

    def is_stale(self, max_age_ms: int, now_ms: Optional[int] = None) -> bool:
        """True when the snapshot is older than ``max_age_ms``."""
        return self.age_ms(now_ms) > max_age_ms
