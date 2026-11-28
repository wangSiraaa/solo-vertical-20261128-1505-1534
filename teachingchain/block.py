"""区块结构、限容与哈希。

区块体是带标签的表项列表（字典项 / 成员索引）。容量按**整个区块编码后的
实际字节数**计算，头部（高度、前驱哈希、表项数）同样占字节，打包器必须为
头部预留空间，不能只数表项条数。
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass, field

from . import codec
from .records import DICT_ENTRY_TAG, MEMBER_INDEX_TAG, DictEntry, MemberIndex

GENESIS_PREV = b"\x00" * 32


@dataclass
class Block:
    height: int
    prev_hash: bytes
    items: list[object] = field(default_factory=list)  # DictEntry | MemberIndex
    hash: bytes = b""

    def encode(self) -> bytes:
        typed = []
        for item in self.items:
            if isinstance(item, DictEntry):
                typed.append((DICT_ENTRY_TAG, item.encode()))
            elif isinstance(item, MemberIndex):
                typed.append((MEMBER_INDEX_TAG, item.encode()))
            else:
                raise TypeError(f"不能上链的对象: {type(item)}")
        payload = (
            codec.enc_u64(self.height)
            + codec.enc_bytes(self.prev_hash)
            + codec.enc_typed_list(typed)
        )
        return codec.sized(payload)

    @classmethod
    def decode(cls, raw: bytes) -> "Block":
        payload, _ = codec.open_sized(raw, 0)
        p = 0
        height, p = codec.dec_u64(payload, p)
        prev_hash, p = codec.dec_bytes(payload, p)
        count, p = codec.dec_u64(payload, p)
        items = []
        for _ in range(count):
            tag, p = codec.dec_u64(payload, p)
            frame, p = codec.open_sized(payload, p)
            if tag == DICT_ENTRY_TAG:
                items.append(DictEntry.decode_payload(frame))
            elif tag == MEMBER_INDEX_TAG:
                items.append(MemberIndex.decode_payload(frame))
            else:
                raise ValueError(f"未知表项标签 {tag}")
        if p != len(payload):
            raise ValueError("区块载荷有剩余字节")
        block = cls(height, prev_hash, items)
        block.hash = block_id(raw)
        return block

    def size(self) -> int:
        """实际编码字节数（哈希不参与编码，容量看编码本身）。"""
        return len(self.encode())


def block_id(raw_block: bytes) -> bytes:
    return hashlib.sha256(raw_block).digest()


def seal(block: Block) -> Block:
    raw = block.encode()
    block.hash = block_id(raw)
    return block


def header_reserve(height: int, prev_hash: bytes) -> int:
    """空区块（零表项）的编码字节数，打包器据此判断还能放多少。"""
    empty = Block(height, prev_hash, [])
    return empty.size()
