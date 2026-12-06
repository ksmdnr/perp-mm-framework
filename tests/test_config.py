import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from perpmm.config import Config


class TestConfig(unittest.TestCase):
    def test_defaults_target_testnet(self):
        config = Config.from_env({})
        self.assertEqual(
            config.base_url, "https://tradingapi.testnet.bullet.xyz"
        )
        self.assertFalse(config.has_credentials)
        config.validate()

    def test_env_overrides(self):
        config = Config.from_env(
            {
                "PERPMM_SYMBOL": "solusdt",
                "PERPMM_HALF_SPREAD_BPS": "7.5",
                "PERPMM_STALE_BOOK_MS": "1500",
                "PERPMM_API_KEY": "key",
                "PERPMM_API_SECRET": "s3cr3t-value-123",
            }
        )
        self.assertEqual(config.symbol, "SOLUSDT")
        self.assertEqual(config.half_spread_bps, 7.5)
        self.assertEqual(config.stale_book_ms, 1500)
        self.assertTrue(config.has_credentials)
        # The summary reports presence only; it must never echo the value.
        self.assertNotIn("s3cr3t-value-123", config.summary())
        self.assertIn("api_secret=set", config.summary())

    def test_invalid_values_raise_clear_errors(self):
        with self.assertRaisesRegex(ValueError, "PERPMM_HALF_SPREAD_BPS"):
            Config.from_env({"PERPMM_HALF_SPREAD_BPS": "not-a-number"})
        with self.assertRaisesRegex(ValueError, "PERPMM_ORDER_SIZE"):
            Config.from_env({"PERPMM_ORDER_SIZE": "-1"})
        with self.assertRaisesRegex(ValueError, "PERPMM_MAX_SPREAD_BPS"):
            Config.from_env(
                {"PERPMM_HALF_SPREAD_BPS": "60", "PERPMM_MAX_SPREAD_BPS": "100"}
            )
        with self.assertRaisesRegex(ValueError, "PERPMM_MAX_POSITION"):
            Config.from_env(
                {"PERPMM_ORDER_SIZE": "2", "PERPMM_MAX_POSITION": "1"}
            )
        with self.assertRaisesRegex(ValueError, "PERPMM_BASE_URL"):
            Config.from_env({"PERPMM_BASE_URL": "ftp://example.invalid"})


if __name__ == "__main__":
    unittest.main()
