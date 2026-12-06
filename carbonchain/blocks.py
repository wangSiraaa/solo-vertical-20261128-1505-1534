"""固定小型区块文件：申报源头只允许追加，块与块以哈希链签认。

磁盘布局（每块就是一个普通 JSON 文件，块很小、容量固定）::

    <store_dir>/blocks/block_000000.json
    <store_dir>/blocks/block_000001.json
    ...

块内记录携带来源签认（signature）。任何事后改写都会让本块哈希或
后续块的 prev_hash 对不上，load 时 verify() 直接抛 BlockTampered。
更正不靠覆盖旧块实现，而是追加一条带 supersedes 与生效日的新片。
"""

from __future__ import annotations

import hashlib
import json
import os
from typing import Iterator

from .model import AttestedBlock, Label, Piece

BLOCK_SUBDIR = "blocks"
GENESIS_HASH = "0" * 64


class BlockTampered(RuntimeError):
    """区块哈希链校验失败：源头文件被改动或损坏。"""


def _canonical(payload: object) -> bytes:
    return json.dumps(payload, sort_keys=True, ensure_ascii=False,
                      separators=(",", ":")).encode("utf-8")


def _digest(payload: object) -> str:
    return hashlib.sha256(_canonical(payload)).hexdigest()


class BlockStore:
    """追加式小区块仓库。max_pieces_per_block 固定每块容量上限。"""

    def __init__(self, store_dir: str, max_pieces_per_block: int = 2):
        self.store_dir = store_dir
        self.max_pieces_per_block = max_pieces_per_block
        self._blocks: list[AttestedBlock] = []
        self._counter = 0

    # ------------------------------------------------------------------ 建/存/读
    @classmethod
    def create(cls, store_dir: str, max_pieces_per_block: int = 2) -> "BlockStore":
        os.makedirs(os.path.join(store_dir, BLOCK_SUBDIR), exist_ok=True)
        store = cls(store_dir, max_pieces_per_block)
        meta = {"max_pieces_per_block": max_pieces_per_block}
        with open(os.path.join(store_dir, "store.meta.json"), "w",
                  encoding="utf-8") as fh:
            json.dump(meta, fh, ensure_ascii=False, indent=2)
        return store

    @classmethod
    def load(cls, store_dir: str) -> "BlockStore":
        with open(os.path.join(store_dir, "store.meta.json"),
                  encoding="utf-8") as fh:
            meta = json.load(fh)
        store = cls(store_dir, int(meta["max_pieces_per_block"]))
        block_dir = os.path.join(store_dir, BLOCK_SUBDIR)
        names = sorted(n for n in os.listdir(block_dir) if n.endswith(".json"))
        prev = GENESIS_HASH
        for name in names:
            with open(os.path.join(block_dir, name), encoding="utf-8") as fh:
                raw = json.load(fh)
            block = cls._decode(raw)
            if block.prev_hash != prev:
                raise BlockTampered(f"{name}: 前块哈希断链")
            if block.self_hash != _digest(
                    {"prev_hash": block.prev_hash, "records": raw["records"],
                     "signature": block.signature}):
                raise BlockTampered(f"{name}: 本块哈希不符，源文件已被改动")
            store._blocks.append(block)
            prev = block.self_hash
        store._counter = len(store._blocks)
        return store

    @staticmethod
    def _decode(raw: dict) -> AttestedBlock:
        pieces = tuple(
            Piece(
                piece_id=r["piece_id"], flight=r["flight"], segment=r["segment"],
                start_km=int(r["start_km"]), end_km=int(r["end_km"]),
                label=Label(r["label"]), reporter=r["reporter"],
                order_no=r["order_no"], effective_from=r["effective_from"],
                supersedes=r.get("supersedes"), signature=r["signature"],
                block_seq=int(raw["seq"]), piece_seq=i,
            )
            for i, r in enumerate(raw["records"])
        )
        return AttestedBlock(seq=int(raw["seq"]), pieces=pieces,
                             prev_hash=raw["prev_hash"], self_hash=raw["hash"],
                             signature=raw["signature"])

    # ------------------------------------------------------------------ 追加
    def append_piece(self, *, flight: str, segment: str, start_km: int,
                     end_km: int, label: Label, reporter: str, order_no: str,
                     effective_from: str, signature: str,
                     supersedes: str | None = None) -> Piece:
        """追加一条申报片；当前块写满就开出新块（容量固定）。"""
        if end_km <= start_km:
            raise ValueError("里程表尾必须大于表头")
        piece_id = f"P{self._global_seq():05d}"
        if not self._blocks or len(self._blocks[-1].pieces) >= self.max_pieces_per_block:
            self._open_block()
        block = self._blocks[-1]
        piece = Piece(block_seq=block.seq, piece_seq=len(block.pieces),
                      piece_id=piece_id, flight=flight, segment=segment,
                      start_km=start_km, end_km=end_km, label=label,
                      reporter=reporter, order_no=order_no,
                      effective_from=effective_from,
                      supersedes=supersedes, signature=signature)
        self._rewrite_last_block(block, block.pieces + (piece,))
        return piece

    def _global_seq(self) -> int:
        if not self._blocks:
            return 1
        last = self._blocks[-1]
        return last.seq * self.max_pieces_per_block + len(last.pieces) + 1

    def _open_block(self) -> None:
        prev = self._blocks[-1].self_hash if self._blocks else GENESIS_HASH
        self._blocks.append(AttestedBlock(
            seq=len(self._blocks), pieces=(), prev_hash=prev,
            self_hash="", signature=""))
        self._rewrite_last_block(self._blocks[-1], ())

    def _rewrite_last_block(self, block: AttestedBlock,
                            pieces: tuple[Piece, ...]) -> None:
        records = [
            {
                "piece_id": p.piece_id, "flight": p.flight, "segment": p.segment,
                "start_km": p.start_km, "end_km": p.end_km,
                "label": p.label.value, "reporter": p.reporter,
                "order_no": p.order_no, "effective_from": p.effective_from,
                "supersedes": p.supersedes, "signature": p.signature,
            }
            for p in pieces
        ]
        signature = "|".join(sorted({p.signature for p in pieces})) or "block-seal"
        self_hash = _digest(
            {"prev_hash": block.prev_hash, "records": records,
             "signature": signature})
        idx = self._blocks.index(block)
        self._blocks[idx] = AttestedBlock(
            seq=block.seq, pieces=pieces, prev_hash=block.prev_hash,
            self_hash=self_hash, signature=signature)
        path = os.path.join(self.store_dir, BLOCK_SUBDIR,
                            f"block_{block.seq:06d}.json")
        with open(path, "w", encoding="utf-8") as fh:
            json.dump({"seq": block.seq, "prev_hash": block.prev_hash,
                       "hash": self_hash, "signature": signature,
                       "records": records}, fh, ensure_ascii=False, indent=2)

    # ------------------------------------------------------------------ 查询
    def all_pieces(self, flight: str) -> tuple[Piece, ...]:
        return tuple(p for b in self._blocks for p in b.pieces
                     if p.flight == flight)

    def verify(self) -> None:
        """显式全链复核（load 时已自动跑过，这里供审计入口再用）。"""
        prev = GENESIS_HASH
        for block in self._blocks:
            if block.prev_hash != prev:
                raise BlockTampered(f"block_{block.seq:06d}: 断链")
            records = [
                {
                    "piece_id": p.piece_id, "flight": p.flight,
                    "segment": p.segment, "start_km": p.start_km,
                    "end_km": p.end_km, "label": p.label.value,
                    "reporter": p.reporter, "order_no": p.order_no,
                    "effective_from": p.effective_from,
                    "supersedes": p.supersedes, "signature": p.signature,
                }
                for p in block.pieces
            ]
            if block.self_hash != _digest(
                    {"prev_hash": block.prev_hash, "records": records,
                     "signature": block.signature}):
                raise BlockTampered(f"block_{block.seq:06d}: 哈希不符")
            prev = block.self_hash

    def active_pieces(self, flight: str, as_of: str) -> tuple[Piece, ...]:
        """按生效区间解析更正，返回 as_of 当日仍有效的全部片。

        规则：更正片以 supersedes 显式指向被更正片；同一更正链上只取
        生效日 <= as_of 的最新一条。坐标相同只决定是否触发重算，
        订单号不参与区间判断。
        """
        seen = set()
        by_id: dict[str, Piece] = {}
        for p in self.all_pieces(flight):
            if p.effective_from <= as_of:
                by_id[p.piece_id] = p
                seen.add(p.piece_id)
        # 被任一在效更正片显式替代即出局；沿链生效（P2->P4->P5 时
        # P2、P4 都出局，只留链尾 P5）。后写的更正覆盖先写的映射。
        superseded_by: dict[str, str] = {}
        for piece in sorted(by_id.values(), key=lambda p: p.effective_from):
            if piece.supersedes:
                superseded_by[piece.supersedes] = piece.piece_id
        alive = {pid for pid in seen if pid not in superseded_by}
        return tuple(by_id[i] for i in sorted(alive,
                                              key=lambda x: by_id[x].effective_from))

    def __iter__(self) -> Iterator[AttestedBlock]:
        return iter(self._blocks)

    @property
    def block_count(self) -> int:
        return len(self._blocks)
