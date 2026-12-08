"""只增选票链：区块、块内位次、封票点与截止质询。

链上每一笔都是已通过 Ed25519 验签的选票交易，按「区块高度 + 块内位次」
全局定序。封票时对每位签名者取封票点之前最后一张结构有效的当季选票，
作为其唯一有效票。整个账本可序列化为 JSON，任何分馆据此复演得到同一结果。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable

from .crypto import PublicKey, canonical_json, digest

GENESIS_PREV = "0" * 64


# --- 选票交易 ----------------------------------------------------------------


@dataclass(frozen=True)
class Ballot:
    """一张偏好票：ranking 为候选人编号按志愿先后排列。

    允许空列表（即一张所有志愿都用尽的弃权票），允许不列全，但不可重复。
    """

    season: str
    ranking: tuple[str, ...]

    def to_dict(self) -> dict:
        return {"season": self.season, "ranking": list(self.ranking)}

    @classmethod
    def from_dict(cls, d: dict) -> "Ballot":
        return cls(season=d["season"], ranking=tuple(d["ranking"]))


def ballot_signing_payload(ballot: Ballot) -> bytes:
    """签名只覆盖选票本体，保证不同签名者对同一偏好也各自成票。"""
    return canonical_json({"type": "pressdesk.ballot", **ballot.to_dict()})


@dataclass(frozen=True)
class SignedBallot:
    ballot: Ballot
    signer: str  # 签名者完整公钥（hex，32 字节）
    signature: bytes

    @property
    def signer_id(self) -> str:
        """链上短身份号（公钥 sha256 前 8 字节）。"""
        return PublicKey(bytes.fromhex(self.signer)).id

    @property
    def tx_hash(self) -> str:
        return digest(self.to_dict())

    def to_dict(self) -> dict:
        return {
            "ballot": self.ballot.to_dict(),
            "signer": self.signer,
            "signature": self.signature.hex(),
        }

    @classmethod
    def from_dict(cls, d: dict) -> "SignedBallot":
        return cls(
            ballot=Ballot.from_dict(d["ballot"]),
            signer=d["signer"],
            signature=bytes.fromhex(d["signature"]),
        )

    def verify_signature(self) -> bool:
        try:
            key = PublicKey(bytes.fromhex(self.signer))
        except ValueError:
            return False
        return key.verify(ballot_signing_payload(self.ballot), self.signature)

    def well_formed(self, candidate_ids: Iterable[str]) -> bool:
        """结构有效：候选人都在名册内且不重复（空偏好合法）。"""
        allowed = set(candidate_ids)
        ranking = self.ballot.ranking
        return len(ranking) == len(set(ranking)) and all(
            c in allowed for c in ranking
        )


# --- 区块 --------------------------------------------------------------------


@dataclass(frozen=True)
class Block:
    height: int
    prev_hash: str
    timestamp: str
    entries: tuple[SignedBallot, ...]
    hash: str

    def to_dict(self) -> dict:
        return {
            "height": self.height,
            "prev_hash": self.prev_hash,
            "timestamp": self.timestamp,
            "entries": [e.to_dict() for e in self.entries],
            "hash": self.hash,
        }

    @classmethod
    def from_dict(cls, d: dict) -> "Block":
        return cls(
            height=d["height"],
            prev_hash=d["prev_hash"],
            timestamp=d["timestamp"],
            entries=tuple(SignedBallot.from_dict(e) for e in d["entries"]),
            hash=d["hash"],
        )


def block_payload_hash(
    height: int, prev_hash: str, timestamp: str, entries: tuple[SignedBallot, ...]
) -> str:
    return digest(
        {
            "height": height,
            "prev_hash": prev_hash,
            "timestamp": timestamp,
            "entries": [e.to_dict() for e in entries],
        }
    )


# --- 封票与质询结果 ----------------------------------------------------------


@dataclass(frozen=True)
class LocatedBallot:
    """一张有效票及其链上坐标。"""

    signed: SignedBallot
    height: int
    position: int


@dataclass(frozen=True)
class Seal:
    season: str
    height: int  # 封票区块高度（含该块）
    block_hash: str
    sealed_at: str
    fingerprint: str  # 有效票集合的规范化指纹，供各馆比对复演

    def to_dict(self) -> dict:
        return {
            "season": self.season,
            "height": self.height,
            "block_hash": self.block_hash,
            "sealed_at": self.sealed_at,
            "fingerprint": self.fingerprint,
        }

    @classmethod
    def from_dict(cls, d: dict) -> "Seal":
        return cls(**d)


@dataclass(frozen=True)
class CutoffAnswer:
    """对「某张改投票是否赶上截止」的单票质询答复。"""

    tx_hash: str
    season: str
    signer: str
    on_chain: bool
    before_seal: bool
    block_height: int | None
    position: int | None
    well_formed: bool | None
    counted: bool  # 它是否就是该签名者被计入的最后一张有效票
    counted_tx_hash: str | None
    reason: str


# --- 账本 --------------------------------------------------------------------


class Ledger:
    def __init__(self) -> None:
        self._blocks: list[Block] = []

    # 出块 / 上链 -------------------------------------------------------------

    def append_block(
        self, entries: Iterable[SignedBallot], timestamp: str
    ) -> Block:
        entries = tuple(entries)
        for entry in entries:
            if not entry.verify_signature():
                raise InvalidTransaction(
                    f"选票验签失败：{entry.tx_hash[:12]}"
                )
        height = len(self._blocks)
        prev_hash = GENESIS_PREV if height == 0 else self._blocks[-1].hash
        block_hash = block_payload_hash(height, prev_hash, timestamp, entries)
        block = Block(height, prev_hash, timestamp, entries, block_hash)
        self._blocks.append(block)
        return block

    @property
    def blocks(self) -> tuple[Block, ...]:
        return tuple(self._blocks)

    def head_height(self) -> int:
        return len(self._blocks) - 1

    # 复演校验 ----------------------------------------------------------------

    def verify_chain(self) -> None:
        """从头校验哈希链接与每笔签名，任一不符即抛出。"""
        prev = GENESIS_PREV
        for height, block in enumerate(self._blocks):
            if block.height != height:
                raise ChainIntegrityError(f"区块 {height} 高度错位")
            if block.prev_hash != prev:
                raise ChainIntegrityError(f"区块 {height} 前序哈希断裂")
            recomputed = block_payload_hash(
                block.height, block.prev_hash, block.timestamp, block.entries
            )
            if recomputed != block.hash:
                raise ChainIntegrityError(f"区块 {height} 哈希不符，链已被篡改")
            for entry in block.entries:
                if not entry.verify_signature():
                    raise ChainIntegrityError(
                        f"区块 {height} 存在验签失败的选票 {entry.tx_hash[:12]}"
                    )
            prev = block.hash

    # 封票 --------------------------------------------------------------------

    def _scan(
        self, season: str, seal_height: int, candidate_ids: Iterable[str]
    ) -> dict[str, LocatedBallot]:
        if seal_height > self.head_height():
            raise UnknownBlock(f"封票高度 {seal_height} 超出链尖 {self.head_height()}")
        allowed = tuple(candidate_ids)
        effective: dict[str, LocatedBallot] = {}
        for block in self._blocks:
            if block.height > seal_height:
                break
            for position, entry in enumerate(block.entries):
                if entry.ballot.season != season:
                    continue
                if not entry.well_formed(allowed):
                    continue  # 结构无效票跳过，不覆盖该签名者此前的有效票
                effective[entry.signer_id] = LocatedBallot(
                    entry, block.height, position
                )
        return effective

    def effective_ballots(
        self, season: str, seal_height: int, candidate_ids: Iterable[str]
    ) -> dict[str, LocatedBallot]:
        """每位签名者至多一张：封票点前最后一张结构有效的当季选票。"""
        return self._scan(season, seal_height, candidate_ids)

    def seal(
        self,
        season: str,
        seal_height: int,
        candidate_ids: Iterable[str],
        sealed_at: str,
    ) -> Seal:
        effective = self._scan(season, seal_height, candidate_ids)
        fingerprint = digest(
            {
                "season": season,
                "seal_height": seal_height,
                "ballots": [
                    {
                        "signer": loc.signed.signer_id,
                        "height": loc.height,
                        "position": loc.position,
                        "tx_hash": loc.signed.tx_hash,
                        "ranking": list(loc.signed.ballot.ranking),
                    }
                    for loc in sorted(effective.values(), key=_location_key)
                ],
            }
        )
        return Seal(
            season=season,
            height=seal_height,
            block_hash=self._blocks[seal_height].hash,
            sealed_at=sealed_at,
            fingerprint=fingerprint,
        )

    # 单票截止质询 ------------------------------------------------------------

    def cutoff_inquiry(
        self,
        signed: SignedBallot,
        seal: Seal,
        candidate_ids: Iterable[str],
    ) -> CutoffAnswer:
        target = signed.tx_hash
        location = self._locate(target)
        effective = self._scan(seal.season, seal.height, candidate_ids)
        counted_loc = effective.get(signed.signer_id)

        if location is None:
            return CutoffAnswer(
                tx_hash=target,
                season=signed.ballot.season,
                signer=signed.signer_id,
                on_chain=False,
                before_seal=False,
                block_height=None,
                position=None,
                well_formed=None,
                counted=False,
                counted_tx_hash=counted_loc.signed.tx_hash if counted_loc else None,
                reason="该改投票未上链，赶不上截止；仍以封票前最后一张有效票计。",
            )

        block, position = location
        in_season = signed.ballot.season == seal.season
        before = block.height <= seal.height and in_season
        well = signed.well_formed(candidate_ids)
        counted = (
            counted_loc is not None and counted_loc.signed.tx_hash == target
        )

        if not in_season:
            reason = "选票属于其他选举季，不进入本次封票。"
        elif block.height > seal.height:
            reason = f"选票在区块 {block.height} 上链，晚于封票高度 {seal.height}，未赶上截止。"
        elif not well:
            reason = "选票在截止前上链，但含重复或名册外候选人，属无效票，不予计入。"
        elif counted:
            reason = "选票在截止前上链且为该签名者最后一张有效票，已计入。"
        else:
            reason = "选票有效且赶上截止，但该签名者之后又投了一张有效票，本张被覆盖。"

        return CutoffAnswer(
            tx_hash=target,
            season=signed.ballot.season,
            signer=signed.signer_id,
            on_chain=True,
            before_seal=before,
            block_height=block.height,
            position=position,
            well_formed=well,
            counted=counted,
            counted_tx_hash=counted_loc.signed.tx_hash if counted_loc else None,
            reason=reason,
        )

    def _locate(self, tx_hash: str) -> tuple[Block, int] | None:
        for block in self._blocks:
            for position, entry in enumerate(block.entries):
                if entry.tx_hash == tx_hash:
                    return block, position
        return None

    # 持久化 ------------------------------------------------------------------

    def to_dict(self) -> dict:
        return {"blocks": [b.to_dict() for b in self._blocks]}

    @classmethod
    def from_dict(cls, d: dict) -> "Ledger":
        ledger = cls()
        for block_d in d["blocks"]:
            block = Block.from_dict(block_d)
            ledger._blocks.append(block)
        return ledger


def _location_key(loc: LocatedBallot) -> tuple[int, int]:
    return loc.height, loc.position


class LedgerError(Exception):
    """账本相关错误基类。"""


class InvalidTransaction(LedgerError):
    """选票验签失败，拒绝上链。"""


class ChainIntegrityError(LedgerError):
    """哈希链接或签名复演不符。"""


class UnknownBlock(LedgerError):
    """引用了不存在的区块高度。"""
