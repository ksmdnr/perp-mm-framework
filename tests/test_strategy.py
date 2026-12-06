import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from perpmm.book import OrderBook
from perpmm.config import Config
from perpmm.strategy import InventorySkewStrategy

TS = 1_700_000_000_000


def make_book() -> OrderBook:
    return OrderBook.from_levels(
        "BTCUSDT",
        bids=[(100.0, 5.0)],
        asks=[(101.0, 5.0)],
        timestamp_ms=TS,
    )


class TestInventorySkew(unittest.TestCase):
    def setUp(self):
        self.config = Config()
        self.strategy = InventorySkewStrategy(self.config)
        self.book = make_book()

    def test_long_inventory_shades_both_quotes_down(self):
        flat = self.strategy.quote(self.book, 0.0)
        long = self.strategy.quote(self.book, 0.8)
        self.assertIsNotNone(flat)
        self.assertIsNotNone(long)
        self.assertLess(long.fair_price, flat.fair_price)
        self.assertLess(long.bid_price, flat.bid_price)
        self.assertLess(long.ask_price, flat.ask_price)

    def test_short_inventory_shades_both_quotes_up(self):
        flat = self.strategy.quote(self.book, 0.0)
        short = self.strategy.quote(self.book, -0.8)
        self.assertGreater(short.bid_price, flat.bid_price)
        self.assertGreater(short.ask_price, flat.ask_price)

    def test_bid_size_tapers_when_long_near_limit(self):
        flat = self.strategy.quote(self.book, 0.0)
        near_limit = self.strategy.quote(self.book, 0.9)
        self.assertLess(near_limit.bid_qty, flat.bid_qty)
        # The reducing side (ask) keeps full size while long.
        self.assertEqual(near_limit.ask_qty, flat.ask_qty)
        at_limit = self.strategy.quote(self.book, 1.0)
        self.assertEqual(at_limit.bid_qty, 0.0)
        self.assertGreater(at_limit.ask_qty, 0.0)

    def test_ask_size_tapers_when_short_near_limit(self):
        flat = self.strategy.quote(self.book, 0.0)
        near_limit = self.strategy.quote(self.book, -0.9)
        self.assertLess(near_limit.ask_qty, flat.ask_qty)
        self.assertEqual(near_limit.bid_qty, flat.bid_qty)
        at_limit = self.strategy.quote(self.book, -1.0)
        self.assertEqual(at_limit.ask_qty, 0.0)

    def test_quotes_never_breach_position_limit(self):
        for position in (-1.0, -0.95, -0.5, 0.0, 0.5, 0.95, 1.0):
            quotes = self.strategy.quote(self.book, position)
            self.assertLessEqual(position + quotes.bid_qty, self.config.max_position + 1e-9)
            self.assertGreaterEqual(position - quotes.ask_qty, -self.config.max_position - 1e-9)

    def test_prices_and_quantities_are_rounded(self):
        quotes = self.strategy.quote(self.book, 0.3)
        tick = self.config.tick_size
        step = self.config.step_size
        self.assertAlmostEqual(quotes.bid_price / tick, round(quotes.bid_price / tick), places=6)
        self.assertAlmostEqual(quotes.ask_price / tick, round(quotes.ask_price / tick), places=6)
        self.assertAlmostEqual(quotes.bid_qty / step, round(quotes.bid_qty / step), places=6)
        self.assertLess(quotes.bid_price, quotes.ask_price)

    def test_unusable_book_returns_none(self):
        empty = OrderBook.from_levels("BTCUSDT", [], [(101.0, 1.0)], timestamp_ms=TS)
        self.assertIsNone(self.strategy.quote(empty, 0.0))
        crossed = OrderBook.from_levels(
            "BTCUSDT", [(102.0, 1.0)], [(101.0, 1.0)], timestamp_ms=TS
        )
        self.assertIsNone(self.strategy.quote(crossed, 0.0))


if __name__ == "__main__":
    unittest.main()
