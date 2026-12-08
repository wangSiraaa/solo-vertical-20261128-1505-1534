"""CLI: run the full teaching scenario and print a human-readable report.

    python3 -m tape_market run [--out DIR]
"""
from __future__ import annotations

import argparse
import json
import sys

from .scenarios import run_all


def _fmt_money(n: int) -> str:
    return f"{n}"


def render(summary: dict) -> str:
    L = []
    m = summary["market"]
    L.append("=" * 74)
    L.append("第 1 部分  存储市场：按期接纳回执 / 重放防护 / 限额续租")
    L.append("=" * 74)
    L.append("  已接纳回执：")
    for a in m["accepted"]:
        L.append(f"    [{a['period']}期] {a['lease']:<22} ok={a['ok']}")
    L.append("  重放被拒（上期回执重传）：")
    for r in m["rejected"]:
        L.append(f"    {r['lease']:<22} 理由: {r['reason']}")
    L.append("  续租（用已释放余额，受每期限额）：")
    for r in m["renewals"]:
        if "new" in r:
            L.append(f"    {r['old']:<22} -> {r['new']:<22} 余额 {r['balance']}")
        else:
            L.append(f"    {r['old']:<22} 失败: {r['error']}")
    q = m["quota_demo"]
    if q:
        L.append(f"  超配额演示：{q['lease']} -> "
                 f"{'通过' if q['ok'] else '被拒：' + q.get('error', '')}")
    L.append(f"  期末余额：{m['balances']}")

    L.append("")
    L.append("=" * 74)
    L.append("第 2 部分  放置策略 A/B：整卷副本 与 纠删编码预修复")
    L.append("=" * 74)
    ec = summary["ec_group"]
    L.append(f"  纠删编码 (k={ec['k']}, m={ec['m']})，每段独立成组，共 {ec['segments']} 段")
    L.append(f"  预修复可行={ec['repair_ok']}  "
             f"（无回传时段对照：可行={ec['stress_no_backhaul']['feasible']}，"
             f"失败修复 {len(ec['stress_no_backhaul']['failed_repairs'])} 处）")
    n_mand = sum(1 for r in ec["repairs"] if r["kind"] == "mandatory")
    n_marg = sum(1 for r in ec["repairs"] if r["kind"] == "margin")
    L.append(f"  修复事件：强制 {n_mand} 次，余量 {n_marg} 次，均按到期次序")
    L.append("  整卷副本选址（避开主副本所在停机域）：")
    for r in summary["replicas"]:
        L.append(f"    {r['volume_id']}: ok={r['ok']}  {r['reason']}")

    L.append("")
    L.append("=" * 74)
    L.append("第 3 部分  读带恢复台：换卷 / 顺读 / 有限临时存放 / 导出音段")
    L.append("=" * 74)
    r = summary["restore"]
    L.append(f"  全部按期={r['on_time']}  缓冲区峰值 {r['buffer_peak_s']}s / "
             f"容量 {r['buffer_capacity_s']}s")
    for o in r["ops"]:
        tag = "准" if o["on_time"] else "迟"
        L.append(f"    [{tag}] {o['request']} {o['auditor'] if 'auditor' in o else ''}"
                 f"{o['volume']}·段{o['segment']}  读带机{o['drive']}  "
                 f"方式={o['method']:<4} {o['start']:>5.1f}->{o['finish']:>5.1f}s  "
                 f"截止{o['deadline']:.0f}s")
    L.append("  按顺序交卷：")
    for d in summary["delivery_order"]:
        L.append(f"    {d['volume']}  段 {d['delivered_segments']}  按期={d['on_time']}")

    L.append("")
    L.append("=" * 74)
    L.append("第 4 部分  故障排查")
    L.append("=" * 74)
    d1 = summary["drill_colocate"]
    L.append(f"  (a) 把 {list(d1['moved'])} 移入同一停机机柜 {d1['shared_cabinet']}，"
             f"停机域 {d1['down_domains']}：")
    if d1["missing_shard_segments"]:
        for f in d1["missing_shard_segments"]:
            L.append(f"      缺片：{f['volume']}·段{f['segment']}  "
                     f"幸存 {f['survivors']}/{f['k']}，缺 {f['missing_shards']} 片")
    else:
        L.append("      无缺片")
    d2 = summary["drill_advance"]
    L.append("  (b) 原站点不变，仅提前一名听证员的取件时刻：")
    if d2["late_reads"]:
        for x in d2["late_reads"]:
            L.append(f"      来不及读：{x['request']} {x['volume']}·段{x['segment']}  "
                     f"完成 {x['finish_s']}s > 截止 {x['deadline_s']}s "
                     f"(迟 {x['late_by_s']}s)")
    else:
        L.append("      无迟到")
    return "\n".join(L)


def main(argv=None):
    ap = argparse.ArgumentParser(description="存储市场 + 读带恢复台 教学场景")
    ap.add_argument("--out", default="out", help="输出目录")
    ap.add_argument("--json", action="store_true", help="只打印 JSON 摘要")
    args = ap.parse_args(argv)
    summary = run_all(args.out)
    if args.json:
        print(json.dumps(summary, ensure_ascii=False, indent=2))
    else:
        print(render(summary))
        print()
        print(f"报告已写入 {args.out}/report.json；调阅记录 {args.out}/access_log.jsonl；"
              f"音段 {args.out}/audio/")
    return 0


if __name__ == "__main__":
    sys.exit(main())
