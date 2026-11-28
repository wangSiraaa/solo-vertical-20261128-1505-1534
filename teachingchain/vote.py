"""独立投票台：虚构选票、父子检查点与逐张重放确认。

投票台与链上区块完全分离——节点先从实收块恢复各轮有效名单，之后投票台
才把检查点描述、选票逐张送达。每张选票都按送达时的**当轮有效名单**验票：

  * 投票人必须在该轮名单中；
  * 票面代数必须等于名单中的当前代数（换代后旧代数选票直接作废）；
  * 权重按名单计，而不是按票面容许的数字计。

确认规则（题目约定）
--------------------
门槛 = ceil(有效名单权重 × 2 / 3)。
某父检查点 P 在其所在轮达到门槛，且它的**直接子检查点** C（同一父支）在
相邻的下一轮也达到门槛，P 才算确认。两张票只看权重之和，与张数无关；投到
另一父支的票不计入本支子点。
"""

from __future__ import annotations

from dataclasses import dataclass, field

from .roster import RosterMember, threshold


@dataclass(frozen=True)
class Checkpoint:
    cp_id: str
    round_no: int
    height: int
    parent_id: str | None  # None 表示根检查点

    @property
    def is_root(self) -> bool:
        return self.parent_id is None


@dataclass(frozen=True)
class Vote:
    cp_id: str
    round_no: int
    member_id: str
    gen: int
    claimed_weight: int  # 票面权重，仅作记录；计票以有效名单为准
    weight_used: int = 0  # 验票通过后锁定的实际计票权重（名单权重）


@dataclass
class RejectedVote:
    vote: Vote
    reason: str


@dataclass
class Tally:
    cp_id: str
    round_no: int
    total_weight: int
    quorum: int
    accumulated: int = 0
    counted: list[Vote] = field(default_factory=list)
    rejected: list[RejectedVote] = field(default_factory=list)

    @property
    def reached(self) -> bool:
        return self.accumulated >= self.quorum and self.quorum > 0


class VotingBooth:
    """投票台不持有链，只持有节点恢复出的名册快照与检查点表。"""

    def __init__(
        self,
        checkpoints: list[Checkpoint],
        roster_snapshots: dict[int, dict[str, RosterMember]],
    ):
        self.checkpoints = {cp.cp_id: cp for cp in checkpoints}
        self.rosters = roster_snapshots
        self.tallies: dict[tuple[str, int], Tally] = {}
        self.log: list[str] = []

    def _tally(self, cp_id: str, round_no: int) -> Tally:
        key = (cp_id, round_no)
        if key not in self.tallies:
            if cp_id not in self.checkpoints:
                raise ValueError(f"选票投给未知检查点 {cp_id}")
            total = sum(m.weight for m in self.rosters[round_no].values())
            self.tallies[key] = Tally(
                cp_id=cp_id,
                round_no=round_no,
                total_weight=total,
                quorum=threshold(total),
            )
        return self.tallies[key]

    def deliver(self, vote: Vote) -> Tally:
        """逐张送达选票，立即验票并计入（或拒收并记录原因）。"""
        cp = self.checkpoints.get(vote.cp_id)
        tally = self._tally(vote.cp_id, vote.round_no)

        def reject(reason: str) -> Tally:
            tally.rejected.append(RejectedVote(vote, reason))
            self.log.append(
                f"[拒收] r{vote.round_no} {vote.member_id} 代{vote.gen} "
                f"-> {vote.cp_id}：{reason}"
            )
            return tally

        if cp is None:
            return reject("检查点不存在")
        if cp.round_no != vote.round_no:
            return reject(
                f"检查点属于 r{cp.round_no}，选票却在 r{vote.round_no} 投递"
            )
        roster = self.rosters.get(vote.round_no, {})
        member = roster.get(vote.member_id)
        if member is None:
            return reject(f"投票人不在 r{vote.round_no} 有效名单中（已退出/未生效）")
        if member.gen != vote.gen:
            return reject(
                f"票面代数 {vote.gen} 已过期，当前为第 {member.gen} 代"
            )

        tally.accumulated += member.weight
        counted_vote = Vote(
            vote.cp_id, vote.round_no, vote.member_id, vote.gen,
            vote.claimed_weight, weight_used=member.weight,
        )
        tally.counted.append(counted_vote)
        self.log.append(
            f"[计入] r{vote.round_no} {vote.member_id} 代{member.gen} "
            f"权重 {member.weight} -> {vote.cp_id}"
            + ("" if vote.claimed_weight == member.weight
               else f"（票面 {vote.claimed_weight} 与名单 {member.weight} 不符，按名单计）")
        )
        return tally

    def deliver_all(self, votes: list[Vote]) -> None:
        for vote in votes:
            self.deliver(vote)

    # ------------------------------------------------------------- 确认判定
    def confirmations(self) -> dict[str, dict]:
        """对每个父检查点给出可逐张重放的确认依据。"""
        result = {}
        for cp_id, cp in self.checkpoints.items():
            if cp.is_root:
                continue
            parent_tally = self.tallies.get((cp_id, cp.round_no))
            # 直接子检查点：parent_id 指向本点且轮次相邻
            children = [
                child for child in self.checkpoints.values()
                if child.parent_id == cp_id
                and child.round_no == cp.round_no + 1
            ]
            child_evidence = []
            for child in children:
                child_tally = self.tallies.get((child.cp_id, child.round_no))
                child_evidence.append({
                    "child_id": child.cp_id,
                    "round": child.round_no,
                    "tally": self._tally_view(child_tally),
                    "reached": child_tally.reached if child_tally else False,
                })

            parent_view = self._tally_view(parent_tally)
            parent_ok = parent_tally.reached if parent_tally else False
            child_ok = any(item["reached"] for item in child_evidence)
            result[cp_id] = {
                "checkpoint": cp_id,
                "round": cp.round_no,
                "parent_reached_quorum": parent_ok,
                "parent_tally": parent_view,
                "direct_children": child_evidence,
                "child_reached_quorum": child_ok,
                "confirmed": parent_ok and child_ok,
            }
        return result

    @staticmethod
    def _tally_view(tally: Tally | None) -> dict:
        if tally is None:
            return {
                "total_weight": 0, "quorum": 0, "accumulated": 0,
                "counted": [], "rejected": [], "reached": False,
            }
        return {
            "total_weight": tally.total_weight,
            "quorum": tally.quorum,
            "accumulated": tally.accumulated,
            "reached": tally.reached,
            "counted": [
                {
                    "member_id": v.member_id,
                    "gen": v.gen,
                    "claimed_weight": v.claimed_weight,
                    "weight_used": v.weight_used,
                }
                for v in tally.counted
            ],
            "rejected": [
                {"vote": r.vote.member_id, "reason": r.reason}
                for r in tally.rejected
            ],
        }
