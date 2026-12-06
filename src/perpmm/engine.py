"""Quote engine: book -> strategy -> risk -> order diffing -> placement.

The engine is transport-agnostic: it talks to either
:class:`~perpmm.client.FapiClient` (live/testnet) or
:class:`~perpmm.client.FakeClient` (paper).  Paper mode pairs the fake
client with a :class:`SyntheticFeed` -- a seeded random-walk book --
so a full session runs offline and deterministically: same seed, same
fills, same PnL.

Order management is diff-based.  Each cycle compares the desired
quotes with the orders already resting and only cancels/replaces a
side when its price moved by more than the repricing threshold (one
tick by default) or its quantity changed, which keeps cancel traffic
low on a quiet book.
"""

from __future__ import annotations

import math
import random
import time
import uuid
from dataclasses import dataclass, field
from typing import Dict, List, Optional

from .book import OrderBook
from .client import FakeClient, Fill, Order
from .config import Config
from .risk import RiskManager
from .strategy import InventorySkewStrategy, QuoteSet


class SyntheticFeed:
    """Seeded random-walk order-book generator for paper trading.

    The mid follows a geometric random walk; each snapshot wraps it in
    a symmetric book with a small spread and several depth levels.
    Deterministic for a given seed, which makes paper sessions and
    tests reproducible.

    Args:
        symbol: Symbol stamped on generated books.
        seed: RNG seed.
        start_price: Initial mid price.
        volatility: Per-step standard deviation of log returns.
        spread_bps: Quoted market spread of the synthetic book.
        levels: Depth levels per side.
        tick_size: Price grid for generated levels.
    """

    def __init__(
        self,
        symbol: str = "BTCUSDT",
        seed: int = 42,
        start_price: float = 100.0,
        volatility: float = 0.0008,
        spread_bps: float = 4.0,
        levels: int = 5,
        tick_size: float = 0.1,
    ):
        if start_price <= 0:
            raise ValueError(f"start_price must be > 0, got {start_price}")
        if volatility < 0:
            raise ValueError(f"volatility must be >= 0, got {volatility}")
        self.symbol = symbol
        self._rng = random.Random(seed)
        self._mid = start_price
        self._volatility = volatility
        self._spread_bps = spread_bps
        self._levels = levels
        self._tick = tick_size

    @property
    def mid(self) -> float:
        return self._mid

    def next_book(self, now_ms: int) -> OrderBook:
        """Advance the walk one step and return the new snapshot."""
        shock = self._rng.gauss(0.0, self._volatility)
        self._mid *= math.exp(shock)
        half_spread = self._mid * (self._spread_bps / 2.0) / 10_000.0
        best_bid = self._mid - half_spread
        best_ask = self._mid + half_spread
        level_step = max(self._tick, self._mid * 0.0002)
        bids = []
        asks = []
        for i in range(self._levels):
            bid_price = round(best_bid - i * level_step, 10)
            ask_price = round(best_ask + i * level_step, 10)
            bids.append((bid_price, round(self._rng.uniform(0.5, 2.0), 3)))
            asks.append((ask_price, round(self._rng.uniform(0.5, 2.0), 3)))
        return OrderBook.from_levels(
            self.symbol, bids, asks, timestamp_ms=now_ms
        )


@dataclass
class SessionReport:
    """Summary of a paper (or live) quoting session."""

    steps: int
    fills: int
    final_inventory: float
    pnl: float
    realized_pnl: float
    unrealized_pnl: float
    max_inventory_seen: float
    risk_blocks_by_reason: Dict[str, int] = field(default_factory=dict)
    orders_placed: int = 0
    orders_canceled: int = 0
    final_mid: Optional[float] = None

    def format(self) -> str:
        """Render the report as a compact human-readable block."""
        blocks = (
            ", ".join(
                f"{reason}={count}"
                for reason, count in sorted(self.risk_blocks_by_reason.items())
            )
            or "none"
        )
        mid = f"{self.final_mid:.4f}" if self.final_mid is not None else "n/a"
        lines = [
            "Paper session report",
            f"  steps:              {self.steps}",
            f"  fills:              {self.fills}",
            f"  orders placed:      {self.orders_placed}",
            f"  orders canceled:    {self.orders_canceled}",
            f"  final inventory:    {self.final_inventory:.6f}",
            f"  max |inventory|:    {self.max_inventory_seen:.6f}",
            f"  realized PnL:       {self.realized_pnl:.4f}",
            f"  unrealized PnL:     {self.unrealized_pnl:.4f}",
            f"  total PnL:          {self.pnl:.4f}",
            f"  final mid:          {mid}",
            f"  risk blocks:        {blocks}",
        ]
        return "\n".join(lines)


class Engine:
    """Drives the quote loop against any client with the shared interface.

    Args:
        config: Validated configuration.
        client: ``FapiClient`` or ``FakeClient``.
        strategy: Quoting strategy; defaults to inventory-skew.
        risk: Risk manager; defaults to a fresh :class:`RiskManager`.
        repricing_threshold: Minimum price move (in price units) that
            justifies cancel/replace.  Defaults to one tick.
    """

    def __init__(
        self,
        config: Config,
        client,
        strategy: Optional[InventorySkewStrategy] = None,
        risk: Optional[RiskManager] = None,
        repricing_threshold: Optional[float] = None,
    ):
        self._config = config
        self._client = client
        self._strategy = strategy or InventorySkewStrategy(config)
        self._risk = risk or RiskManager(config)
        self._threshold = (
            config.tick_size if repricing_threshold is None else repricing_threshold
        )
        # Accounting state (mirrors fills; reconciled with client position).
        self._cash = 0.0
        self._inventory = 0.0
        self._avg_cost = 0.0
        self._realized = 0.0
        self._fill_count = 0
        self._max_inventory_seen = 0.0
        self._risk_blocks: Dict[str, int] = {}
        self._orders_placed = 0
        self._orders_canceled = 0
        self._session_tag = uuid.uuid4().hex[:8]

    # -- accounting -------------------------------------------------------

    def _apply_fill(self, fill: Fill) -> None:
        """Update cash, inventory, and realized PnL for one fill."""
        qty = fill.qty
        price = fill.price
        if fill.side == "BUY":
            self._cash -= price * qty
            if self._inventory >= 0:
                total = self._inventory + qty
                self._avg_cost = (
                    (self._avg_cost * self._inventory + price * qty) / total
                )
                self._inventory = total
            else:
                closing = min(qty, -self._inventory)
                self._realized += (self._avg_cost - price) * closing
                self._inventory += qty
                if self._inventory > 0:
                    self._avg_cost = price  # flipped long at the fill price
                elif self._inventory == 0:
                    self._avg_cost = 0.0
                # Partial close: remaining short keeps its cost basis.
        else:  # SELL
            self._cash += price * qty
            if self._inventory <= 0:
                total = self._inventory - qty
                self._avg_cost = (
                    (self._avg_cost * -self._inventory + price * qty) / -total
                )
                self._inventory = total
            else:
                closing = min(qty, self._inventory)
                self._realized += (price - self._avg_cost) * closing
                self._inventory -= qty
                if self._inventory < 0:
                    self._avg_cost = price  # flipped short at the fill price
                elif self._inventory == 0:
                    self._avg_cost = 0.0
                # Partial close: remaining long keeps its cost basis.
        self._fill_count += 1
        self._max_inventory_seen = max(
            self._max_inventory_seen, abs(self._inventory)
        )

    def _drain_fills(self) -> None:
        for fill in self._client.pop_fills():
            self._apply_fill(fill)

    def pnl(self, mid: Optional[float]) -> float:
        """Total PnL marked at ``mid`` (cash + inventory value)."""
        if mid is None:
            return self._cash
        return self._cash + self._inventory * mid

    def unrealized_pnl(self, mid: Optional[float]) -> float:
        if mid is None or self._inventory == 0:
            return 0.0
        return (mid - self._avg_cost) * self._inventory

    # -- quote cycle ------------------------------------------------------

    def _desired_vs_open(
        self, quotes: QuoteSet, open_orders: List[Order]
    ) -> None:
        """Cancel/replace resting orders so they match ``quotes``."""
        cfg = self._config
        existing = {order.side: order for order in open_orders}
        for side, price, qty in (
            ("BUY", quotes.bid_price, quotes.bid_qty),
            ("SELL", quotes.ask_price, quotes.ask_qty),
        ):
            current = existing.get(side)
            if qty <= 0:
                if current is not None:
                    self._client.cancel_order(cfg.symbol, current.order_id)
                    self._orders_canceled += 1
                continue
            if current is None:
                self._place(side, price, qty)
                continue
            price_moved = abs(current.price - price) > self._threshold
            qty_changed = abs(current.qty - qty) > cfg.step_size / 2.0
            if price_moved or qty_changed:
                self._client.cancel_order(cfg.symbol, current.order_id)
                self._orders_canceled += 1
                self._place(side, price, qty)

    def _place(self, side: str, price: float, qty: float) -> None:
        self._client.place_order(
            self._config.symbol,
            side,
            price,
            qty,
            client_order_id=f"perpmm-{self._session_tag}-{side.lower()}-{self._orders_placed}",
        )
        self._orders_placed += 1

    def run_cycle(self, book: OrderBook, now_ms: int) -> None:
        """Run one quote cycle against an already-fetched ``book``."""
        self._drain_fills()
        position = self._client.get_position(self._config.symbol)
        # Keep accounting inventory in sync with the client's truth.
        self._inventory = position
        self._max_inventory_seen = max(self._max_inventory_seen, abs(position))
        quotes = self._strategy.quote(book, position)
        decision = self._risk.check(
            quotes, book, position, self.pnl(book.mid()), now_ms=now_ms
        )
        if not decision.allowed:
            self._risk_blocks[decision.reason] = (
                self._risk_blocks.get(decision.reason, 0) + 1
            )
            if decision.cancel_all:
                open_orders = self._client.get_open_orders(self._config.symbol)
                if open_orders:
                    self._client.cancel_all(self._config.symbol)
                    self._orders_canceled += len(open_orders)
            return
        assert quotes is not None
        open_orders = self._client.get_open_orders(self._config.symbol)
        self._desired_vs_open(quotes, open_orders)
        self._drain_fills()

    def run_once(self, now_ms: Optional[int] = None) -> None:
        """Fetch the book from the client and run one quote cycle."""
        now = int(time.time() * 1000) if now_ms is None else now_ms
        book = self._client.get_book(self._config.symbol)
        self.run_cycle(book, now)

    # -- paper mode -------------------------------------------------------

    def run_paper(self, steps: int, seed: int = 42) -> SessionReport:
        """Run a deterministic offline paper session.

        Requires a :class:`FakeClient`.  Each step advances the
        synthetic feed, lets the fake exchange fill any crossed
        resting orders, then runs a quote cycle on the new book.

        Returns:
            A :class:`SessionReport` with fills, inventory, PnL, and
            risk-block counts.
        """
        if not isinstance(self._client, FakeClient):
            raise TypeError("run_paper requires a FakeClient")
        if steps <= 0:
            raise ValueError(f"steps must be > 0, got {steps}")
        feed = SyntheticFeed(
            symbol=self._config.symbol,
            seed=seed,
            tick_size=self._config.tick_size,
        )
        now_ms = 1_700_000_000_000
        book = feed.next_book(now_ms)
        self._client.set_book(book)
        for _ in range(steps):
            now_ms += 100
            book = feed.next_book(now_ms)
            self._client.update_book(book)
            self._drain_fills()
            self.run_cycle(book, now_ms)
        self._drain_fills()
        mid = book.mid()
        return SessionReport(
            steps=steps,
            fills=self._fill_count,
            final_inventory=self._inventory,
            pnl=self.pnl(mid),
            realized_pnl=self._realized,
            unrealized_pnl=self.unrealized_pnl(mid),
            max_inventory_seen=self._max_inventory_seen,
            risk_blocks_by_reason=dict(self._risk_blocks),
            orders_placed=self._orders_placed,
            orders_canceled=self._orders_canceled,
            final_mid=mid,
        )
