"""把每个场景落盘为可独立重放的证据目录。

目录结构（evidence/<场景>/）
  blocks.jsonl       逐块：高度、哈希、容量、实际字节、表项清单
  roster_rounds.jsonl 每轮收块结束时新节点恢复出的名单与门槛
  checkpoints.jsonl  投票台在区块同步之后才送达的检查点及父子关系
  votes.jsonl        逐张选票及验票结果（计入/拒收、实际计票权重）
  confirmations.jsonl 每个父点的确认依据（父轮票数、直接子轮票数、判定）
  events.jsonl       打包器/节点/投票台全过程事件
"""

from __future__ import annotations

import json
import os
from dataclasses import asdict

from .roster import threshold
from .scenario import NORMAL_CAPACITY, ScenarioResult


def _hex(raw: bytes) -> str:
    return raw.hex()


def write_evidence(result: ScenarioResult, root: str) -> str:
    out_dir = os.path.join(root, result.name)
    os.makedirs(out_dir, exist_ok=True)

    # ---- 区块：只收区块的新节点能拿到的全部链上信息 ----
    with open(os.path.join(out_dir, "blocks.jsonl"), "w", encoding="utf-8") as f:
        for raw, block in zip(result.raw_blocks, result.packer.blocks):
            limit = result.packer.short_blocks.get(
                block.height, NORMAL_CAPACITY
            )
            f.write(json.dumps({
                "height": block.height,
                "hash": _hex(block.hash),
                "prev_hash": _hex(block.prev_hash),
                "capacity_bytes": limit,
                "encoded_bytes": len(raw),
                "items": [
                    _item_view(item) for item in block.items
                ],
            }, ensure_ascii=False) + "\n")

    # ---- 逐轮名单（节点恢复结果，含与打包器的一致性标记）----
    with open(os.path.join(out_dir, "roster_rounds.jsonl"), "w",
              encoding="utf-8") as f:
        for round_no in sorted(node_snapshots := result.node.snapshots):
            snap = result.node.snapshots[round_no]
            total = sum(m.weight for m in snap.values())
            f.write(json.dumps({
                "round": round_no,
                "digest": result.node.digest_at[round_no],
                "matches_packer": result.rosters_match[round_no],
                "total_weight": total,
                "quorum": threshold(total),
                "members": [
                    {"member_id": m.member_id, "weight": m.weight, "gen": m.gen}
                    for m in sorted(snap.values(), key=lambda m: m.member_id)
                ],
            }, ensure_ascii=False) + "\n")

    # ---- 检查点（区块同步之后才送达）----
    with open(os.path.join(out_dir, "checkpoints.jsonl"), "w",
              encoding="utf-8") as f:
        for cp in result.checkpoints:
            f.write(json.dumps(asdict(cp), ensure_ascii=False) + "\n")

    # ---- 选票：逐张，含验票结论。同一投票人可能有多张票（不同代数/检查点），
    # 去重键必须带票面代数，否则后写的拒收记录会覆盖先写的计入记录
    tally_index = {}
    for (cp_id, round_no), tally in result.booth.tallies.items():
        for v in tally.counted:
            tally_index[(cp_id, round_no, v.member_id, v.gen)] = (
                "counted", v.weight_used
            )
        for rej in tally.rejected:
            v = rej.vote
            tally_index[(cp_id, round_no, v.member_id, v.gen)] = (
                "rejected", rej.reason
            )
    with open(os.path.join(out_dir, "votes.jsonl"), "w",
              encoding="utf-8") as f:
        for vote in result.votes:
            status, info = tally_index.get(
                (vote.cp_id, vote.round_no, vote.member_id, vote.gen),
                ("unknown", "")
            )
            f.write(json.dumps({
                "checkpoint": vote.cp_id,
                "round": vote.round_no,
                "member_id": vote.member_id,
                "gen_on_ballot": vote.gen,
                "claimed_weight": vote.claimed_weight,
                "status": status,
                "weight_used": info if status == "counted" else 0,
                "reject_reason": info if status == "rejected" else "",
            }, ensure_ascii=False) + "\n")

    # ---- 确认依据 ----
    with open(os.path.join(out_dir, "confirmations.jsonl"), "w",
              encoding="utf-8") as f:
        for cp_id in sorted(result.confirmations):
            f.write(json.dumps(
                result.confirmations[cp_id], ensure_ascii=False
            ) + "\n")

    # ---- 全过程事件 ----
    with open(os.path.join(out_dir, "events.jsonl"), "w",
              encoding="utf-8") as f:
        for ev in result.packer.events:
            f.write(json.dumps({
                "source": "packer", "kind": ev.kind,
                "height": ev.height, "sid": ev.sid, "detail": ev.detail,
            }, ensure_ascii=False) + "\n")
        for ev in result.node.events:
            f.write(json.dumps({
                "source": "node", "kind": ev.kind,
                "height": ev.height, "detail": ev.detail,
            }, ensure_ascii=False) + "\n")
        for line in result.booth.log:
            f.write(json.dumps({
                "source": "booth", "kind": "vote", "detail": line,
            }, ensure_ascii=False) + "\n")

    return out_dir


def _item_view(item) -> dict:
    from .records import DictEntry, MemberIndex
    if isinstance(item, DictEntry):
        rec = item.record
        return {
            "type": "dict_entry",
            "dict_id": item.dict_id,
            "sid": item.sid,
            "announce_round": item.announce_round,
            "record": {
                "kind": rec.name,
                "member_id": rec.member_id,
                "gen": rec.gen,
                "weight": rec.weight,
                "new_gen": rec.new_gen,
            },
        }
    if isinstance(item, MemberIndex):
        return {
            "type": "member_index",
            "dict_id": item.dict_id,
            "member_id": item.member_id,
            "effective_round": item.effective_round,
        }
    raise TypeError(type(item))
