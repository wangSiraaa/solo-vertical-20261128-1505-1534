"""一键教学演示：跑三个场景、落盘证据、独立重放并打印结论。

用法：
  python run_demo.py
"""

from __future__ import annotations

import os

from teachingchain.evidence import write_evidence
from teachingchain.replay import replay
from teachingchain.scenario import all_scenarios
from teachingchain.roster import threshold

EVIDENCE_ROOT = os.path.join(os.path.dirname(__file__), "evidence")


def _print_roster(result, round_no: int) -> None:
    snap = result.node.snapshots[round_no]
    total = sum(m.weight for m in snap.values())
    members = ", ".join(
        f"{m.member_id}(w={m.weight},gen={m.gen})"
        for m in sorted(snap.values(), key=lambda m: m.member_id)
    )
    print(f"    r{round_no} 名单: {members}")
    print(f"    r{round_no} 总权重={total} 门槛=ceil(2*{total}/3)="
          f"{threshold(total)}")


def main() -> int:
    results = all_scenarios()
    failures = 0

    for result in results:
        print("=" * 72)
        print(f"场景 {result.name}：{result.description}")
        print("-" * 72)

        out_dir = write_evidence(result, EVIDENCE_ROOT)

        print("  [打包器事件]")
        for ev in result.packer.events:
            if ev.kind in ("rollover", "short_block", "empty_block"):
                print(f"    h{ev.height} {ev.kind}: {ev.detail}")

        print("  [新节点只收区块恢复的各轮名单]")
        for round_no in sorted(result.node.snapshots):
            _print_roster(result, round_no)
        match_ok = all(result.rosters_match.values())
        print(f"  打包器/节点名单逐字节一致: {match_ok}")

        print("  [投票台逐张验票]")
        for line in result.booth.log:
            print(f"    {line}")

        print("  [确认依据]")
        for cp_id in sorted(result.confirmations):
            ev = result.confirmations[cp_id]
            pt = ev["parent_tally"]
            child_txt = "; ".join(
                f"{c['child_id']} r{c['round']} "
                f"{c['tally']['accumulated']}/{c['tally']['quorum']}"
                f"{'达标' if c['reached'] else '未达标'}"
                for c in ev["direct_children"]
            )
            print(
                f"    {cp_id}: 父轮 r{ev['round']} "
                f"{pt['accumulated']}/{pt['quorum']}"
                f"{'达标' if ev['parent_reached_quorum'] else '未达标'}"
                f" | 直接子点 {child_txt}"
                f" => {'已确认' if ev['confirmed'] else '未确认'}"
            )

        report = replay(out_dir)
        print(f"  [独立重放] {len(report['checks'])} 项检查，"
              f"全部通过: {report['all_passed']}")
        if not report["all_passed"]:
            failures += 1
            for c in report["checks"]:
                if not c["ok"]:
                    print(f"    失败: {c['check']} {c['detail']}")
        print(f"  证据目录: {out_dir}")
        print()

    print("=" * 72)
    if failures:
        print(f"存在 {failures} 个场景重放失败")
        return 1
    print("三个场景全部生成并独立重放通过，证据见 evidence/")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
