"""排序复票（即时决胜）引擎与选举凭证。

规则（与题面逐条对应）：
* 每轮把每张有效票交给仍在席中的最高志愿；无人在列的票当轮退出分母。
* 有人「严格超过当轮有效票半数」即出选。
* 否则逐位淘汰得票最少者；平手时淘汰登记号排序靠后者。
* 当轮有效分母为 0（无人取得有效票）则冻结本次委任。
"""

from __future__ import annotations

from dataclasses import dataclass, field

from .crypto import PublicKey, SigningKey, canonical_json, digest
from .ledger import LocatedBallot, Seal


# --- 候选人 ------------------------------------------------------------------


@dataclass(frozen=True)
class Candidate:
    cid: str  # 候选人编号（登记号），同时是其校对员身份 id
    name: str
    public_key: PublicKey

    def to_dict(self) -> dict:
        return {"cid": self.cid, "name": self.name, "public_key": self.public_key.raw.hex()}


# --- 轮次记录 ----------------------------------------------------------------


@dataclass(frozen=True)
class Allocation:
    """一张票在某一轮的去向。"""

    signer: str
    tx_hash: str
    preference_index: int | None  # 命中的是第几志愿；用尽为 None
    candidate: str | None  # 交给谁；用尽为 None
    exhausted: bool


@dataclass(frozen=True)
class RoundRecord:
    round: int
    standing: tuple[str, ...]  # 本轮仍在席者（登记号序）
    tallies: dict[str, int]  # 各在席者得票
    exhausted: int  # 用尽志愿、退出本轮分母的票数
    valid_denominator: int  # 当轮有效票分母（不含用尽票）
    majority_threshold: int  # 严格过半所需的最低票数
    allocations: tuple[Allocation, ...]
    winner: str | None
    eliminated: str | None
    note: str


@dataclass(frozen=True)
class ElectionResult:
    season: str
    registry: tuple[Candidate, ...]
    seal: Seal
    winner: str | None  # None 表示冻结
    frozen: bool
    rounds: tuple[RoundRecord, ...] = field(repr=False)
    result_hash: str

    def round_denominator(self, round_no: int) -> int:
        return self.rounds[round_no - 1].valid_denominator

    def to_dict(self) -> dict:
        return {
            "season": self.season,
            "registry": [c.to_dict() for c in self.registry],
            "seal": self.seal.to_dict(),
            "winner": self.winner,
            "frozen": self.frozen,
            "rounds": [_round_to_dict(r) for r in self.rounds],
            "result_hash": self.result_hash,
        }


def _round_to_dict(r: RoundRecord) -> dict:
    return {
        "round": r.round,
        "standing": list(r.standing),
        "tallies": dict(r.tallies),
        "exhausted": r.exhausted,
        "valid_denominator": r.valid_denominator,
        "majority_threshold": r.majority_threshold,
        "allocations": [
            {
                "signer": a.signer,
                "tx_hash": a.tx_hash,
                "preference_index": a.preference_index,
                "candidate": a.candidate,
                "exhausted": a.exhausted,
            }
            for a in r.allocations
        ],
        "winner": r.winner,
        "eliminated": r.eliminated,
        "note": r.note,
    }


# --- 选举凭证（胜选者持此到各馆）--------------------------------------------


@dataclass(frozen=True)
class Credential:
    season: str
    winner: str
    winner_public_key: str
    result_hash: str
    issued_at: str
    authority_id: str
    signature: bytes

    def signing_payload(self) -> bytes:
        return canonical_json(
            {
                "type": "pressdesk.credential",
                "season": self.season,
                "winner": self.winner,
                "winner_public_key": self.winner_public_key,
                "result_hash": self.result_hash,
                "issued_at": self.issued_at,
                "authority_id": self.authority_id,
            }
        )

    def verify(self, authority: PublicKey) -> bool:
        if authority.id != self.authority_id:
            return False
        return authority.verify(self.signing_payload(), self.signature)

    def to_dict(self) -> dict:
        d = {
            "season": self.season,
            "winner": self.winner,
            "winner_public_key": self.winner_public_key,
            "result_hash": self.result_hash,
            "issued_at": self.issued_at,
            "authority_id": self.authority_id,
            "signature": self.signature.hex(),
        }
        return d

    @classmethod
    def from_dict(cls, d: dict) -> "Credential":
        return cls(
            season=d["season"],
            winner=d["winner"],
            winner_public_key=d["winner_public_key"],
            result_hash=d["result_hash"],
            issued_at=d["issued_at"],
            authority_id=d["authority_id"],
            signature=bytes.fromhex(d["signature"]),
        )


class ElectionAuthority:
    """持私钥的选举主持，负责复票、冻结判定与签发凭证。"""

    def __init__(self, signing_key: SigningKey):
        self.key = signing_key
        self.public_key = signing_key.public_key

    def run(
        self,
        season: str,
        registry: tuple[Candidate, ...],
        effective: dict[str, LocatedBallot],
        seal: Seal,
    ) -> ElectionResult:
        result = tally(season, registry, effective, seal)
        return result

    def issue_credential(self, result: ElectionResult, issued_at: str) -> Credential:
        if result.frozen or result.winner is None:
            raise FrozenElection("委任已冻结，无胜选者，不能签发选举凭证。")
        winner = next(c for c in result.registry if c.cid == result.winner)
        cred = Credential(
            season=result.season,
            winner=winner.cid,
            winner_public_key=winner.public_key.raw.hex(),
            result_hash=result.result_hash,
            issued_at=issued_at,
            authority_id=self.public_key.id,
            signature=b"",
        )
        object.__setattr__(cred, "signature", self.key.sign(cred.signing_payload()))
        return cred


# --- 核心复票 ----------------------------------------------------------------


def tally(
    season: str,
    registry: tuple[Candidate, ...],
    effective: dict[str, LocatedBallot],
    seal: Seal,
) -> ElectionResult:
    order = {c.cid: i for i, c in enumerate(registry)}  # 登记号序
    name_of = {c.cid: c.name for c in registry}
    if len(order) != len(registry):
        raise ValueError("候选人登记号不可重复")

    ballots = tuple(sorted(effective.values(), key=_ballot_order_key))
    standing = set(order)
    rounds: list[RoundRecord] = []
    winner: str | None = None
    frozen = False
    round_no = 0

    while True:
        round_no += 1
        standing_tuple = tuple(sorted(standing, key=lambda c: order[c]))
        tallies = {c: 0 for c in standing_tuple}
        allocations: list[Allocation] = []
        exhausted = 0

        for loc in ballots:
            target, pref = _highest_standing(loc.signed.ballot.ranking, standing)
            if target is None:
                exhausted += 1
                allocations.append(
                    Allocation(
                        signer=loc.signed.signer_id,
                        tx_hash=loc.signed.tx_hash,
                        preference_index=None,
                        candidate=None,
                        exhausted=True,
                    )
                )
            else:
                tallies[target] += 1
                allocations.append(
                    Allocation(
                        signer=loc.signed.signer_id,
                        tx_hash=loc.signed.tx_hash,
                        preference_index=pref,
                        candidate=target,
                        exhausted=False,
                    )
                )

        denominator = len(ballots) - exhausted
        threshold = denominator // 2 + 1  # 严格过半
        round_winner = next(
            (c for c in standing_tuple if tallies[c] * 2 > denominator), None
        )

        note = ""
        eliminated = None

        if denominator == 0:
            frozen = True
            note = "当轮有效分母为 0，无人取得有效票，冻结本次委任。"
            rounds.append(
                RoundRecord(
                    round=round_no, standing=standing_tuple, tallies=tallies,
                    exhausted=exhausted, valid_denominator=0,
                    majority_threshold=1, allocations=tuple(allocations),
                    winner=None, eliminated=None, note=note,
                )
            )
            break

        if round_winner is not None:
            winner = round_winner
            note = f"{name_of[round_winner]} 得 {tallies[round_winner]} 票，严格超过有效票 {denominator} 的半数，出选。"
            rounds.append(
                RoundRecord(
                    round=round_no, standing=standing_tuple, tallies=tallies,
                    exhausted=exhausted, valid_denominator=denominator,
                    majority_threshold=threshold, allocations=tuple(allocations),
                    winner=round_winner, eliminated=None, note=note,
                )
            )
            break

        # 无人过半：淘汰最少票者；平手淘汰登记号排序靠后者（order 更大）
        min_votes = min(tallies.values())
        tied = [c for c in standing_tuple if tallies[c] == min_votes]
        eliminated = max(tied, key=lambda c: order[c])
        tied_names = [name_of[c] for c in tied]
        note = (
            f"无人过半；最少票 {min_votes} 票，"
            + (
                f"平手者 {tied_names}，按登记号淘汰排序靠后的 {name_of[eliminated]}。"
                if len(tied) > 1
                else f"淘汰 {name_of[eliminated]}。"
            )
        )
        rounds.append(
            RoundRecord(
                round=round_no, standing=standing_tuple, tallies=tallies,
                exhausted=exhausted, valid_denominator=denominator,
                majority_threshold=threshold, allocations=tuple(allocations),
                winner=None, eliminated=eliminated, note=note,
            )
        )
        standing.remove(eliminated)

        if not standing:
            frozen = True
            # 全员淘汰且无人过半：把冻结结论并入最后一轮记录，保证可复演
            last = rounds[-1]
            rounds[-1] = RoundRecord(
                round=last.round,
                standing=last.standing,
                tallies=last.tallies,
                exhausted=last.exhausted,
                valid_denominator=last.valid_denominator,
                majority_threshold=last.majority_threshold,
                allocations=last.allocations,
                winner=None,
                eliminated=last.eliminated,
                note=last.note + "所有候选人均被淘汰且无人过半，冻结本次委任。",
            )
            break

    result_hash = digest(
        {
            "season": season,
            "seal_fingerprint": seal.fingerprint,
            "rounds": [_round_to_dict(r) for r in rounds],
            "winner": winner,
            "frozen": frozen,
        }
    )
    return ElectionResult(
        season=season,
        registry=registry,
        seal=seal,
        winner=winner,
        frozen=frozen,
        rounds=tuple(rounds),
        result_hash=result_hash,
    )


def _highest_standing(
    ranking: tuple[str, ...], standing: set[str]
) -> tuple[str | None, int | None]:
    for index, cid in enumerate(ranking):
        if cid in standing:
            return cid, index
    return None, None


def _ballot_order_key(loc: LocatedBallot) -> tuple[int, int, str]:
    return loc.height, loc.position, loc.signed.signer


class ElectionError(Exception):
    """选举相关错误基类。"""


class FrozenElection(ElectionError):
    """委任冻结，不存在胜选者。"""
