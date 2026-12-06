import math
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from perpmm.book import OrderBook
from perpmm.client import FakeClient
from perpmm.config import Config
from perpmm.engine import Engine, SyntheticFeed

TS = 1_700_000_000_000


def make_config(tmpdir: str) -> Config:
    return Config(kill_switch_file=str(Path(tmpdir) / "KILL"))


class TestFakeClient(unittest.TestCase):
    def test_marketable_order_fills_resting_order_waits(self):
        client = FakeClient()
        book = OrderBook.from_levels(
            "BTCUSDT", [(100.0, 5.0)], [(101.0, 5.0)], timestamp_ms=TS
        )
        client.set_book(book)
        resting = client.place_order("BTCUSDT", "BUY", 100.2, 0.1)
        self.assertTrue(resting.is_open)
        self.assertEqual(client.get_position("BTCUSDT"), 0.0)

        moved = OrderBook.from_levels(
            "BTCUSDT", [(99.0, 5.0)], [(100.1, 5.0)], timestamp_ms=TS + 100
        )
        fills = client.update_book(moved)
        self.assertEqual(len(fills), 1)
        self.assertEqual(fills[0].side, "BUY")
        self.assertAlmostEqual(fills[0].price, 100.1)
        self.assertAlmostEqual(client.get_position("BTCUSDT"), 0.1)
        self.assertEqual(client.get_open_orders("BTCUSDT"), [])
        self.assertEqual(len(client.pop_fills()), 1)
        self.assertEqual(client.pop_fills(), [])

    def test_cancel_paths(self):
        client = FakeClient()
        client.set_book(
            OrderBook.from_levels(
                "BTCUSDT", [(100.0, 5.0)], [(101.0, 5.0)], timestamp_ms=TS
            )
        )
        first = client.place_order("BTCUSDT", "BUY", 100.2, 0.1)
        client.place_order("BTCUSDT", "SELL", 100.8, 0.1)
        self.assertTrue(client.cancel_order("BTCUSDT", first.order_id))
        self.assertEqual(len(client.get_open_orders("BTCUSDT")), 1)
        self.assertTrue(client.cancel_all("BTCUSDT"))
        self.assertEqual(client.get_open_orders("BTCUSDT"), [])


class TestSyntheticFeed(unittest.TestCase):
    def test_deterministic_for_a_seed(self):
        feed_a = SyntheticFeed(seed=123)
        feed_b = SyntheticFeed(seed=123)
        for step in range(10):
            book_a = feed_a.next_book(TS + step * 100)
            book_b = feed_b.next_book(TS + step * 100)
            self.assertEqual(book_a.bids, book_b.bids)
            self.assertEqual(book_a.asks, book_b.asks)
            self.assertTrue(book_a.is_usable())


class TestPaperSession(unittest.TestCase):
    def test_paper_smoke_200_steps(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            config = make_config(tmpdir)
            engine = Engine(config, FakeClient())
            report = engine.run_paper(steps=200, seed=42)
            self.assertEqual(report.steps, 200)
            self.assertGreater(report.fills, 0)
            self.assertGreater(report.orders_placed, 0)
            self.assertLessEqual(
                abs(report.final_inventory), config.max_position + 1e-9
            )
            self.assertLessEqual(
                report.max_inventory_seen, config.max_position + 1e-9
            )
            self.assertTrue(math.isfinite(report.pnl))
            self.assertTrue(math.isfinite(report.realized_pnl))
            self.assertTrue(math.isfinite(report.unrealized_pnl))
            self.assertAlmostEqual(
                report.pnl, report.realized_pnl + report.unrealized_pnl, places=6
            )
            self.assertIsInstance(report.risk_blocks_by_reason, dict)

    def test_paper_session_is_deterministic(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            config = make_config(tmpdir)
            first = Engine(config, FakeClient()).run_paper(steps=150, seed=99)
            second = Engine(config, FakeClient()).run_paper(steps=150, seed=99)
            self.assertEqual(first.fills, second.fills)
            self.assertAlmostEqual(first.pnl, second.pnl)
            self.assertAlmostEqual(first.final_inventory, second.final_inventory)

    def test_kill_switch_halts_paper_quoting(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            config = make_config(tmpdir)
            Path(config.kill_switch_file).touch()
            report = Engine(config, FakeClient()).run_paper(steps=50, seed=42)
            self.assertEqual(report.fills, 0)
            self.assertEqual(report.orders_placed, 0)
            self.assertEqual(
                report.risk_blocks_by_reason.get("kill_switch"), 50
            )


if __name__ == "__main__":
    unittest.main()
