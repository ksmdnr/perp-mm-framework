import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from perpmm.client import build_signed_query, sign_query


class TestSigning(unittest.TestCase):
    def test_known_vector(self):
        # Fixed FAPI-style vector: HMAC-SHA256 over the exact query string.
        signature = sign_query(
            "test-secret", "symbol=BTCUSDT&timestamp=1700000000000&recvWindow=5000"
        )
        self.assertEqual(
            signature,
            "c201372a9a7f79a53a289fccae4136f400d519701924c18cb6c5ecc7e2c4e6c6",
        )

    def test_build_signed_query_appends_signature(self):
        query = build_signed_query(
            {"symbol": "BTCUSDT", "timestamp": 1700000000000, "recvWindow": 5000},
            "test-secret",
        )
        self.assertEqual(
            query,
            "symbol=BTCUSDT&timestamp=1700000000000&recvWindow=5000"
            "&signature=c201372a9a7f79a53a289fccae4136f400d519701924c18cb6c5ecc7e2c4e6c6",
        )

    def test_signature_depends_on_secret_and_payload(self):
        base = sign_query("secret-a", "symbol=BTCUSDT")
        self.assertNotEqual(base, sign_query("secret-b", "symbol=BTCUSDT"))
        self.assertNotEqual(base, sign_query("secret-a", "symbol=ETHUSDT"))


if __name__ == "__main__":
    unittest.main()
