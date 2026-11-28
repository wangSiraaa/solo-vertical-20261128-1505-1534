"""命令行入口。

用法：
  python -m qfdrill              # 打印完整演练报告
  python -m qfdrill --checks     # 只跑断言汇总
  python -m qfdrill --run A keep # 单次运行：路线 A/B，撤捐前(keep)/后(rev)
  python -m qfdrill --cap 300000 # 路线 B 准备金上限（micro），配合 --run B rev
"""

from __future__ import annotations

import argparse
import sys

from .report import full_report, section_checks
from .scenario import RESERVE_CAP, run


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="qfdrill", description="离线公共物品筹资演练")
    ap.add_argument("--checks", action="store_true", help="只打印断言汇总")
    ap.add_argument("--run", nargs=2, metavar=("RAIL", "STATE"),
                    help="单次运行：RAIL ∈ {A,B}，STATE ∈ {keep,rev}")
    ap.add_argument("--cap", type=int, default=RESERVE_CAP,
                    help=f"路线 B 准备金上限（micro，默认 {RESERVE_CAP}）")
    args = ap.parse_args(argv)

    if args.run:
        rail, state = args.run
        rail = rail.upper()
        if rail not in ("A", "B") or state not in ("keep", "rev"):
            ap.error("--run 需要 RAIL∈{A,B} 且 STATE∈{keep,rev}")
        r = run(revoked=(state == "rev"), rail=rail, reserve_cap=args.cap,
                label=f"{rail}/{state}")
        print(f"=== {r.label} ===")
        print(r.treasury.render())
        print("\n车队行程：")
        print(r.itinerary.render())
        print("\n断言：")
        for c in r.checks:
            print(c.render())
        ok = all(c.passed for c in r.checks)
        return 0 if ok else 1

    if args.checks:
        print(section_checks())
        return 0

    print(full_report())
    return 0


if __name__ == "__main__":
    sys.exit(main())
