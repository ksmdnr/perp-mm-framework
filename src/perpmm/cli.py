"""Command-line interface: ``perp-mm paper`` and ``perp-mm check-config``.

Paper mode needs no credentials and no network: it runs the engine
against the in-memory fake exchange and a seeded synthetic feed, then
prints the session report.  ``check-config`` validates the
environment-derived configuration without connecting anywhere, which
makes it safe to run in CI or before a first testnet session.
"""

from __future__ import annotations

import argparse
import sys
from typing import List, Optional

from .client import FakeClient
from .config import Config
from .engine import Engine


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="perp-mm",
        description=(
            "Testnet-first market-making framework for "
            "Binance-FAPI-compatible perpetuals APIs."
        ),
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    paper = subparsers.add_parser(
        "paper", help="run an offline paper-trading session and print the report"
    )
    paper.add_argument("--steps", type=int, default=500, help="quote cycles (default 500)")
    paper.add_argument("--seed", type=int, default=42, help="synthetic-feed seed (default 42)")

    subparsers.add_parser(
        "check-config",
        help="validate PERPMM_* environment configuration without connecting",
    )
    return parser


def _cmd_paper(args: argparse.Namespace) -> int:
    if args.steps <= 0:
        print("error: --steps must be > 0", file=sys.stderr)
        return 2
    try:
        config = Config.from_env()
    except ValueError as exc:
        print(f"error: invalid configuration: {exc}", file=sys.stderr)
        return 2
    engine = Engine(config, FakeClient())
    report = engine.run_paper(steps=args.steps, seed=args.seed)
    print(report.format())
    return 0


def _cmd_check_config() -> int:
    try:
        config = Config.from_env()
    except ValueError as exc:
        print(f"error: invalid configuration: {exc}", file=sys.stderr)
        return 2
    print("configuration OK")
    print(config.summary())
    if config.has_credentials:
        print("credentials: present (signed endpoints available)")
    else:
        print("credentials: not set (paper mode / public endpoints only)")
    return 0


def main(argv: Optional[List[str]] = None) -> int:
    """Console entry point.  Returns a process exit code."""
    parser = _build_parser()
    args = parser.parse_args(argv)
    if args.command == "paper":
        return _cmd_paper(args)
    if args.command == "check-config":
        return _cmd_check_config()
    parser.print_help()
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
