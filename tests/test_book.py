import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from perpmm.book import OrderBook

TS = 1_700_000_000_000


def make_book() -> OrderBook:
    return OrderBook.from_levels(
        "BTCUSDT",
        bids=[(100.0, 2.0), (99.0, 1.0)],
        asks=[(101.0, 1.0), (102.0, 3.0)],
        timestamp_ms=TS,
    )


class TestBookMath(unittest.TestCase):
    def test_mid_and_spread(self):
        book = make_book()
        self.assertEqual(book.best_bid(), 100.0)
        self.assertEqual(book.best_ask(), 101.0)
        self.assertAlmostEqual(book.mid(), 100.5)
        self.assertAlmostEqual(book.spread_bps(), 1.0 / 100.5 * 10_000)

    def test_depth_imbalance(self):
        book = make_book()
        self.assertAlmostEqual(book.depth_imbalance(1), (2.0 - 1.0) / 3.0)
        self.assertAlmostEqual(book.depth_imbalance(2), (3.0 - 4.0) / 7.0)
        with self.assertRaises(ValueError):
            book.depth_imbalance(0)

    def test_vwap(self):
        book = make_book()
        self.assertAlmostEqual(book.vwap("ask", 2.0), 101.5)
        self.assertAlmostEqual(book.vwap("bid", 2.0), 100.0)
        self.assertAlmostEqual(book.vwap("buy", 1.0), 101.0)
        self.assertAlmostEqual(book.vwap("sell", 3.0), (200.0 + 99.0) / 3.0)
        self.assertIsNone(book.vwap("ask", 10.0))
        with self.assertRaises(ValueError):
            book.vwap("ask", 0)
        with self.assertRaises(ValueError):
            book.vwap("middle", 1.0)

    def test_empty_and_crossed_books(self):
        empty = OrderBook.from_levels("BTCUSDT", [], [], timestamp_ms=TS)
        self.assertIsNone(empty.mid())
        self.assertIsNone(empty.spread_bps())
        self.assertFalse(empty.is_usable())
        crossed = OrderBook.from_levels(
            "BTCUSDT", [(101.0, 1.0)], [(100.0, 1.0)], timestamp_ms=TS
        )
        self.assertTrue(crossed.is_crossed())
        self.assertFalse(crossed.is_usable())

    def test_age_and_staleness(self):
        book = make_book()
        self.assertEqual(book.age_ms(TS + 1500), 1500)
        self.assertTrue(book.is_stale(1000, TS + 1500))
        self.assertFalse(book.is_stale(2000, TS + 1500))


class TestFromApiPayload(unittest.TestCase):
    def test_parses_and_sorts_fapi_payload(self):
        payload = {
            "lastUpdateId": 987654,
            "E": TS,
            "bids": [["99.0", "1.0"], ["100.0", "2.0"], ["98.0", "0"]],
            "asks": [["102.0", "3.0"], ["101.0", "1.0"]],
        }
        book = OrderBook.from_api_payload("BTCUSDT", payload)
        self.assertEqual(book.bids, ((100.0, 2.0), (99.0, 1.0)))
        self.assertEqual(book.asks, ((101.0, 1.0), (102.0, 3.0)))
        self.assertEqual(book.timestamp_ms, TS)
        self.assertEqual(book.last_update_id, 987654)

    def test_rejects_non_dict_payload(self):
        with self.assertRaises(ValueError):
            OrderBook.from_api_payload("BTCUSDT", ["not", "a", "dict"])


if __name__ == "__main__":
    unittest.main()
