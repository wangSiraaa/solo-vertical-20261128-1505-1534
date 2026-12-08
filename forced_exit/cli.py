"""命令行入口：

    python -m forced_exit demo                 # 跑全部规范场景，产出 output/ 报告
    python -m forced_exit run c1_baseline     # 打印单个场景中文报告
    python -m forced_exit run switch_c1_compare --json
    python -m forced_exit scenarios
    python -m forced_exit valuation --customer C1 --custodian CUST-NEW
    python -m forced_exit review price --instrument SYN-Z --net 7 --reviewer 复核甲
    python -m forced_exit review pledge --leg C1-Y --pledgee 某质押权人 --reviewer 复核乙
    python -m forced_exit serve --port 8000
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timezone, timedelta
from pathlib import Path
from typing import Any

from .engine import load_workspace, run_scenario, write_json
from .reports import render_markdown
from .review import ReviewDesk

CST = timezone(timedelta(hours=8))
ROOT = Path(__file__).resolve().parent.parent
OUTPUT_DIR = ROOT / "output"


def _summary_line(obj: Any) -> str:
    if hasattr(obj, "diff"):  # CompareReport
        d = obj.diff
        o, n = d["old_custodian"], d["new_custodian"]
        return (
            f"[对比] {obj.compare_id}: 旧柜选 {o['chosen_route']['unit_ids']} "
            f"付清={o['all_paid']} 缺口={o['open_shortfall']:g} | "
            f"新柜选 {n['chosen_route']['unit_ids']} 付清={n['all_paid']} 缺口={n['open_shortfall']:g}"
        )
    ex = obj.execution
    return (
        f"[场景] {obj.scenario_id}: 选定 {obj.chosen_route['unit_ids'] or '空'} "
        f"({obj.mode})；实付 {ex['total_paid']:g}/{ex['total_due']:g}，"
        f"全部付清={ex['all_paid']}，未结缺口={ex['open_shortfall_amount']:g}；"
        f"尾部 {[r['leg_id'] + ':' + r['reason_code'] for r in obj.residuals]}"
    )


def cmd_scenarios(args: argparse.Namespace) -> int:
    ws = load_workspace(args.data_dir)
    for sid in ws.scenario_ids():
        s = ws.get_scenario(sid)
        print(f"{sid:32s} {s.get('title', '')}")
    return 0


def cmd_run(args: argparse.Namespace) -> int:
    ws = load_workspace(args.data_dir)
    review = ReviewDesk(args.review_file) if args.review_file else ReviewDesk(ws.review_path)
    obj = run_scenario(args.scenario_id, ws=ws, review=review)
    if args.json:
        print(json.dumps(obj.to_dict(), ensure_ascii=False, indent=2, default=str))
    else:
        print(render_markdown(obj))
    return 0


def cmd_valuation(args: argparse.Namespace) -> int:
    ws = load_workspace(args.data_dir)
    review = ReviewDesk(args.review_file) if args.review_file else None
    from .engine import valuation_liquidation_request

    result = valuation_liquidation_request(
        customer_id=args.customer,
        custodian_id=args.custodian,
        correction_ids=args.correction or [],
        review=review,
        ws=ws,
    )
    if args.json:
        print(json.dumps(result.to_dict(), ensure_ascii=False, indent=2, default=str))
    else:
        print(f"估值出清请求 {result.request_id}：客户 {result.customer_name}，托管柜 {result.custodian_name}")
        print("分桶：")
        for bucket, ids in result.buckets.items():
            print(f"  {bucket:16s}: {ids}")
        print(f"纯估值最小路线：{result.valuation_plan['unit_ids']} "
              f"覆盖 {result.valuation_plan['valuation_cover']} / 目标 {result.valuation_plan['target_total']}")
    return 0


def cmd_review(args: argparse.Namespace) -> int:
    path = Path(args.path) if args.path else ROOT / "data" / "review_overrides.json"
    desk = ReviewDesk(path)
    if args.review_action == "price":
        rec = desk.record_price(
            instrument=args.instrument,
            net_unit=args.net,
            reviewer=args.reviewer,
            note=args.note or "",
        )
        print(f"已另录新价格 {rec.override_id}: {args.instrument} = {args.net}（复核员 {args.reviewer}）-> {path}")
    else:
        pledge = desk.record_pledge(
            leg_id=args.leg,
            pledgee=args.pledgee,
            reviewer=args.reviewer,
            since=args.since or "",
            note=args.note or "",
            releasable=args.releasable,
        )
        print(f"已另录质押记录 {pledge.pledge_id}: {args.leg} -> {args.pledgee}（复核员 {args.reviewer}）-> {path}")
    return 0


def cmd_demo(args: argparse.Namespace) -> int:
    ws = load_workspace(args.data_dir)
    review = ReviewDesk() if getattr(args, "no_review_file", False) else ReviewDesk(ws.review_path)
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    run_dir = OUTPUT_DIR / "runs"
    run_dir.mkdir(exist_ok=True)

    combined_md: list[str] = [
        "# 强制退仓编排程序 · 全规范场景演示报告",
        "",
        f"生成时间：{datetime.now(CST).strftime('%Y-%m-%d %H:%M:%S %z')}",
        "",
        "本演示覆盖：小例三步扰动（基线/压力表更正/托管质押）、负债数来源更正、",
        "换托管行对比、成对归还缺回执与补录恢复、双格时序的逐项/整批/锁组合三种承诺、",
        "同场景互抵腿净额化、复核员另录价格与质押。",
        "",
    ]
    payloads: list[dict[str, Any]] = []
    for sid in ws.scenario_ids():
        obj = run_scenario(sid, ws=ws, review=review)
        print(_summary_line(obj))
        md = render_markdown(obj)
        combined_md.append("\n\n" + md)
        payloads.append(obj.to_dict())
        write_json(run_dir / f"{sid}.json", obj.to_dict())

    report_md = OUTPUT_DIR / "forced_exit_report.md"
    report_md.write_text("\n".join(combined_md), encoding="utf-8")
    write_json(
        OUTPUT_DIR / "forced_exit_report.json",
        {"generated_at": datetime.now(CST).isoformat(), "reports": payloads},
    )
    print(f"\n已写出报告：{report_md}")
    print(f"已写出结构化结果：{OUTPUT_DIR / 'forced_exit_report.json'}")
    print(f"单场景 JSON：{run_dir}/<scenario_id>.json")
    return 0


def cmd_serve(args: argparse.Namespace) -> int:
    from .api import serve

    serve(host=args.host, port=args.port, data_dir=args.data_dir)
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="forced_exit", description="强制退仓编排模拟程序")
    p.add_argument("--data-dir", default=str(ROOT / "data"), help="数据目录")
    sub = p.add_subparsers(dest="cmd")  # 无子命令时默认运行 demo

    sub.add_parser("scenarios", help="列出全部规范场景").set_defaults(func=cmd_scenarios)

    pr = sub.add_parser("run", help="运行单个场景并输出报告")
    pr.add_argument("scenario_id")
    pr.add_argument("--json", action="store_true", help="输出 JSON")
    pr.add_argument("--review-file", help="复核覆盖 JSON 路径（默认 data/review_overrides.json）")
    pr.set_defaults(func=cmd_run)

    pv = sub.add_parser("valuation", help="功能一：估值出清请求")
    pv.add_argument("--customer", required=True)
    pv.add_argument("--custodian", default="CUST-OLD")
    pv.add_argument("--correction", action="append", default=[], help="更正号，可多次")
    pv.add_argument("--review-file", help="复核覆盖 JSON 路径")
    pv.add_argument("--json", action="store_true", default=True, help="输出 JSON（默认）")
    pv.set_defaults(func=cmd_valuation)

    prr = sub.add_parser("review", help="复核员另录新价格/新质押记录")
    rs = prr.add_subparsers(dest="review_action", required=True)
    rp = rs.add_parser("price", help="另录新价格")
    rp.add_argument("--instrument", required=True)
    rp.add_argument("--net", type=float, required=True)
    rp.add_argument("--reviewer", default="复核员")
    rp.add_argument("--note", default="")
    rp.add_argument("--path", help="覆盖台账路径（默认 data/review_overrides.json）")
    rp.set_defaults(func=cmd_review)
    rpl = rs.add_parser("pledge", help="另录新质押记录")
    rpl.add_argument("--leg", required=True)
    rpl.add_argument("--pledgee", required=True)
    rpl.add_argument("--reviewer", default="复核员")
    rpl.add_argument("--since", default="")
    rpl.add_argument("--note", default="")
    rpl.add_argument("--releasable", action="store_true", help="标记为可释放质押（默认不可释放）")
    rpl.add_argument("--path", help="覆盖台账路径")
    rpl.set_defaults(func=cmd_review)

    pd = sub.add_parser("demo", help="运行全部场景并写出 output/ 报告")
    pd.add_argument("--no-review-file", action="store_true", help="忽略 data/review_overrides.json，用空复核台账")
    pd.set_defaults(func=cmd_demo)

    ps = sub.add_parser("serve", help="启动 stdlib HTTP API")
    ps.add_argument("--host", default="127.0.0.1")
    ps.add_argument("--port", type=int, default=8000)
    ps.set_defaults(func=cmd_serve)
    return p


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if getattr(args, "cmd", None) is None:
        # 便捷默认：直接运行全场景演示（等价于 python -m forced_exit demo）
        return cmd_demo(args)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
