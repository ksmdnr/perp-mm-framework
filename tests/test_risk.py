import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from perpmm.book import OrderBook
from perpmm.config import Config
from perpmm.risk import RiskManager
from perpmm.strategy import InventorySkewStrategy, QuoteSet

TS = 1_700_000_000_000


def tight_book(timestamp_ms=TS) -> OrderBook:
    return OrderBook.from_levels(
        "BTCUSDT",
        bids=[(100.0, 5.0)],
        asks=[(100.5, 5.0)],
        timestamp_ms=timestamp_ms,
    )


class TestRiskManager(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        kill_file = str(Path(self._tmp.name) / "KILL")
        self.config = Config(kill_switch_file=kill_file)
        self.risk = RiskManager(self.config)
        self.strategy = InventorySkewStrategy(self.config)
        self.book = tight_book()
        self.quotes = self.strategy.quote(self.book, 0.0)

    def tearDown(self):
        self._tmp.cleanup()

    def test_healthy_quotes_are_allowed(self):
        decision = self.risk.check(self.quotes, self.book, 0.0, 0.0, now_ms=TS + 100)
        self.assertTrue(decision.allowed)
        self.assertEqual(decision.reason, "ok")

    def test_stale_book_blocks(self):
        decision = self.risk.check(
            self.quotes, self.book, 0.0, 0.0, now_ms=TS + self.config.stale_book_ms + 1
        )
        self.assertFalse(decision.allowed)
        self.assertEqual(decision.reason, "stale_book")
        self.assertTrue(decision.cancel_all)

    def test_wide_spread_blocks(self):
        wide = OrderBook.from_levels(
            "BTCUSDT",
            bids=[(100.0, 5.0)],
            asks=[(102.0, 5.0)],
            timestamp_ms=TS,
        )
        self.assertGreater(wide.spread_bps(), self.config.max_spread_bps)
        quotes = self.strategy.quote(wide, 0.0)
        decision = self.risk.check(quotes, wide, 0.0, 0.0, now_ms=TS + 100)
        self.assertFalse(decision.allowed)
        self.assertEqual(decision.reason, "wide_spread")

    def test_position_limit_blocks(self):
        oversized = QuoteSet(
            bid_price=100.0,
            bid_qty=0.5,
            ask_price=101.0,
            ask_qty=0.1,
            fair_price=100.5,
        )
        decision = self.risk.check(oversized, self.book, 0.8, 0.0, now_ms=TS + 100)
        self.assertFalse(decision.allowed)
        self.assertEqual(decision.reason, "position_limit")
        # Symmetric short side.
        oversized_short = QuoteSet(
            bid_price=100.0,
            bid_qty=0.1,
            ask_price=101.0,
            ask_qty=0.5,
            fair_price=100.5,
        )
        decision = self.risk.check(
            oversized_short, self.book, -0.8, 0.0, now_ms=TS + 100
        )
        self.assertFalse(decision.allowed)
        self.assertEqual(decision.reason, "position_limit")

    def test_order_notional_blocks(self):
        config = Config(
            kill_switch_file=self.config.kill_switch_file,
            max_order_notional=5.0,
        )
        risk = RiskManager(config)
        decision = risk.check(self.quotes, self.book, 0.0, 0.0, now_ms=TS + 100)
        self.assertFalse(decision.allowed)
        self.assertEqual(decision.reason, "order_notional_exceeded")

    def test_daily_loss_blocks(self):
        decision = self.risk.check(
            self.quotes,
            self.book,
            0.0,
            -(self.config.max_daily_loss + 1.0),
            now_ms=TS + 100,
        )
        self.assertFalse(decision.allowed)
        self.assertEqual(decision.reason, "daily_loss_limit")
        self.assertTrue(decision.cancel_all)

    def test_kill_switch_file_blocks_and_signals_cancel_all(self):
        self.assertFalse(self.risk.is_engaged())
        Path(self.config.kill_switch_file).touch()
        self.assertTrue(self.risk.is_engaged())
        decision = self.risk.check(self.quotes, self.book, 0.0, 0.0, now_ms=TS + 100)
        self.assertFalse(decision.allowed)
        self.assertEqual(decision.reason, "kill_switch")
        self.assertTrue(decision.cancel_all)

    def test_programmatic_engage_and_release(self):
        self.risk.engage()
        self.assertTrue(self.risk.is_engaged())
        self.assertTrue(Path(self.config.kill_switch_file).exists())
        self.risk.release()
        self.assertFalse(self.risk.is_engaged())
        self.assertFalse(Path(self.config.kill_switch_file).exists())
        decision = self.risk.check(self.quotes, self.book, 0.0, 0.0, now_ms=TS + 100)
        self.assertTrue(decision.allowed)


if __name__ == "__main__":
    unittest.main()
