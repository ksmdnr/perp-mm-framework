"""Environment-driven configuration.

All settings come from ``PERPMM_*`` environment variables so that no
credential ever needs to live in source code or in a config file checked
into version control.  :meth:`Config.from_env` reads the environment,
:meth:`Config.validate` enforces sane ranges and raises ``ValueError``
with a message that names the offending variable.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

DEFAULT_BASE_URL = "https://tradingapi.testnet.bullet.xyz"


@dataclass
class Config:
    """Runtime configuration for the market-making engine.

    Attributes:
        api_key: API key for signed requests. Empty in paper mode.
        api_secret: API secret used for HMAC-SHA256 signing. Empty in paper mode.
        base_url: FAPI-compatible REST base URL (testnet by default).
        symbol: Perpetual symbol to quote, e.g. ``"BTCUSDT"``.
        half_spread_bps: Half of the quoted spread, in basis points.
        order_size: Base quote quantity per side, in base units.
        max_position: Hard inventory limit, in base units (absolute value).
        max_order_notional: Maximum allowed notional per order, in quote currency.
        stale_book_ms: Books older than this are treated as unusable.
        max_spread_bps: Market spreads wider than this block quoting.
        max_daily_loss: Loss magnitude (quote currency) that halts quoting.
        tick_size: Minimum price increment.
        step_size: Minimum quantity increment.
        kill_switch_file: Path whose existence engages the kill switch.
    """

    api_key: str = ""
    api_secret: str = ""
    base_url: str = DEFAULT_BASE_URL
    symbol: str = "BTCUSDT"
    half_spread_bps: float = 5.0
    order_size: float = 0.1
    max_position: float = 1.0
    max_order_notional: float = 10_000.0
    stale_book_ms: int = 2_000
    max_spread_bps: float = 100.0
    max_daily_loss: float = 500.0
    tick_size: float = 0.1
    step_size: float = 0.001
    kill_switch_file: str = ".perpmm-kill"

    # -- construction -----------------------------------------------------

    @classmethod
    def from_env(cls, env: dict | None = None) -> "Config":
        """Build a config from ``PERPMM_*`` variables and validate it.

        Args:
            env: Mapping to read from; defaults to ``os.environ``.

        Returns:
            A validated :class:`Config`.

        Raises:
            ValueError: If a variable is malformed or out of range.
        """
        source = os.environ if env is None else env

        def _str(name: str, default: str) -> str:
            value = source.get(name)
            return default if value is None or value == "" else value

        def _float(name: str, default: float) -> float:
            raw = source.get(name)
            if raw is None or raw == "":
                return default
            try:
                return float(raw)
            except ValueError:
                raise ValueError(f"{name} must be a number, got {raw!r}") from None

        def _int(name: str, default: int) -> int:
            raw = source.get(name)
            if raw is None or raw == "":
                return default
            try:
                return int(raw)
            except ValueError:
                raise ValueError(f"{name} must be an integer, got {raw!r}") from None

        defaults = cls()
        config = cls(
            api_key=_str("PERPMM_API_KEY", defaults.api_key),
            api_secret=_str("PERPMM_API_SECRET", defaults.api_secret),
            base_url=_str("PERPMM_BASE_URL", defaults.base_url).rstrip("/"),
            symbol=_str("PERPMM_SYMBOL", defaults.symbol).upper(),
            half_spread_bps=_float("PERPMM_HALF_SPREAD_BPS", defaults.half_spread_bps),
            order_size=_float("PERPMM_ORDER_SIZE", defaults.order_size),
            max_position=_float("PERPMM_MAX_POSITION", defaults.max_position),
            max_order_notional=_float(
                "PERPMM_MAX_ORDER_NOTIONAL", defaults.max_order_notional
            ),
            stale_book_ms=_int("PERPMM_STALE_BOOK_MS", defaults.stale_book_ms),
            max_spread_bps=_float("PERPMM_MAX_SPREAD_BPS", defaults.max_spread_bps),
            max_daily_loss=_float("PERPMM_MAX_DAILY_LOSS", defaults.max_daily_loss),
            tick_size=_float("PERPMM_TICK_SIZE", defaults.tick_size),
            step_size=_float("PERPMM_STEP_SIZE", defaults.step_size),
            kill_switch_file=_str("PERPMM_KILL_SWITCH_FILE", defaults.kill_switch_file),
        )
        config.validate()
        return config

    # -- validation -------------------------------------------------------

    def validate(self) -> None:
        """Check every field and raise ``ValueError`` on the first problem."""
        if not self.base_url.startswith(("http://", "https://")):
            raise ValueError(
                f"PERPMM_BASE_URL must start with http:// or https://, got {self.base_url!r}"
            )
        if not self.symbol or not self.symbol.strip():
            raise ValueError("PERPMM_SYMBOL must not be empty")
        if not (0 < self.half_spread_bps < 1000):
            raise ValueError(
                f"PERPMM_HALF_SPREAD_BPS must be in (0, 1000), got {self.half_spread_bps}"
            )
        if self.order_size <= 0:
            raise ValueError(f"PERPMM_ORDER_SIZE must be > 0, got {self.order_size}")
        if self.max_position <= 0:
            raise ValueError(f"PERPMM_MAX_POSITION must be > 0, got {self.max_position}")
        if self.max_position < self.order_size:
            raise ValueError(
                "PERPMM_MAX_POSITION must be >= PERPMM_ORDER_SIZE "
                f"({self.max_position} < {self.order_size}); otherwise no quote can ever fill"
            )
        if self.max_order_notional <= 0:
            raise ValueError(
                f"PERPMM_MAX_ORDER_NOTIONAL must be > 0, got {self.max_order_notional}"
            )
        if self.stale_book_ms <= 0:
            raise ValueError(f"PERPMM_STALE_BOOK_MS must be > 0, got {self.stale_book_ms}")
        if self.max_spread_bps <= 0:
            raise ValueError(f"PERPMM_MAX_SPREAD_BPS must be > 0, got {self.max_spread_bps}")
        if self.max_spread_bps <= 2 * self.half_spread_bps:
            raise ValueError(
                "PERPMM_MAX_SPREAD_BPS must exceed twice PERPMM_HALF_SPREAD_BPS "
                f"({self.max_spread_bps} <= {2 * self.half_spread_bps}); "
                "otherwise the risk manager would block every quote"
            )
        if self.max_daily_loss <= 0:
            raise ValueError(f"PERPMM_MAX_DAILY_LOSS must be > 0, got {self.max_daily_loss}")
        if self.tick_size <= 0:
            raise ValueError(f"PERPMM_TICK_SIZE must be > 0, got {self.tick_size}")
        if self.step_size <= 0:
            raise ValueError(f"PERPMM_STEP_SIZE must be > 0, got {self.step_size}")
        if self.order_size < self.step_size:
            raise ValueError(
                "PERPMM_ORDER_SIZE must be >= PERPMM_STEP_SIZE "
                f"({self.order_size} < {self.step_size})"
            )
        if not self.kill_switch_file or not str(self.kill_switch_file).strip():
            raise ValueError("PERPMM_KILL_SWITCH_FILE must not be empty")

    # -- helpers ----------------------------------------------------------

    @property
    def kill_switch_path(self) -> Path:
        """Kill-switch file as a :class:`pathlib.Path`."""
        return Path(self.kill_switch_file)

    @property
    def has_credentials(self) -> bool:
        """True when both API key and secret are present (live mode)."""
        return bool(self.api_key and self.api_secret)

    def summary(self) -> str:
        """One-line human summary with the secret masked."""
        secret = "set" if self.api_secret else "not set"
        key = "set" if self.api_key else "not set"
        return (
            f"symbol={self.symbol} base_url={self.base_url} "
            f"half_spread_bps={self.half_spread_bps} order_size={self.order_size} "
            f"max_position={self.max_position} max_order_notional={self.max_order_notional} "
            f"stale_book_ms={self.stale_book_ms} max_spread_bps={self.max_spread_bps} "
            f"max_daily_loss={self.max_daily_loss} tick_size={self.tick_size} "
            f"step_size={self.step_size} kill_switch_file={self.kill_switch_file} "
            f"api_key={key} api_secret={secret}"
        )
