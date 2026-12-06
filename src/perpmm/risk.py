"""Pre-trade risk checks and the kill switch.

Every quote set passes through :meth:`RiskManager.check` before it can
reach the exchange.  Checks run cheapest-and-most-severe first:

1. kill switch engaged (file present or programmatically engaged),
2. stale book,
3. market spread too wide,
4. daily loss limit reached,
5. order notional above the cap,
6. a fill would breach the position limit.

A blocked decision carries a machine-readable ``reason`` and a
``cancel_all`` flag telling the engine to pull resting orders.  The
kill switch is deliberately boring: ``touch`` a file (or call
:meth:`RiskManager.engage`) and quoting halts; remove the file (or
call :meth:`RiskManager.release`) to resume.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

from .book import OrderBook
from .config import Config
from .strategy import QuoteSet

REASON_OK = "ok"
REASON_KILL_SWITCH = "kill_switch"
REASON_STALE_BOOK = "stale_book"
REASON_WIDE_SPREAD = "wide_spread"
REASON_DAILY_LOSS = "daily_loss_limit"
REASON_NOTIONAL = "order_notional_exceeded"
REASON_POSITION = "position_limit"
REASON_INVALID_BOOK = "invalid_book"

_EPS = 1e-9


@dataclass(frozen=True)
class RiskDecision:
    """Outcome of a risk check."""

    allowed: bool
    reason: str
    cancel_all: bool = False
    detail: str = ""


class RiskManager:
    """Stateful risk gate: limits come from config, kill switch from disk."""

    def __init__(self, config: Config):
        self._config = config
        self._engaged = False

    # -- kill switch ------------------------------------------------------

    def engage(self) -> None:
        """Engage the kill switch programmatically and on disk."""
        self._engaged = True
        path = self._config.kill_switch_path
        path.parent.mkdir(parents=True, exist_ok=True)
        path.touch(exist_ok=True)

    def release(self) -> None:
        """Release the kill switch (clears the flag and removes the file)."""
        self._engaged = False
        path = self._config.kill_switch_path
        try:
            path.unlink()
        except FileNotFoundError:
            pass

    def is_engaged(self) -> bool:
        """True when engaged programmatically or the switch file exists."""
        return self._engaged or self._config.kill_switch_path.exists()

    # -- checks -----------------------------------------------------------

    def check(
        self,
        quotes: Optional[QuoteSet],
        book: OrderBook,
        position: float,
        daily_pnl: float,
        now_ms: Optional[int] = None,
    ) -> RiskDecision:
        """Decide whether ``quotes`` may be placed against ``book``.

        Args:
            quotes: Candidate quotes (``None`` is treated as "no quote"
                and blocked with ``invalid_book`` semantics via the
                book checks below).
            book: The book the quotes were derived from.
            position: Current signed position.
            daily_pnl: Session/day PnL; negative means a loss.
            now_ms: Current time in epoch ms (injectable for tests).
        """
        cfg = self._config

        if self.is_engaged():
            return RiskDecision(
                allowed=False,
                reason=REASON_KILL_SWITCH,
                cancel_all=True,
                detail=f"kill switch file present: {cfg.kill_switch_file}",
            )

        if not book.is_usable():
            return RiskDecision(
                allowed=False,
                reason=REASON_INVALID_BOOK,
                cancel_all=True,
                detail="book is empty or crossed",
            )

        age = book.age_ms(now_ms)
        if age > cfg.stale_book_ms:
            return RiskDecision(
                allowed=False,
                reason=REASON_STALE_BOOK,
                cancel_all=True,
                detail=f"book age {age}ms exceeds limit {cfg.stale_book_ms}ms",
            )

        spread = book.spread_bps()
        if spread is not None and spread > cfg.max_spread_bps:
            return RiskDecision(
                allowed=False,
                reason=REASON_WIDE_SPREAD,
                cancel_all=True,
                detail=f"spread {spread:.2f}bps exceeds limit {cfg.max_spread_bps}bps",
            )

        if daily_pnl < -cfg.max_daily_loss:
            return RiskDecision(
                allowed=False,
                reason=REASON_DAILY_LOSS,
                cancel_all=True,
                detail=f"daily pnl {daily_pnl:.2f} beyond loss limit {-cfg.max_daily_loss:.2f}",
            )

        if quotes is None:
            return RiskDecision(
                allowed=False,
                reason=REASON_INVALID_BOOK,
                cancel_all=True,
                detail="strategy produced no quotes",
            )

        for side, price, qty in (
            ("BUY", quotes.bid_price, quotes.bid_qty),
            ("SELL", quotes.ask_price, quotes.ask_qty),
        ):
            if qty > 0 and price * qty > cfg.max_order_notional + _EPS:
                return RiskDecision(
                    allowed=False,
                    reason=REASON_NOTIONAL,
                    cancel_all=False,
                    detail=(
                        f"{side} notional {price * qty:.2f} exceeds "
                        f"limit {cfg.max_order_notional:.2f}"
                    ),
                )

        if position + quotes.bid_qty > cfg.max_position + _EPS:
            return RiskDecision(
                allowed=False,
                reason=REASON_POSITION,
                cancel_all=False,
                detail=(
                    f"buy fill would take position to {position + quotes.bid_qty:.6f}, "
                    f"limit {cfg.max_position}"
                ),
            )
        if position - quotes.ask_qty < -cfg.max_position - _EPS:
            return RiskDecision(
                allowed=False,
                reason=REASON_POSITION,
                cancel_all=False,
                detail=(
                    f"sell fill would take position to {position - quotes.ask_qty:.6f}, "
                    f"limit {-cfg.max_position}"
                ),
            )

        return RiskDecision(allowed=True, reason=REASON_OK)
