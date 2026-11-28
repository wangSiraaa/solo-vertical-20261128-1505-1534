"""名册状态机与门槛计算。

打包器每落定一张成员索引，就把它折叠进名册状态；新节点重放区块时走完全
相同的折叠逻辑，因此双方恢复出的当轮名单逐字节可比对。

折叠规则（按成员索引的 effective_round 生效）
----------------------------------------------
REG    成员加入，权重=初始权重，代数=1
DELTA  校验当前代数后累加权重；权重归零视为退出
ROTATE 校验 old_gen 后切换到 new_gen，旧代数选票立刻失效
EXIT   校验代数后移除成员
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field

from .records import (
    TAG_DELTA,
    TAG_EXIT,
    TAG_REG,
    TAG_ROTATE,
    DictEntry,
    MemberIndex,
)
from . import THRESHOLD_DENOMINATOR, THRESHOLD_NUMERATOR


class RosterError(Exception):
    pass


@dataclass(frozen=True)
class RosterMember:
    member_id: str
    weight: int
    gen: int


@dataclass
class RosterState:
    """可重放的名册状态。

    表项落块后先进入 effects 队列，**到其索引声明的生效轮轮末**才折叠，
    这样 r3 生效的退出不会污染 r2 的当轮名单；打包器与新节点执行完全相同
    的队列与折叠逻辑。
    """

    members: dict[str, RosterMember] = field(default_factory=dict)
    effects: list[tuple[MemberIndex, DictEntry]] = field(default_factory=list)
    entries: list[tuple[MemberIndex, DictEntry]] = field(default_factory=list)

    def clone(self) -> "RosterState":
        return RosterState(
            members=dict(self.members),
            effects=list(self.effects),
            entries=list(self.entries),
        )

    def enqueue(self, index: MemberIndex, entry: DictEntry) -> None:
        """表项已落块，按生效轮排队等待折叠。"""
        if entry.record.member_id != index.member_id:
            raise RosterError(
                f"索引成员 {index.member_id} 与字典记录 "
                f"{entry.record.member_id} 不一致"
            )
        self.effects.append((index, entry))

    def apply_due(self, round_no: int) -> list[tuple[MemberIndex, DictEntry]]:
        """轮末调用：折叠所有 effective_round <= round_no 的排队表项。"""
        due = [
            (idx, entry) for idx, entry in self.effects
            if idx.effective_round <= round_no
        ]
        due.sort(key=lambda pair: pair[0].effective_round)
        remaining = [
            pair for pair in self.effects
            if pair[0].effective_round > round_no
        ]
        self.effects = remaining
        for index, entry in due:
            self.apply(index, entry)
        return due

    def apply(self, index: MemberIndex, entry: DictEntry) -> None:
        rec = entry.record
        if rec.member_id != index.member_id:
            raise RosterError(
                f"索引成员 {index.member_id} 与字典记录 {rec.member_id} 不一致"
            )
        current = self.members.get(rec.member_id)

        if rec.tag == TAG_REG:
            if current is not None:
                raise RosterError(f"成员 {rec.member_id} 已注册，不能重复注册")
            if rec.weight <= 0:
                raise RosterError("注册权重必须为正")
            self.members[rec.member_id] = RosterMember(
                rec.member_id, rec.weight, gen=1
            )

        elif rec.tag == TAG_DELTA:
            if current is None:
                raise RosterError(f"增权前置缺失：{rec.member_id} 尚未注册")
            if current.gen != rec.gen:
                raise RosterError(
                    f"增权代数过期：{rec.member_id} 当前 {current.gen} 代，"
                    f"票面针对 {rec.gen} 代"
                )
            new_weight = current.weight + rec.weight
            if new_weight < 0:
                raise RosterError("增权后权重为负")
            if new_weight == 0:
                del self.members[rec.member_id]
            else:
                self.members[rec.member_id] = RosterMember(
                    rec.member_id, new_weight, current.gen
                )

        elif rec.tag == TAG_ROTATE:
            if current is None:
                raise RosterError(f"换代前置缺失：{rec.member_id} 尚未注册")
            if current.gen != rec.gen:
                raise RosterError(
                    f"换代前置不符：{rec.member_id} 当前 {current.gen} 代，"
                    f"申请替掉 {rec.gen} 代"
                )
            if rec.new_gen <= rec.gen:
                raise RosterError("新代数必须严格大于旧代数")
            self.members[rec.member_id] = RosterMember(
                rec.member_id, current.weight, rec.new_gen
            )

        elif rec.tag == TAG_EXIT:
            if current is None:
                raise RosterError(f"退出前置缺失：{rec.member_id} 尚未注册")
            if current.gen != rec.gen:
                raise RosterError(
                    f"退出代数不符：{rec.member_id} 当前 {current.gen} 代，"
                    f"退出申请针对 {rec.gen} 代"
                )
            del self.members[rec.member_id]

        else:
            raise RosterError(f"未知记录类型 {rec.tag}")

        self.entries.append((index, entry))

    def snapshot(self) -> dict[str, RosterMember]:
        return {
            member_id: RosterMember(member_id, member.weight, member.gen)
            for member_id, member in self.members.items()
        }

    def total_weight(self) -> int:
        return sum(m.weight for m in self.members.values())


def threshold(total_weight: int) -> int:
    """有效名单权重的三分之二，**向上取整**：ceil(2W/3)。"""
    if total_weight <= 0:
        return 0
    return math.ceil(
        THRESHOLD_NUMERATOR * total_weight / THRESHOLD_DENOMINATOR
    )


def roster_digest(snapshot: dict[str, RosterMember]) -> str:
    """名单指纹：打包器与新节点恢复结果可逐字节比对。"""
    lines = [
        f"{member_id}:{m.weight}:{m.gen}"
        for member_id, m in sorted(snapshot.items(), key=lambda kv: kv[0])
    ]
    return "|".join(lines)
