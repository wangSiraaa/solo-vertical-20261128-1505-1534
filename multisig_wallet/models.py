"""领域模型：操作、提案、确认记录、范围同意。

操作只有三类（题面：币种授权、转账、撤销剩余额度）：

* ``AllowOp``  —— allow，给供应方设置累积可提上限（授权额，不立刻划账）；
* ``PayOp``    —— pay，立刻从钱包余额划账；
* ``RevokeOp`` —— revoke，把某供应方某币种的剩余授权额度收回钱包。

全部金额使用整数最小单位，避免浮点复演分歧。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, List

from .canonical import canonical, digest


@dataclass(frozen=True)
class AllowOp:
    """币种授权：把 payee 在 currency 上的累积可提上限设为 amount。"""

    kind: str = field(default="allow", init=False)
    payee: str
    currency: str
    amount: int

    def to_tuple(self) -> list:
        return ["allow", self.payee, self.currency, self.amount]

    def pretty(self) -> str:
        return f"allow {self.payee} {self.currency} {self.amount}"


@dataclass(frozen=True)
class PayOp:
    """转账：立刻向 payee 划出 amount 个 currency。"""

    kind: str = field(default="pay", init=False)
    payee: str
    currency: str
    amount: int

    def to_tuple(self) -> list:
        return ["pay", self.payee, self.currency, self.amount]

    def pretty(self) -> str:
        return f"pay {self.payee} {self.currency} {self.amount}"


@dataclass(frozen=True)
class RevokeOp:
    """撤销剩余额度：收回 payee 在 currency 上尚未提取的授权。"""

    kind: str = field(default="revoke", init=False)
    payee: str
    currency: str

    def to_tuple(self) -> list:
        return ["revoke", self.payee, self.currency]

    def pretty(self) -> str:
        return f"revoke {self.payee} {self.currency}"


Operation = AllowOp | PayOp | RevokeOp


def op_from_tuple(t: list) -> Operation:
    """从 fixture 风格的元组还原操作。"""
    kind = t[0]
    if kind == "allow":
        return AllowOp(payee=t[1], currency=t[2], amount=int(t[3]))
    if kind == "pay":
        return PayOp(payee=t[1], currency=t[2], amount=int(t[3]))
    if kind == "revoke":
        return RevokeOp(payee=t[1], currency=t[2])
    raise ValueError(f"未知操作类型: {t!r}")


def payop_from_tuple(t: list) -> PayOp:
    """从 ["pay", payee, currency, amount] 还原转账操作。"""
    op = op_from_tuple(t)
    if not isinstance(op, PayOp):
        raise ValueError(f"期望 pay 元组，得到 {t!r}")
    return op


def ops_to_tuples(ops: List[Operation]) -> list:
    return [op.to_tuple() for op in ops]


def ops_from_tuples(rows: list) -> List[Operation]:
    return [op_from_tuple(r) for r in rows]


@dataclass(frozen=True)
class Proposal:
    """一份明确的操作序列提案，含前置条件与可独立重试的批号。

    precondition 是提案创建高度上的链状态摘要（余额、授权、冻结的哈希），
    执行前必须仍然吻合，否则整批不落链，用同一批号稍后重试。
    """

    batch: str
    created_height: int
    ops: List[Operation]
    precondition: str
    required_policy: str | None = None  # 封存路线锁定第一份批准时的政策

    def body(self) -> dict[str, Any]:
        """参与封存哈希的提案体。"""
        return {
            "batch": self.batch,
            "at": self.created_height,
            "ops": ops_to_tuples(self.ops),
            "precondition": self.precondition,
        }

    def seal_hash(self) -> str:
        return digest(self.body())

    def pretty_ops(self) -> str:
        return "; ".join(op.pretty() for op in self.ops)


@dataclass(frozen=True)
class Confirmation:
    """虚构确认记录：成员在某高度按某政策版本对某封存哈希的同意。

    prev_hash 把同一批号的确认串成哈希链，任一条被替换都会断链，
    因而每条同意都能脱离工作站独立追查。
    """

    height: int
    member: str
    batch: str
    policy: str
    seal: str
    tag: str            # HMAC-SHA256，虚构签名
    prev_hash: str       # 上一条确认的摘要，第一条用全零
    weight: int          # 记录签署当下政策赋予该成员的权重

    def record(self) -> dict[str, Any]:
        return {
            "height": self.height,
            "member": self.member,
            "batch": self.batch,
            "policy": self.policy,
            "seal": self.seal,
            "tag": self.tag,
            "prev_hash": self.prev_hash,
            "weight": self.weight,
        }

    def hash(self) -> str:
        return digest(self.record())

    def to_tuple_line(self) -> list:
        # fixture 风格的精简行（高度、成员、批号、政策）
        return [self.height, self.member, self.batch, self.policy]


@dataclass(frozen=True)
class ScopedConsent:
    """范围批准：同意被限定在余额区间、特定操作与有界替代收款单内。

    * payee/currency 锁定一笔授权；allow_band 是可复演的授权金额闭区间；
    * also_pay 是成员同时批准的固定转账；
    * balance_band 是执行时钱包该币种余额必须落入的闭区间；
    * alternatives 是有界替代收款单（允许的 (收款方, 币种) 组合）。
    """

    member: str
    policy: str
    height: int
    payee: str
    currency: str
    allow_band: tuple[int, int]
    batch: str = ""
    also_pay: PayOp | None = None
    balance_band: tuple[int, int] | None = None
    alternatives: tuple[tuple[str, str], ...] = ()
    tag: str = ""
    prev_hash: str = ""

    def record(self) -> dict[str, Any]:
        return {
            "batch": self.batch,
            "member": self.member,
            "policy": self.policy,
            "height": self.height,
            "payee": self.payee,
            "currency": self.currency,
            "allow_band": list(self.allow_band),
            "also_pay": self.also_pay.to_tuple() if self.also_pay else None,
            "balance_band": list(self.balance_band) if self.balance_band else None,
            "alternatives": [list(a) for a in self.alternatives],
            "tag": self.tag,
            "prev_hash": self.prev_hash,
        }

    def hash(self) -> str:
        return digest(self.record())

    def canonical_bytes(self) -> bytes:
        body = dict(self.record())
        body.pop("tag", None)
        body.pop("prev_hash", None)
        return canonical(body)
