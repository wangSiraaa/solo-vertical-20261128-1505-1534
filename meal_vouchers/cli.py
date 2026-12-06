"""命令行入口：

    python3 -m meal_vouchers.cli demo
        运行题目全部叙述情景 + 验收班次 + 一百张批量，产出 output/ 报告。

    python3 -m meal_vouchers.cli convert --input data/old_vouchers_100.json
        仅运行转换窗口，输出新券与转换登记簿。

    python3 -m meal_vouchers.cli batch --input data/old_vouchers_100.json \
        [--out output/batch_report.json]
        转换并让公益店按两种路线受理，输出受理清单。

    python3 -m meal_vouchers.cli acceptance [--config data/acceptance_shift.json]
        只运行最终验收班次。
"""

from __future__ import annotations

import argparse
import json
import os
import sys

from .conversion import ConversionWindow
from .model import ExchangeConfirmation
from .reporting import write_json
from .scenarios import (
    DATA_DIR,
    OUTPUT_DIR,
    load_acceptance_config,
    run_acceptance_shift,
    run_batch_100,
    run_demo,
)


def _print_checks(report_like: dict) -> None:
    checks = report_like.get("checks", [])
    for c in checks:
        mark = "PASS" if c.get("ok") else "FAIL"
        print(f"  [{mark}] {c.get('name')}")
    if checks:
        passed = sum(1 for c in checks if c.get("ok"))
        print(f"  核验项：{passed}/{len(checks)} 通过")


def cmd_demo(_args: argparse.Namespace) -> int:
    print("=== 运行全流程办理实录（叙述三情形 + 路线对照 + 验收班次 + 100张批量）===")
    report = run_demo(OUTPUT_DIR)
    _print_checks(report)
    print("\n=== 结论 ===")
    for c in report["conclusions"]:
        print(f"  - {c}")
    print(f"\n报告目录：{OUTPUT_DIR}")
    print("  - demo_transcript.md   中文办理实录（含全部表格与视图）")
    print("  - demo_report.json      结构化总报告")
    print("  - acceptance_report.json 验收班次明细与台账")
    print("  - batch_report.json     一百张旧券受理清单")
    failed = [c for c in report["checks"] if not c.get("ok")]
    return 1 if failed else 0


def cmd_convert(args: argparse.Namespace) -> int:
    with open(args.input, "r", encoding="utf-8") as f:
        envelope = json.load(f)
    win = ConversionWindow(new_no_prefix=args.prefix)
    win.load_envelope(envelope)
    confs = [ExchangeConfirmation.from_dict(d)
             for d in envelope.get("exchange_confirmations", [])]
    if confs:
        win.convert_confirmations(confs)
    else:
        for conf in win.auto_pair_confirmations():
            win.convert(conf)
    payload = {
        "新券": [nv.clerk_view() for nv in win.new_vouchers.values()],
        "转换记录": [c.to_dict() for c in win.conversions],
        "已用旧号数": len(win.used_old_nos),
        "未用旧券": [v.old_no for v in win.unused_old_vouchers()],
    }
    out = args.out or os.path.join(OUTPUT_DIR, "conversions.json")
    write_json(out, payload)
    print(f"转换完成：{len(win.new_vouchers)} 张新券，旧号用讫 {len(win.used_old_nos)} 个")
    print(f"输出：{out}")
    return 0


def cmd_batch(args: argparse.Namespace) -> int:
    report = run_batch_100(args.input, OUTPUT_DIR)
    s = report["split_route_summary"]
    w = report["whole_route_summary"]
    print(f"旧券 {report['旧券总数']} -> 新券 {report['转换后新券数']}（旧号用讫 "
          f"{report['已用旧号数']}）")
    print(f"分份路线（选定）：可收下 {s['可收下并交餐']} 张 / 交 {s['已交份数']} 份 / "
          f"待补 {s['待补/拒收']} 张 {s['待补原因分布']}")
    print(f"整券路线（对照）：可签收 {w['可收下并交餐']} 张 / 交 {w['已交份数']} 份 / "
          f"待补 {w['待补/拒收']} 张 {w['待补原因分布']}")
    print(f"明细：{os.path.join(OUTPUT_DIR, 'batch_report.json')}")
    return 0


def cmd_acceptance(args: argparse.Namespace) -> int:
    cfg = load_acceptance_config(args.config) if args.config else load_acceptance_config()
    report = run_acceptance_shift(cfg, OUTPUT_DIR)
    for s in report["steps"]:
        print(f"  {s.get('step') or s['voucher']}: {s.get('disposition')}")
    _print_checks(report)
    print(f"明细：{os.path.join(OUTPUT_DIR, 'acceptance_report.json')}")
    return 0 if all(c.get("ok") for c in report["checks"]) else 1


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="meal_vouchers",
        description="社区餐券转换窗口与公益店兑付系统")
    sub = parser.add_subparsers(dest="command", required=True)

    p_demo = sub.add_parser("demo", help="运行全部情景并生成报告")
    p_demo.set_defaults(func=cmd_demo)

    p_conv = sub.add_parser("convert", help="仅执行转换窗口")
    p_conv.add_argument("--input", default=os.path.join(DATA_DIR, "old_vouchers_100.json"))
    p_conv.add_argument("--out", default=None)
    p_conv.add_argument("--prefix", default="NV")
    p_conv.set_defaults(func=cmd_convert)

    p_batch = sub.add_parser("batch", help="一百张批量受理清单")
    p_batch.add_argument("--input", default=os.path.join(DATA_DIR, "old_vouchers_100.json"))
    p_batch.set_defaults(func=cmd_batch)

    p_acc = sub.add_parser("acceptance", help="运行最终验收班次")
    p_acc.add_argument("--config", default=None)
    p_acc.set_defaults(func=cmd_acceptance)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
