"""命令行入口：把选举复演与查询做成各分馆可直接调用的命令。

示例
----
# 跑内置七票情景并导出完整复演报告（JSON）
python3 -m pressdesk.cli replay --scenario textbook --out /tmp/report.json

# 查某一轮的有效分母
python3 -m pressdesk.cli denominator --scenario textbook --round 2

# 查实际领件签名
python3 -m pressdesk.cli pickups
"""

from __future__ import annotations

import argparse
import json

from .crypto import SigningKey
from .demo import (
    AUTHORITY,
    DATE,
    REGISTRY,
    SEASON,
    _vote,
    main as run_demo,
)
from .election import tally
from .ledger import Ledger


def _build_textbook_ledger(changed: bool):
    """复现题面七票；changed=True 时两张丙票次选改为甲。"""
    voters = [SigningKey(f"投票校对员-{i:02d}-".encode() * 4) for i in range(7)]
    ids = [c.cid for c in REGISTRY]
    a, b, c = ids
    raw = [
        [a], [a], [a],
        [b], [b],
        [c, a] if changed else [c, b],
        [c, a] if changed else [c, b],
    ]
    ledger = Ledger()
    block = ledger.append_block([_vote(voters[i], raw[i]) for i in range(7)], "t0")
    return ledger, block.height


def _result(changed: bool):
    ledger, height = _build_textbook_ledger(changed)
    cids = [c.cid for c in REGISTRY]
    seal = ledger.seal(SEASON, height, cids, "封票")
    effective = ledger.effective_ballots(SEASON, height, cids)
    return tally(SEASON, REGISTRY, effective, seal), ledger, seal


def _scenario_result(scenario: str):
    if scenario == "textbook":
        return _result(changed=False)
    if scenario == "changed":
        return _result(changed=True)
    raise SystemExit(f"未知情景 {scenario}，可选 textbook | changed")


def cmd_replay(args) -> None:
    result, ledger, seal = _scenario_result(args.scenario)
    ledger.verify_chain()
    report = {
        "scenario": args.scenario,
        "season": result.season,
        "winner": result.winner,
        "frozen": result.frozen,
        "seal_fingerprint": seal.fingerprint,
        "result_hash": result.result_hash,
        "rounds": [
            {
                "round": r.round,
                "standing": r.standing,
                "tallies": r.tallies,
                "exhausted": r.exhausted,
                "valid_denominator": r.valid_denominator,
                "majority_threshold": r.majority_threshold,
                "eliminated": r.eliminated,
                "note": r.note,
            }
            for r in result.rounds
        ],
    }
    text = json.dumps(report, ensure_ascii=False, indent=2)
    if args.out:
        with open(args.out, "w", encoding="utf-8") as fh:
            fh.write(text)
        print(f"复演报告已写入 {args.out}（result_hash={result.result_hash[:16]}…）")
    else:
        print(text)


def cmd_denominator(args) -> None:
    result, _, _ = _scenario_result(args.scenario)
    print(result.round_denominator(args.round))


def cmd_winner(args) -> None:
    result, _, _ = _scenario_result(args.scenario)
    print("FROZEN" if result.frozen else result.winner)


def cmd_pickups(args) -> None:
    # 用与演示一致的最小流程构造一次领件，输出其签收签名
    from .library import Bag, BranchLibrary, Clearance, NDA, WorkOrder
    from .demo import KEY_B

    result, _, _ = _result(changed=False)
    cred = AUTHORITY.issue_credential(result, DATE)
    lib = BranchLibrary("本馆")
    lib.register_bag(Bag("BAG-X", "《长河校注》原稿", "本馆", 2))
    lib.grant_clearance(Clearance(KEY_B.public_key.id, "本馆", 3))
    nda = NDA(KEY_B.public_key.id, "本馆", 3, DATE, b"")
    nda = NDA(nda.proofreader_id, nda.branch_id, nda.level, nda.date,
              KEY_B.sign(nda.signing_payload()))
    lib.sign_nda(nda, KEY_B)
    loan = lib.fulfill(
        WorkOrder("WO-CLI", "本馆", ("BAG-X",)),
        cred, AUTHORITY.public_key, KEY_B, DATE,
    )
    print(
        json.dumps(
            {
                "loan_id": loan.loan_id,
                "work_order_id": loan.work_order_id,
                "proofreader_id": loan.proofreader_id,
                "bag_ids": list(loan.bag_ids),
                "signature": loan.signature.hex(),
                "loan_hash": loan.loan_hash,
            },
            ensure_ascii=False,
            indent=2,
        )
    )


def cmd_demo(args) -> None:
    run_demo()


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="pressdesk", description="自治选稿席命令行")
    sub = parser.add_subparsers(dest="command", required=True)

    p_replay = sub.add_parser("replay", help="复演选举并导出轮次报告")
    p_replay.add_argument("--scenario", default="textbook",
                          choices=["textbook", "changed"])
    p_replay.add_argument("--out", help="输出 JSON 文件路径")
    p_replay.set_defaults(func=cmd_replay)

    p_den = sub.add_parser("denominator", help="查某一轮有效分母")
    p_den.add_argument("--scenario", default="textbook",
                       choices=["textbook", "changed"])
    p_den.add_argument("--round", type=int, required=True)
    p_den.set_defaults(func=cmd_denominator)

    p_win = sub.add_parser("winner", help="输出胜选者 id，冻结时输出 FROZEN")
    p_win.add_argument("--scenario", default="textbook",
                       choices=["textbook", "changed"])
    p_win.set_defaults(func=cmd_winner)

    p_pick = sub.add_parser("pickups", help="输出一次实际领件的签收签名")
    p_pick.set_defaults(func=cmd_pickups)

    p_demo = sub.add_parser("demo", help="运行完整端到端演示")
    p_demo.set_defaults(func=cmd_demo)

    return parser


def main(argv: list[str] | None = None) -> None:
    args = build_parser().parse_args(argv)
    args.func(args)


if __name__ == "__main__":
    main()
