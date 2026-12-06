"""perpmm: testnet-first market-making framework for FAPI-compatible perpetuals.

The package is split into small, independently testable pieces:

- ``config``   -- environment-driven configuration with validation
- ``book``     -- order-book model and analytics
- ``client``   -- signed REST client plus an in-memory fake for paper mode
- ``strategy`` -- inventory-skew quoting
- ``risk``     -- pre-trade risk checks and the kill switch
- ``engine``   -- quote loop, synthetic feed, and paper-session reporting
- ``cli``      -- ``perp-mm`` command-line entry point
"""

from .book import OrderBook
from .config import Config
from .risk import RiskDecision, RiskManager
from .strategy import InventorySkewStrategy, QuoteSet

__all__ = [
    "Config",
    "InventorySkewStrategy",
    "OrderBook",
    "QuoteSet",
    "RiskDecision",
    "RiskManager",
]

__version__ = "0.1.0"
