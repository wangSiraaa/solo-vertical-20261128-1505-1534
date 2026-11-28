"""换届打包器。

职责
----
1. 接收换届改动（注册/增权/换代/退出），每条改动生成一对表项：
   变更字典项 DictEntry + 成员索引 MemberIndex。
2. 按实际编码字节限容逐块打包；字典项优先，索引必须等其引用的字典项落块
   后才能打包——字典项错过容量，引用它的索引连带推迟。
3. 维护生效轮 / 发布截止高度：到了截止高度仍没进块的改动整体顺延一轮，
   收票开始后本轮成员表冻结，绝不允许事后改写。
4. 每落定一条索引就折叠名册，并在每轮结束时留下当轮名单快照。
"""

from __future__ import annotations

from dataclasses import dataclass

from . import (
    publish_deadline,
    round_end,
    round_of_height,
    round_start,
    vote_start,
)
from .block import GENESIS_PREV, Block, header_reserve, seal
from .records import DictEntry, MemberIndex, Record
from .roster import RosterState, roster_digest


@dataclass
class Submission:
    """一次换届改动提交：字典项与索引成对出现，共享 sid。"""

    sid: str
    target_round: int
    record: Record
    dict_entry: DictEntry
    index: MemberIndex
    dict_landed_height: int | None = None
    index_landed_height: int | None = None

    @property
    def landed(self) -> bool:
        return self.index_landed_height is not None

    @property
    def effective_round(self) -> int:
        return self.index.effective_round


@dataclass
class PackEvent:
    kind: str          # submit / dict_land / index_land / rollover / empty_block / short_block
    height: int
    sid: str = ""
    detail: str = ""


@dataclass
class RoundSnapshot:
    round_no: int
    end_height: int
    roster: dict          # member_id -> RosterMember
    digest: str
    total_weight: int


class Packer:
    def __init__(
        self,
        last_round: int,
        capacity: int,
        short_blocks: dict[int, int] | None = None,
    ):
        """capacity：每块编码字节上限。short_blocks：{高度: 临时更小的上限}，
        用于故障注入（缩短早班块）。"""
        self.last_round = last_round
        self.capacity = capacity
        self.short_blocks = short_blocks or {}
        self.pending: list[Submission] = []
        self.submissions: list[Submission] = []  # 全量留存，供审计
        self.blocks: list[Block] = []
        self.events: list[PackEvent] = []
        self.state = RosterState()
        self.snapshots: dict[int, RoundSnapshot] = {}
        self._prev_hash = GENESIS_PREV
        self._seq = 0

    # ------------------------------------------------------------------ 提交
    def submit(self, record: Record, target_round: int, group: str = "G1") -> Submission:
        self._seq += 1
        sid = f"{group}-S{self._seq:02d}"
        dict_id = f"D{self._seq:02d}"
        entry = DictEntry(
            dict_id=dict_id,
            sid=sid,
            announce_round=target_round,
            record=record,
        )
        index = MemberIndex(
            dict_id=dict_id,
            member_id=record.member_id,
            effective_round=target_round,
        )
        sub = Submission(sid, target_round, record, entry, index)
        self.pending.append(sub)
        self.submissions.append(sub)
        self.events.append(PackEvent(
            "submit", 0, sid,
            f"{record.name} {record.member_id} 目标轮 r{target_round}",
        ))
        return sub

    # ------------------------------------------------------------- 顺延处理
    def _bump_stale(self, current_round: int, height: int) -> None:
        """收票开始即冻结本轮成员表，未完整落块的改动整体顺延下一轮。

        - 在本轮收票首块：把仍指向本轮的未落地提交顺延到下一轮（仅一次）；
        - 在新一轮首块：兜底处理任何上一轮残留（正常情况下不会出现）。
        字典项与索引是同一个 Submission 的两半，一起顺延，索引的生效轮
        永远与它引用的字典项实际落定节奏一致。
        """
        freeze_now = height == vote_start(current_round)
        round_open_now = height == round_start(current_round)
        if not (freeze_now or round_open_now):
            return

        for sub in self.pending:
            if sub.landed:
                continue
            # 只冻结“本轮或更早”的提交；目标轮更靠后的改动不受本轮收票影响
            if sub.target_round > current_round:
                continue
            if sub.target_round < current_round:
                # 兜底：上一轮残留，直接并入当前轮
                old, new_round = sub.target_round, current_round
            elif freeze_now:
                # 本轮收票首块：未落地改动顺延下一轮
                old, new_round = current_round, current_round + 1
            else:
                continue
            if new_round == old:
                continue
            sub.target_round = new_round
            sub.index = MemberIndex(
                sub.dict_entry.dict_id,
                sub.record.member_id,
                new_round,
            )
            self.events.append(PackEvent(
                "rollover", height, sub.sid,
                f"错过 r{old} 截止（截止高度 {publish_deadline(old)}，"
                f"收票高度 {vote_start(old)}），顺延至 r{new_round}",
            ))

    # ------------------------------------------------------------- 逐块打包
    def run(self) -> None:
        last_height = round_end(self.last_round)
        for height in range(1, last_height + 1):
            current_round = round_of_height(height)
            self._bump_stale(current_round, height)

            limit = self.short_blocks.get(height, self.capacity)
            if height in self.short_blocks:
                self.events.append(PackEvent(
                    "short_block", height, "",
                    f"早班块容量临时缩短为 {limit} 字节（正常 {self.capacity}）",
                ))

            block = Block(height=height, prev_hash=self._prev_hash, items=[])
            used = header_reserve(height, self._prev_hash)

            def still_publishable(sub: "Submission") -> bool:
                # 收票起始块（每轮第 3 块）起成员表冻结；此前的第 2 块是
                # 发布截止块。未进块的改动留给 _bump_stale 顺延下一轮。
                return height < vote_start(sub.target_round)

            # 第一遍：FIFO 打包本轮可落的字典项
            for sub in list(self.pending):
                if sub.dict_landed_height is not None:
                    continue
                if sub.target_round != current_round:
                    continue
                if not still_publishable(sub):
                    continue
                item_size = len(sub.dict_entry.encode()) + self._tag_overhead()
                if used + item_size > limit:
                    continue  # 本块放不下，留到后面的块；过了截止就顺延
                block.items.append(sub.dict_entry)
                used += item_size
                sub.dict_landed_height = height
                self.events.append(PackEvent(
                    "dict_land", height, sub.sid,
                    f"字典项 {sub.dict_entry.dict_id} 落块",
                ))

            # 第二遍：打包引用已落定字典项的本轮成员索引
            # 只有在当前高度之前真正落块、且仍属于本轮的字典项才算数；
            # 顺延队列里的字典项不能被索引“预支”
            landed_ids = {
                s.dict_entry.dict_id: s
                for s in self.pending
                if s.dict_landed_height is not None
                and s.dict_landed_height <= height
                and s.target_round == current_round
            }
            for sub in list(self.pending):
                if sub.index_landed_height is not None:
                    continue
                if sub.target_round != current_round:
                    continue
                if not still_publishable(sub):
                    continue
                if sub.dict_entry.dict_id not in landed_ids:
                    # 字典未及时落块，引用者连带推迟
                    continue
                item_size = len(sub.index.encode()) + self._tag_overhead()
                if used + item_size > limit:
                    continue
                block.items.append(sub.index)
                used += item_size
                sub.index_landed_height = height
                # 落定即入队，到索引声明的生效轮轮末才折叠进名册
                # （新节点重放时执行同样的动作）
                self.state.enqueue(sub.index, sub.dict_entry)
                self.events.append(PackEvent(
                    "index_land", height, sub.sid,
                    f"成员索引落块，{sub.record.name} 于 r{sub.effective_round} 生效",
                ))

            if not block.items:
                self.events.append(PackEvent(
                    "empty_block", height, "",
                    "无表项可放（容量不足或无可打包改动）",
                ))

            assert block.size() <= limit, (
                f"高度 {height} 区块 {block.size()} 字节超过容量 {limit}"
            )
            seal(block)
            self.blocks.append(block)
            self._prev_hash = block.hash

            # 清理已完整落定的提交
            self.pending = [s for s in self.pending if not s.landed]

            if height == round_end(current_round):
                self.state.apply_due(current_round)
                snap = self.state.snapshot()
                self.snapshots[current_round] = RoundSnapshot(
                    round_no=current_round,
                    end_height=height,
                    roster=snap,
                    digest=roster_digest(snap),
                    total_weight=sum(m.weight for m in snap.values()),
                )

        if self.pending:
            stuck = ", ".join(
                f"{s.sid}({s.record.name})" for s in self.pending
            )
            raise RuntimeError(f"以下改动到链尾仍未落块: {stuck}")

    @staticmethod
    def _tag_overhead() -> int:
        # typed_list 中每个表项前的 u64 标签
        from .codec import enc_u64
        return len(enc_u64(0))

    def roster_at(self, round_no: int) -> RoundSnapshot:
        return self.snapshots[round_no]
