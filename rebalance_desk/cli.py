"""Command line entry point: ``python -m rebalance_desk.cli run``."""

from __future__ import annotations

import argparse
from pathlib import Path

from .scenarios import build_report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m rebalance_desk.cli",
        description="Run the fully local synthetic portfolio rebalancing desk.",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)
    run_parser = subparsers.add_parser("run", help="Run all teaching scenarios")
    run_parser.add_argument(
        "--out",
        default="reports",
        help="Output directory (default: reports)",
    )
    args = parser.parse_args(argv)
    if args.command == "run":
        report = build_report(Path(args.out))
        print(f"Wrote report to {Path(args.out) / 'REPORT.md'}")
        print(f"Alpha real fills: {len(report['alpha_main']['fills'])}")
        print(f"Boundary real fills: {len(report['boundary_jitter']['real_fills'])}")
        print(
            "Boundary deviation minutes: "
            f"{report['boundary_jitter']['breach_timeline']['market_deviation_duration_minutes']}"
        )
        print(
            "Boundary turnover used/cap: "
            f"{report['boundary_jitter']['session_turnover_used']}/"
            f"{report['boundary_jitter']['session_turnover_cap']}"
        )
        return 0
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
