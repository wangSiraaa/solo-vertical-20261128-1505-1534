"""四类换届前置记录、变更字典项与成员索引。

链上不直接放“动作”，而是两层结构（共享字典方案）：

1. 变更字典项 DictEntry：承载注册/增权/换代/退出的完整内容，有全局 dict_id。
   字典是跨轮、跨组共享的，同一条前置记录只需落块一次。
2. 成员索引 MemberIndex：只写 (dict_id, member_id, effective_round)，引用
   已落定的字典项。成员表按索引上的生效轮折叠，索引本身极小，省下块空间。

前置关系（题目中的“前置记录”）
--------------------------------
注册 REG    无前置；成员此后才存在
增权 DELTA  前置：该成员的注册字典项已落块
换代 ROTATE 前置：注册项已落块，且 old_gen 与该成员当前代数一致
退出 EXIT   前置：注册项已落块；退出后成员从下一轮名单消失

引用约束：成员索引引用的字典项若没及时落块，索引不能单独生效——打包器会把
引用者一并推迟（见 packer.py），即“字典未及时落块会连带推迟引用者”。
"""

from __future__ import annotations

from dataclasses import dataclass

from . import codec

TAG_REG = 1
TAG_DELTA = 2
TAG_ROTATE = 3
TAG_EXIT = 4

RECORD_TAG_NAMES = {
    TAG_REG: "REG",
    TAG_DELTA: "DELTA",
    TAG_ROTATE: "ROTATE",
    TAG_EXIT: "EXIT",
}


@dataclass(frozen=True)
class Record:
    tag: int
    member_id: str
    gen: int          # 该动作针对的成员代数（ROTATE 里充当 old_gen）
    weight: int = 0   # REG：初始权重；DELTA：权重增量（可为负）
    new_gen: int = 0  # ROTATE：换代后的新代数

    @property
    def name(self) -> str:
        return RECORD_TAG_NAMES[self.tag]

    def encode_payload(self) -> bytes:
        return (
            codec.enc_u64(self.tag)
            + codec.enc_str(self.member_id)
            + codec.enc_i64(self.weight)
            + codec.enc_u64(self.gen)
            + codec.enc_u64(self.new_gen)
        )

    def encode(self) -> bytes:
        return codec.sized(self.encode_payload())

    @classmethod
    def decode_payload(cls, payload: bytes) -> "Record":
        p = 0
        tag, p = codec.dec_u64(payload, p)
        member_id, p = codec.dec_str(payload, p)
        weight, p = codec.dec_i64(payload, p)
        gen, p = codec.dec_u64(payload, p)
        new_gen, p = codec.dec_u64(payload, p)
        if p != len(payload):
            raise ValueError("Record 载荷有剩余字节")
        return cls(tag, member_id, gen, weight, new_gen)

    @classmethod
    def decode(cls, buf: bytes, pos: int = 0) -> "Record":
        payload, _ = codec.open_sized(buf, pos)
        return cls.decode_payload(payload)


def reg(member_id: str, weight: int) -> Record:
    # 注册即第一代验证人
    return Record(TAG_REG, member_id, gen=1, weight=weight)


def delta(member_id: str, amount: int, gen: int) -> Record:
    return Record(TAG_DELTA, member_id, gen=gen, weight=amount)


def rotate(member_id: str, old_gen: int, new_gen: int) -> Record:
    return Record(TAG_ROTATE, member_id, gen=old_gen, new_gen=new_gen)


def exit_(member_id: str, gen: int) -> Record:
    return Record(TAG_EXIT, member_id, gen=gen)


@dataclass(frozen=True)
class DictEntry:
    """变更字典项：一条前置记录的链上载体，可被多个成员索引共享引用。"""

    dict_id: str
    sid: str
    announce_round: int  # 提交时声称的目标轮（可能因截止/容量被顺延）
    record: Record

    def encode_payload(self) -> bytes:
        return (
            codec.enc_str(self.dict_id)
            + codec.enc_str(self.sid)
            + codec.enc_u64(self.announce_round)
            + self.record.encode()
        )

    def encode(self) -> bytes:
        return codec.sized(self.encode_payload())

    @classmethod
    def decode_payload(cls, payload: bytes) -> "DictEntry":
        p = 0
        dict_id, p = codec.dec_str(payload, p)
        sid, p = codec.dec_str(payload, p)
        announce_round, p = codec.dec_u64(payload, p)
        record = Record.decode(payload, p)
        return cls(dict_id, sid, announce_round, record)

    @classmethod
    def decode(cls, buf: bytes, pos: int = 0) -> "DictEntry":
        payload, _ = codec.open_sized(buf, pos)
        return cls.decode_payload(payload)


@dataclass(frozen=True)
class MemberIndex:
    """成员索引：引用字典项，声明生效轮。成员表只认索引。"""

    dict_id: str
    member_id: str
    effective_round: int

    def encode_payload(self) -> bytes:
        return (
            codec.enc_str(self.dict_id)
            + codec.enc_str(self.member_id)
            + codec.enc_u64(self.effective_round)
        )

    def encode(self) -> bytes:
        return codec.sized(self.encode_payload())

    @classmethod
    def decode_payload(cls, payload: bytes) -> "MemberIndex":
        p = 0
        dict_id, p = codec.dec_str(payload, p)
        member_id, p = codec.dec_str(payload, p)
        effective_round, p = codec.dec_u64(payload, p)
        return cls(dict_id, member_id, effective_round)

    @classmethod
    def decode(cls, buf: bytes, pos: int = 0) -> "MemberIndex":
        payload, _ = codec.open_sized(buf, pos)
        return cls.decode_payload(payload)


DICT_ENTRY_TAG = 11
MEMBER_INDEX_TAG = 12
