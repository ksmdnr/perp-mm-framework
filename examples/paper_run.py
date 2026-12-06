"""Runnable paper-trading example.

Runs a short deterministic paper session against the synthetic feed
and prints the session report.  No credentials or network required:

    python3 examples/paper_run.py
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from perpmm.client import FakeClient  # noqa: E402
from perpmm.config import Config  # noqa: E402
from perpmm.engine import Engine  # noqa: E402


def main() -> int:
    config = Config.from_env()
    engine = Engine(config, FakeClient())
    report = engine.run_paper(steps=300, seed=7)
    print(report.format())
    print(
        f"\nSummary: {report.fills} fills over {report.steps} steps, "
        f"final inventory {report.final_inventory:.4f}, "
        f"total PnL {report.pnl:.4f}."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
