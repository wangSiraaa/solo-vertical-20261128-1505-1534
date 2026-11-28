"""独立重放器：只认证据文件，不认 scenario.py 的内存对象。

重放流程（严格模拟题目中的新节点）
  1. 从 blocks.jsonl 读不回原始字节——因此重放器直接用链上编码重建区块：
     evidence 里同时保存了表项清单，重放器按规范编码重新组块并核对哈希；
  2. 空节点逐块接收，恢复每轮名单，与 roster_rounds.jsonl 指纹比对；
  3. 名单恢复完毕后才读 checkpoints.jsonl 与 votes.jsonl，逐张验票；
  4. 独立计算门槛与父子相邻两轮确认，与 confirmations.jsonl 交叉核对。
"""

from __future__ import annotations

import json
import os

from .block import GENESIS_PREV, Block, block_id
from .node import BlockOnlyNode
from .records import (
    TAG_DELTA,
    TAG_EXIT,
    TAG_REG,
    TAG_ROTATE,
    DictEntry,
    MemberIndex,
    Record,
)
from .roster import threshold
from .vote import Checkpoint, Vote, VotingBooth


def _read_jsonl(path: str) -> list[dict]:
    with open(path, encoding="utf-8") as f:
        return [json.loads(line) for line in f if line.strip()]


def _record_from_view(view: dict) -> Record:
    tag = {
        "REG": TAG_REG,
        "DELTA": TAG_DELTA,
        "ROTATE": TAG_ROTATE,
        "EXIT": TAG_EXIT,
    }[view["kind"]]
    return Record(
        tag=tag,
        member_id=view["member_id"],
        gen=view["gen"],
        weight=view["weight"],
        new_gen=view["new_gen"],
    )


def replay(evidence_dir: str) -> dict:
    blocks_view = _read_jsonl(os.path.join(evidence_dir, "blocks.jsonl"))
    roster_view = _read_jsonl(os.path.join(evidence_dir, "roster_rounds.jsonl"))
    cp_view = _read_jsonl(os.path.join(evidence_dir, "checkpoints.jsonl"))
    votes_view = _read_jsonl(os.path.join(evidence_dir, "votes.jsonl"))
    confirm_view = _read_jsonl(
        os.path.join(evidence_dir, "confirmations.jsonl")
    )

    checks = []

    def check(name: str, ok: bool, detail: str = "") -> None:
        checks.append({"check": name, "ok": ok, "detail": detail})

    # ---- 第一步：按证据重建编码区块，核对哈希与容量 ----
    node = BlockOnlyNode()
    prev_hash = GENESIS_PREV
    raw_blocks = []
    for row in blocks_view:
        items = []
        for it in row["items"]:
            if it["type"] == "dict_entry":
                items.append(DictEntry(
                    dict_id=it["dict_id"],
                    sid=it["sid"],
                    announce_round=it["announce_round"],
                    record=_record_from_view(it["record"]),
                ))
            else:
                items.append(MemberIndex(
                    dict_id=it["dict_id"],
                    member_id=it["member_id"],
                    effective_round=it["effective_round"],
                ))
        block = Block(row["height"], prev_hash, items)
        raw = block.encode()
        block.hash = block_id(raw)
        check(
            f"h{row['height']} 哈希与证据一致",
            block.hash.hex() == row["hash"],
        )
        check(
            f"h{row['height']} 实际编码 {len(raw)} 字节 <= 容量 "
            f"{row['capacity_bytes']}",
            len(raw) <= row["capacity_bytes"],
        )
        raw_blocks.append(raw)
        prev_hash = block.hash

    # ---- 第二步：空节点只收区块恢复名单 ----
    node.receive_chain(raw_blocks)
    for row in roster_view:
        round_no = row["round"]
        check(
            f"r{round_no} 重放名单指纹与证据一致",
            node.digest_at[round_no] == row["digest"],
            f"重放={node.digest_at[round_no]} 证据={row['digest']}",
        )
        total = node.total_weight_at[round_no]
        check(
            f"r{round_no} 门槛 ceil(2*{total}/3) = {threshold(total)}",
            threshold(total) == row["quorum"],
        )

    # ---- 第三步：名单恢复后，投票台才送达检查点与选票 ----
    checkpoints = [
        Checkpoint(cp["cp_id"], cp["round_no"], cp["height"], cp["parent_id"])
        for cp in cp_view
    ]
    booth = VotingBooth(checkpoints, node.snapshots)
    for row in votes_view:
        booth.deliver(Vote(
            cp_id=row["checkpoint"],
            round_no=row["round"],
            member_id=row["member_id"],
            gen=row["gen_on_ballot"],
            claimed_weight=row["claimed_weight"],
        ))

    # ---- 第四步：逐张验票结论交叉核对（键含票面代数，支持同成员多票）----
    flat = {}
    for tally in booth.tallies.values():
        for v in tally.counted:
            flat[(v.cp_id, v.round_no, v.member_id, v.gen)] = (
                "counted", v.weight_used, ""
            )
        for rej in tally.rejected:
            v = rej.vote
            flat[(v.cp_id, v.round_no, v.member_id, v.gen)] = (
                "rejected", 0, rej.reason
            )
    for row in votes_view:
        key = (row["checkpoint"], row["round"], row["member_id"],
               row["gen_on_ballot"])
        status, weight_used, reason = flat[key]
        check(
            f"选票 {row['member_id']} 代{row['gen_on_ballot']} -> "
            f"{row['checkpoint']} r{row['round']} 验票结论={status}",
            status == row["status"]
            and weight_used == row["weight_used"],
            reason or row.get("reject_reason", ""),
        )

    # ---- 第五步：独立确认判定，与证据核对 ----
    computed = booth.confirmations()
    for row in confirm_view:
        cp_id = row["checkpoint"]
        check(
            f"检查点 {cp_id} 确认判定 重放={computed[cp_id]['confirmed']} "
            f"证据={row['confirmed']}",
            computed[cp_id]["confirmed"] == row["confirmed"]
            and computed[cp_id]["parent_reached_quorum"]
            == row["parent_reached_quorum"]
            and computed[cp_id]["child_reached_quorum"]
            == row["child_reached_quorum"],
        )

    return {
        "dir": evidence_dir,
        "all_passed": all(c["ok"] for c in checks),
        "checks": checks,
        "confirmations": computed,
        "rosters": {
            r: node.digest_at[r] for r in sorted(node.digest_at)
        },
    }
