"""Command-line entry point for the classroom exit registry."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import List, Optional

from . import __version__
from .report import write_all_outputs
from .scenarios import build_classroom_report


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="exit-ledger",
        description="组网课堂退出登记簿：确认链排队、每日配额、机架热备核算与最优回收单。",
    )
    parser.add_argument("--version", action="version", version=f"exit-registry-classroom {__version__}")
    sub = parser.add_subparsers(dest="command", required=True)

    demo = sub.add_parser("demo", help="运行全部课堂场景并写出 JSON/Markdown 交接材料")
    demo.add_argument(
        "--out",
        default="output",
        help="输出目录（默认 ./output；从任意空目录安装后可指定路径）",
    )
    return parser


def run_demo(out: str) -> int:
    report = build_classroom_report()
    paths = write_all_outputs(report, Path(out))

    final = report["final_two_group_shared_spare_night"]
    batch = final["committed_optimal_batch"]
    print("退出登记簿课堂演示已完成")
    print(f"  全量机器可读报告: {paths['json']}")
    print(f"  综合运行报告:     {paths['main_markdown']}")
    print(f"  每日退出明细:     {paths['exit_details']}")
    print(f"  最优回收单:       {paths['recycling_order']}")
    print(f"  接班人交接单:     {paths['handover']}")
    print(f"  并发轨迹:         {paths['concurrency']}")
    print(
        "  最终最优批次: "
        f"{', '.join(batch['selected_node_ids'])} | 回收价合计 {batch['total_price']} | "
        f"状态版本 v{batch['version']}"
    )
    q4 = report["quota_four_first_night_blocked"]
    print(
        "  配额4首晚结论: "
        f"B 剩余 {q4['b_remaining_after_day1']} 份，最后生效日 {q4['b_last_effective_day']}，不可拆"
    )
    return 0


def main(argv: Optional[List[str]] = None) -> int:
    if argv is None:
        argv = sys.argv[1:]
    if not argv:
        # Classroom-friendly default: running the package/launcher with no
        # arguments executes the complete scenario and writes ./output.
        argv = ["demo"]
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.command == "demo":
        return run_demo(args.out)
    parser.error(f"unknown command: {args.command}")
    return 2


if __name__ == "__main__":
    sys.exit(main())
