"""只收区块的新节点。

节点没有任何创世名册，启动时目录为空，只接收逐块编码的区块。它：
  1. 逐块哈希校验、高度与前驱链接校验；
  2. 解码字典项与成员索引，引用未到先到的索引直接判无效（链不应出现）；
  3. 每落定一条索引就折叠名册，在轮末得到当轮名单快照。

投票台的选票、检查点父子关系一律在区块同步**之后**才送达，节点恢复名单
之前不可能看到任何选票。
"""

from __future__ import annotations

from dataclasses import dataclass, field

from .block import GENESIS_PREV, Block, block_id
from .records import DictEntry, MemberIndex
from .roster import RosterState, RosterError, roster_digest


class NodeError(Exception):
    pass


@dataclass
class NodeEvent:
    kind: str
    height: int
    detail: str


@dataclass
class BlockOnlyNode:
    state: RosterState = field(default_factory=RosterState)
    snapshots: dict[int, dict] = field(default_factory=dict)
    digest_at: dict[int, str] = field(default_factory=dict)
    total_weight_at: dict[int, int] = field(default_factory=dict)
    events: list[NodeEvent] = field(default_factory=list)
    _last_height: int = 0
    _last_hash: bytes = GENESIS_PREV
    dict_seen: dict[str, DictEntry] = field(default_factory=dict)

    def receive_block(self, raw: bytes) -> Block:
        block = Block.decode(raw)  # 解码即重算哈希并写入 block.hash

        if block.height != self._last_height + 1:
            raise NodeError(
                f"高度断档：期望 {self._last_height + 1}，收到 {block.height}"
            )
        if block.prev_hash != self._last_hash:
            raise NodeError(
                f"高度 {block.height} 前驱哈希不匹配，链断裂"
            )
        if block.hash != block_id(raw):
            raise NodeError(f"高度 {block.height} 哈希校验失败")

        for item in block.items:
            if isinstance(item, DictEntry):
                if item.dict_id in self.dict_seen:
                    raise NodeError(f"字典项 {item.dict_id} 重复落块")
                self.dict_seen[item.dict_id] = item
                self.events.append(NodeEvent(
                    "dict", block.height,
                    f"收到字典项 {item.dict_id}（{item.record.name} "
                    f"{item.record.member_id}）",
                ))
            elif isinstance(item, MemberIndex):
                entry = self.dict_seen.get(item.dict_id)
                if entry is None:
                    raise NodeError(
                        f"高度 {block.height} 索引引用了未落块字典项 "
                        f"{item.dict_id}，引用者不能先行生效"
                    )
                try:
                    self.state.enqueue(item, entry)
                except RosterError as exc:
                    raise NodeError(f"名册入队失败：{exc}") from exc
                self.events.append(NodeEvent(
                    "index", block.height,
                    f"成员索引落块排队：{entry.record.name} "
                    f"{item.member_id} -> r{item.effective_round}",
                ))
            else:
                raise NodeError(f"高度 {block.height} 出现未知表项类型")

        from . import round_end, round_of_height

        current_round = round_of_height(block.height)
        if block.height == round_end(current_round):
            self.state.apply_due(current_round)
            snap = self.state.snapshot()
            self.snapshots[current_round] = snap
            self.digest_at[current_round] = roster_digest(snap)
            self.total_weight_at[current_round] = sum(
                m.weight for m in snap.values()
            )
            self.events.append(NodeEvent(
                "round_close", block.height,
                f"r{current_round} 收块结束，恢复名单指纹："
                f"{self.digest_at[current_round]}",
            ))

        self._last_height = block.height
        self._last_hash = block.hash
        return block

    def receive_chain(self, raws: list[bytes]) -> None:
        for raw in raws:
            self.receive_block(raw)

    def roster_digest(self, round_no: int) -> str:
        return self.digest_at[round_no]
