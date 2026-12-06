"""REST clients for Binance-FAPI-compatible perpetuals APIs.

Two implementations share one interface:

- :class:`FapiClient` -- real HTTP via the standard library only
  (``urllib`` + HMAC-SHA256 signing).  Signed requests carry
  ``timestamp`` and ``recvWindow`` and an HMAC-SHA256 ``signature``
  computed over the exact query string, matching the FAPI convention.
- :class:`FakeClient` -- an in-memory exchange used for paper trading
  and tests.  It keeps orders and a position, fills marketable orders
  against the current book, and fills resting orders when the book
  moves through their price.

Both return the same small dataclasses (:class:`Order`, :class:`Fill`)
so the engine never cares which one it is talking to.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from dataclasses import dataclass, field
from typing import Dict, List, Optional

from .book import OrderBook
from .config import Config

# Order statuses (FAPI-compatible spellings).
STATUS_NEW = "NEW"
STATUS_FILLED = "FILLED"
STATUS_CANCELED = "CANCELED"
STATUS_REJECTED = "REJECTED"


def sign_query(secret: str, query_string: str) -> str:
    """Return the hex HMAC-SHA256 of ``query_string`` keyed by ``secret``.

    This is the exact FAPI signing rule: the signature covers the
    URL-encoded parameter string (without the ``signature`` parameter
    itself).
    """
    return hmac.new(
        secret.encode("utf-8"), query_string.encode("utf-8"), hashlib.sha256
    ).hexdigest()


def build_signed_query(params: Dict[str, object], secret: str) -> str:
    """Encode ``params`` and append the FAPI ``signature`` parameter.

    Parameter order is preserved (dicts are insertion-ordered), and the
    signature is computed over the encoded string exactly as sent.
    """
    query = urllib.parse.urlencode(params)
    return f"{query}&signature={sign_query(secret, query)}"


@dataclass
class Order:
    """A single order as tracked by either client."""

    order_id: str
    client_order_id: str
    symbol: str
    side: str  # "BUY" or "SELL"
    price: float
    qty: float
    status: str = STATUS_NEW
    filled_qty: float = 0.0
    avg_fill_price: float = 0.0

    @property
    def is_open(self) -> bool:
        return self.status == STATUS_NEW


@dataclass(frozen=True)
class Fill:
    """An execution against one of our orders."""

    order_id: str
    symbol: str
    side: str  # "BUY" or "SELL" from our perspective
    price: float
    qty: float
    timestamp_ms: int


class FapiError(RuntimeError):
    """Raised when the exchange returns an error or the request fails."""


class FapiClient:
    """Signed REST client for FAPI-compatible perpetuals endpoints.

    Args:
        config: Validated :class:`~perpmm.config.Config`.  Signed
            endpoints require ``api_key``/``api_secret``; public
            endpoints (ping, depth) work without them.
        timeout: HTTP timeout in seconds.
        recv_window: ``recvWindow`` sent with signed requests (ms).
    """

    def __init__(self, config: Config, timeout: float = 10.0, recv_window: int = 5000):
        self._config = config
        self._timeout = timeout
        self._recv_window = recv_window

    # -- transport --------------------------------------------------------

    def _request(
        self,
        method: str,
        path: str,
        params: Optional[Dict[str, object]] = None,
        signed: bool = False,
    ) -> object:
        params = dict(params or {})
        url = f"{self._config.base_url}{path}"
        headers = {"Accept": "application/json"}
        if signed:
            if not self._config.has_credentials:
                raise FapiError(
                    "signed request requires PERPMM_API_KEY and PERPMM_API_SECRET"
                )
            params["timestamp"] = int(time.time() * 1000)
            params["recvWindow"] = self._recv_window
            query = build_signed_query(params, self._config.api_secret)
            headers["X-MBX-APIKEY"] = self._config.api_key
        else:
            query = urllib.parse.urlencode(params)
        if query:
            url = f"{url}?{query}"
        request = urllib.request.Request(url, method=method, headers=headers)
        try:
            with urllib.request.urlopen(request, timeout=self._timeout) as response:
                body = response.read().decode("utf-8")
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode("utf-8", errors="replace")
            raise FapiError(f"{method} {path} failed: HTTP {exc.code} {detail}") from exc
        except urllib.error.URLError as exc:
            raise FapiError(f"{method} {path} failed: {exc.reason}") from exc
        if not body:
            return {}
        try:
            return json.loads(body)
        except json.JSONDecodeError as exc:
            raise FapiError(f"{method} {path} returned non-JSON: {body[:200]!r}") from exc

    # -- public endpoints -------------------------------------------------

    def ping(self) -> bool:
        """Return True when the API answers ``/fapi/v1/ping``."""
        self._request("GET", "/fapi/v1/ping")
        return True

    def get_book(self, symbol: str, limit: int = 20) -> OrderBook:
        """Fetch a depth snapshot and parse it into an :class:`OrderBook`."""
        payload = self._request(
            "GET", "/fapi/v1/depth", {"symbol": symbol, "limit": limit}
        )
        if not isinstance(payload, dict):
            raise FapiError(f"depth response for {symbol} was not an object")
        return OrderBook.from_api_payload(symbol, payload)

    # -- signed endpoints -------------------------------------------------

    def place_order(
        self,
        symbol: str,
        side: str,
        price: float,
        qty: float,
        client_order_id: Optional[str] = None,
    ) -> Order:
        """Place a good-till-cancelled limit order."""
        side = side.upper()
        if side not in ("BUY", "SELL"):
            raise ValueError(f"side must be BUY or SELL, got {side!r}")
        client_id = client_order_id or f"perpmm-{uuid.uuid4().hex[:16]}"
        payload = self._request(
            "POST",
            "/fapi/v1/order",
            {
                "symbol": symbol,
                "side": side,
                "type": "LIMIT",
                "timeInForce": "GTC",
                "price": f"{price:.8f}".rstrip("0").rstrip("."),
                "quantity": f"{qty:.8f}".rstrip("0").rstrip("."),
                "newClientOrderId": client_id,
            },
            signed=True,
        )
        if not isinstance(payload, dict):
            raise FapiError("order response was not an object")
        return Order(
            order_id=str(payload.get("orderId", "")),
            client_order_id=str(payload.get("clientOrderId", client_id)),
            symbol=symbol,
            side=side,
            price=float(payload.get("price", price)),
            qty=float(payload.get("origQty", qty)),
            status=str(payload.get("status", STATUS_NEW)),
            filled_qty=float(payload.get("executedQty", 0.0)),
            avg_fill_price=float(payload.get("avgPrice", 0.0)),
        )

    def cancel_order(self, symbol: str, order_id: str) -> bool:
        """Cancel one order by exchange order id."""
        self._request(
            "DELETE", "/fapi/v1/order", {"symbol": symbol, "orderId": order_id}, signed=True
        )
        return True

    def cancel_all(self, symbol: str) -> bool:
        """Cancel every open order for ``symbol``."""
        self._request(
            "DELETE", "/fapi/v1/allOpenOrders", {"symbol": symbol}, signed=True
        )
        return True

    def get_position(self, symbol: str) -> float:
        """Return the signed position amount for ``symbol`` (0 when flat)."""
        payload = self._request(
            "GET", "/fapi/v2/positionRisk", {"symbol": symbol}, signed=True
        )
        rows = payload if isinstance(payload, list) else [payload]
        for row in rows:
            if isinstance(row, dict) and row.get("symbol") == symbol:
                return float(row.get("positionAmt", 0.0))
        return 0.0

    def get_open_orders(self, symbol: str) -> List[Order]:
        """List open orders for ``symbol``."""
        payload = self._request(
            "GET", "/fapi/v1/openOrders", {"symbol": symbol}, signed=True
        )
        orders: List[Order] = []
        if isinstance(payload, list):
            for row in payload:
                if not isinstance(row, dict):
                    continue
                orders.append(
                    Order(
                        order_id=str(row.get("orderId", "")),
                        client_order_id=str(row.get("clientOrderId", "")),
                        symbol=symbol,
                        side=str(row.get("side", "")).upper(),
                        price=float(row.get("price", 0.0)),
                        qty=float(row.get("origQty", 0.0)),
                        status=str(row.get("status", STATUS_NEW)),
                        filled_qty=float(row.get("executedQty", 0.0)),
                        avg_fill_price=float(row.get("avgPrice", 0.0)),
                    )
                )
        return orders

    def pop_fills(self) -> List[Fill]:
        """Fills observed since the last call.

        The REST client does not stream executions, so this returns an
        empty list; live fill accounting should reconcile from
        ``get_position`` and order statuses.  The method exists so the
        engine can treat both clients identically.
        """
        return []


class FakeClient:
    """In-memory exchange for paper trading and tests.

    The fake holds one current book.  A buy fills when its price is at
    or above the best ask, a sell when at or below the best bid; the
    fill price is the crossed top-of-book price.  Resting orders are
    re-checked whenever :meth:`update_book` installs a new book, which
    is how the paper engine simulates the market moving through our
    quotes.  Fills accumulate until drained with :meth:`pop_fills`.
    """

    def __init__(self, book: Optional[OrderBook] = None, position: float = 0.0):
        self._book = book
        self._position = position
        self._orders: Dict[str, Order] = {}
        self._fills: List[Fill] = []
        self._counter = 0

    # -- book handling ----------------------------------------------------

    def set_book(self, book: OrderBook) -> None:
        """Install a book without triggering fills (test setup helper)."""
        self._book = book

    def update_book(self, book: OrderBook) -> List[Fill]:
        """Install a new book and fill any resting orders it crosses."""
        self._book = book
        new_fills: List[Fill] = []
        for order in list(self._orders.values()):
            if order.is_open and self._is_marketable(order, book):
                new_fills.append(self._fill(order, book))
        return new_fills

    def _is_marketable(self, order: Order, book: OrderBook) -> bool:
        if order.side == "BUY":
            ask = book.best_ask()
            return ask is not None and order.price >= ask
        bid = book.best_bid()
        return bid is not None and order.price <= bid

    def _fill(self, order: Order, book: OrderBook) -> Fill:
        if order.side == "BUY":
            price = book.best_ask()
            self._position += order.qty
        else:
            price = book.best_bid()
            self._position -= order.qty
        assert price is not None  # marketable implies the side exists
        order.status = STATUS_FILLED
        order.filled_qty = order.qty
        order.avg_fill_price = price
        fill = Fill(
            order_id=order.order_id,
            symbol=order.symbol,
            side=order.side,
            price=price,
            qty=order.qty,
            timestamp_ms=book.timestamp_ms,
        )
        self._fills.append(fill)
        return fill

    # -- client interface -------------------------------------------------

    def ping(self) -> bool:
        return True

    def get_book(self, symbol: str, limit: int = 20) -> OrderBook:
        if self._book is None:
            raise FapiError("FakeClient has no book; call set_book/update_book first")
        if self._book.symbol != symbol:
            raise FapiError(
                f"FakeClient book is for {self._book.symbol}, requested {symbol}"
            )
        return self._book

    def place_order(
        self,
        symbol: str,
        side: str,
        price: float,
        qty: float,
        client_order_id: Optional[str] = None,
    ) -> Order:
        side = side.upper()
        if side not in ("BUY", "SELL"):
            raise ValueError(f"side must be BUY or SELL, got {side!r}")
        if price <= 0 or qty <= 0:
            raise ValueError(f"price and qty must be > 0, got price={price} qty={qty}")
        self._counter += 1
        order = Order(
            order_id=str(self._counter),
            client_order_id=client_order_id or f"fake-{self._counter}",
            symbol=symbol,
            side=side,
            price=price,
            qty=qty,
        )
        self._orders[order.order_id] = order
        if self._book is not None and self._is_marketable(order, self._book):
            self._fill(order, self._book)
        return order

    def cancel_order(self, symbol: str, order_id: str) -> bool:
        order = self._orders.get(str(order_id))
        if order is None or order.symbol != symbol:
            return False
        if order.is_open:
            order.status = STATUS_CANCELED
        return True

    def cancel_all(self, symbol: str) -> bool:
        for order in self._orders.values():
            if order.symbol == symbol and order.is_open:
                order.status = STATUS_CANCELED
        return True

    def get_position(self, symbol: str) -> float:
        return self._position

    def get_open_orders(self, symbol: str) -> List[Order]:
        return [
            order
            for order in self._orders.values()
            if order.symbol == symbol and order.is_open
        ]

    def pop_fills(self) -> List[Fill]:
        """Drain and return fills recorded since the last call."""
        fills, self._fills = self._fills, []
        return fills

    @property
    def all_orders(self) -> List[Order]:
        """Every order ever placed (open, filled, or canceled)."""
        return list(self._orders.values())
