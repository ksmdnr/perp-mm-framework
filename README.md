# perp-mm-framework

A testnet-first market-making framework for Binance-FAPI-compatible
perpetuals APIs (for example the Bullet testnet). It provides the
infrastructure around a standard inventory-skew quoting strategy:
signed REST access, order-book analytics, pre-trade risk checks with
a file-based kill switch, diff-based order management, and a fully
offline paper-trading mode with deterministic synthetic markets.

The framework is standard-library only (Python 3.9+). There are no
third-party dependencies to install, audit, or keep patched.

## Architecture

```
                +-------------------+
   env vars --> |      Config       |  validation, limits, kill-switch path
                +---------+---------+
                          |
   +----------+   +-------v--------+   +-----------+   +---------------+
   |  Feed /  |-->|     Engine     |-->| Strategy  |-->| RiskManager   |
   |  Client  |   |  quote loop    |   | inv. skew |   | stale/spread/ |
   +----+-----+   +-------+--------+   +-----------+   | limits/kill   |
        |                 |                            +-------+-------+
        |          diff vs open orders                         | allow?
        |                 v                                    v
        |          +-------------+                    +---------------+
        +----------| FapiClient  |                    |  place/cancel |
                   | FakeClient  |                    +---------------+
                   +-------------+
```

- **`perpmm.config`** — dataclass configuration loaded from
  `PERPMM_*` environment variables, with range validation and clear
  error messages. Credentials only ever come from the environment.
- **`perpmm.book`** — immutable order-book snapshots: mid, spread,
  depth imbalance, VWAP walks, FAPI depth-payload parsing, staleness.
- **`perpmm.client`** — `FapiClient` (HMAC-SHA256 signed REST over
  `urllib`) and `FakeClient` (in-memory exchange) behind one
  interface, so paper mode and tests exercise the same engine code
  as live mode.
- **`perpmm.strategy`** — inventory-skew quoting:
  `fair = mid * (1 - skew * position / max_position)`, quotes at
  `fair ± half_spread`, sizes tapering to zero at the position limit.
- **`perpmm.risk`** — pre-trade gate: stale book, wide spread, daily
  loss, order notional, position limit, and the kill switch.
- **`perpmm.engine`** — the quote loop (fetch → quote → risk-check →
  diff → place), a seeded synthetic feed, fill accounting, and
  session reports with realized/unrealized PnL.
- **`perpmm.cli`** — the `perp-mm` command (`paper`, `check-config`).

## Quickstart (paper mode, under a minute)

Paper mode needs no account, no keys, and no network:

```bash
git clone https://github.com/ksmdnr/perp-mm-framework.git
cd perp-mm-framework
PYTHONPATH=src python3 -m perpmm.cli paper --steps 500 --seed 42
```

Or install the package and use the console script:

```bash
pip install .
perp-mm check-config
perp-mm paper --steps 500 --seed 42
```

A paper session prints a report like:

```
Paper session report
  steps:              500
  fills:              23
  orders placed:      412
  orders canceled:    389
  final inventory:    -0.200000
  max |inventory|:    0.600000
  realized PnL:       1.2840
  unrealized PnL:     -0.0312
  total PnL:          1.2528
  final mid:          101.2840
  risk blocks:        none
```

Paper results are simulated against a synthetic random-walk book.
They validate the plumbing — quoting, risk gates, order diffing,
accounting — not profitability.

Run the tests:

```bash
python3 -m unittest discover -s tests
```

## Configuration

All configuration is read from environment variables. Defaults target
the Bullet testnet.

| Variable | Default | Meaning |
| --- | --- | --- |
| `PERPMM_API_KEY` | _(empty)_ | API key for signed endpoints |
| `PERPMM_API_SECRET` | _(empty)_ | API secret for HMAC-SHA256 signing |
| `PERPMM_BASE_URL` | `https://tradingapi.testnet.bullet.xyz` | FAPI-compatible REST base URL |
| `PERPMM_SYMBOL` | `BTCUSDT` | Perpetual symbol to quote |
| `PERPMM_HALF_SPREAD_BPS` | `5.0` | Half of the quoted spread, in bps |
| `PERPMM_ORDER_SIZE` | `0.1` | Base quote quantity per side |
| `PERPMM_MAX_POSITION` | `1.0` | Hard inventory limit (absolute) |
| `PERPMM_MAX_ORDER_NOTIONAL` | `10000` | Max notional per order |
| `PERPMM_STALE_BOOK_MS` | `2000` | Books older than this block quoting |
| `PERPMM_MAX_SPREAD_BPS` | `100` | Market spreads wider than this block quoting |
| `PERPMM_MAX_DAILY_LOSS` | `500` | Loss magnitude that halts quoting |
| `PERPMM_TICK_SIZE` | `0.1` | Minimum price increment |
| `PERPMM_STEP_SIZE` | `0.001` | Minimum quantity increment |
| `PERPMM_KILL_SWITCH_FILE` | `.perpmm-kill` | Kill-switch file path |

Validate a configuration without connecting:

```bash
perp-mm check-config
```

Invalid combinations (for example a max spread narrower than the
quoted spread, or a position limit below one order size) are rejected
with an error naming the variable to fix.

## Safety notes

- **Testnet first.** The default base URL is a testnet. Develop and
  soak-test there; treat any move to a production endpoint as a
  deliberate, reviewed change.
- **Use trade-only keys.** Where the venue supports delegate or
  trade-only API keys (keys that can place and cancel orders but
  cannot withdraw), use them. Never run quoting infrastructure with
  withdrawal-enabled credentials.
- **Keys come from the environment only.** Nothing in this repository
  contains or accepts hardcoded credentials. Inject
  `PERPMM_API_KEY` / `PERPMM_API_SECRET` through your secret manager
  or shell environment.
- **Kill switch.** If the file at `PERPMM_KILL_SWITCH_FILE` exists,
  the risk manager blocks all quoting and the engine cancels resting
  orders. Engage it with `touch .perpmm-kill` (or
  `RiskManager.engage()`); release it by removing the file. Keep this
  reachable from outside the quoting process so a wedged engine can
  still be stopped.
- **Risk limits are hard gates, not hints.** Stale books, wide
  spreads, position/notional breaches, and the daily loss limit all
  block placement before anything reaches the exchange. Tune them
  conservatively and watch the `risk blocks` line in session reports.
- **Paper PnL is not live PnL.** The synthetic feed has no queue
  position, no adverse selection beyond the random walk, no fees,
  and no funding. Validate fill assumptions against testnet before
  trusting any number.

## Disclaimer

This software is provided for educational and infrastructure purposes
only. It is not financial advice, and nothing here is a recommendation
to trade any instrument. Trading perpetual futures involves
substantial risk of loss, including liquidation and the loss of
margin. You are solely responsible for any orders placed with this
code, for the configuration you choose, and for complying with the
rules of any venue you connect to.

## License

MIT — see [LICENSE](LICENSE). Copyright (c) 2026 ksmdnr.
