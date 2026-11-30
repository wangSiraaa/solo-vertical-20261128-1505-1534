"""路线二：范围批准。

成员不封存固定金额，而是把同意限定在：

* 可复演的授权金额闭区间 allow_band 与执行时余额闭区间 balance_band；
* 特定操作（固定的 also_pay 转账）；
* 有界替代收款单 alternatives（允许的 (收款方, 币种) 组合）。

执行者在执行高度拿“当前政策”重核：成员是否仍在册、权重是否仍够阈值，
并把候选操作序列逐一套进每一项批准。共同金额区间取所有批准的交集；
落在交集内的签后补单可以办，越界补单只退回相应提案、链上不动。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from .canonical import short
from .ledger import Ledger
from .models import AllowOp, Operation, PayOp, Proposal, RevokeOp, ScopedConsent, payop_from_tuple
from .policy import PolicyBook
from .signing import KeyStore, consent_message

GENESIS_PREV = "0" * 64


@dataclass(frozen=True)
class ReturnedProposal:
    """被退回的补单：只退提案，不产生任何链上操作。"""

    ref: str
    op: list
    reason: str
    at_height: int

    def to_dict(self) -> dict[str, Any]:
        return {
            "ref": self.ref,
            "op": self.op,
            "reason": self.reason,
            "at_height": self.at_height,
            "returned": True,
        }


@dataclass
class ConsentCheck:
    member: str
    ok: bool
    detail: str


@dataclass
class ExecutionPlan:
    batch: str
    height: int
    current_policy: str
    quorum: int
    weight_valid: int
    common_band: tuple[int, int] | None
    consent_checks: list[ConsentCheck]
    executable: list[Operation] = field(default_factory=list)
    returned: list[ReturnedProposal] = field(default_factory=list)

    @property
    def approved(self) -> bool:
        return (
            self.weight_valid >= self.quorum
            and all(c.ok for c in self.consent_checks)
            and bool(self.executable)
        )

    def explain(self) -> dict[str, Any]:
        return {
            "batch": self.batch,
            "height": self.height,
            "current_policy": self.current_policy,
            "quorum": self.quorum,
            "weight_valid": self.weight_valid,
            "common_band": list(self.common_band) if self.common_band else None,
            "consent_checks": [
                {"member": c.member, "ok": c.ok, "detail": c.detail}
                for c in self.consent_checks
            ],
            "executable_ops": [op.to_tuple() for op in self.executable],
            "returned_proposals": [r.to_dict() for r in self.returned],
            "approved": self.approved,
        }


class ScopedRoute:
    def __init__(self, book: PolicyBook, ledger: Ledger, keys: KeyStore):
        self.book = book
        self.ledger = ledger
        self.keys = keys
        # batch -> 按签署顺序排列的范围同意
        self.consents: dict[str, list[ScopedConsent]] = {}

    # ---- 范围同意 -------------------------------------------------------

    def add_consent(
        self,
        batch: str,
        member: str,
        payee: str,
        currency: str,
        allow_band: tuple[int, int],
        height: int,
        also_pay: PayOp | None = None,
        balance_band: tuple[int, int] | None = None,
        alternatives: tuple[tuple[str, str], ...] = (),
    ) -> ScopedConsent:
        policy = self.book.at(height)
        if not policy.is_member(member):
            raise PermissionError(
                f"{member} 在高度 {height} 的政策 {policy.version} 下无角色，不能签同意"
            )
        prev = (
            self.consents[batch][-1].hash()
            if self.consents.get(batch)
            else GENESIS_PREV
        )
        draft = ScopedConsent(
            batch=batch,
            member=member,
            policy=policy.version,
            height=height,
            payee=payee,
            currency=currency,
            allow_band=(int(allow_band[0]), int(allow_band[1])),
            also_pay=also_pay,
            balance_band=balance_band,
            alternatives=tuple(alternatives),
            prev_hash=prev,
        )
        tag = self.keys.sign(member, consent_message(draft.record()))
        signed = ScopedConsent(
            batch=batch,
            member=draft.member,
            policy=draft.policy,
            height=draft.height,
            payee=draft.payee,
            currency=draft.currency,
            allow_band=draft.allow_band,
            also_pay=draft.also_pay,
            balance_band=draft.balance_band,
            alternatives=draft.alternatives,
            tag=tag,
            prev_hash=prev,
        )
        self.consents.setdefault(batch, []).append(signed)
        return signed

    def verify_consent(self, consent: ScopedConsent) -> bool:
        return self.keys.verify(
            consent.member, consent_message(consent.record()), consent.tag
        )

    def rebind_band(
        self, member: str, new_band: tuple[int, int], height: int
    ) -> ScopedConsent:
        """成员在签名后缩小/调整自己的金额区间（柜员送来变更时）。

        原地替换该成员的同意并重新签名，确认链位置与 prev_hash 不变，
        其他成员的链接因此不受影响；执行时仍按新区间重核。
        """
        for batch, chain in self.consents.items():
            for idx, old in enumerate(chain):
                if old.member != member:
                    continue
                prev = chain[idx - 1].hash() if idx > 0 else GENESIS_PREV
                if old.prev_hash != prev:
                    raise PermissionError("确认链已断裂，不能换绑")
                draft = ScopedConsent(
                    batch=batch,
                    member=old.member,
                    policy=self.book.at(height).version,
                    height=height,
                    payee=old.payee,
                    currency=old.currency,
                    allow_band=(int(new_band[0]), int(new_band[1])),
                    also_pay=old.also_pay,
                    balance_band=old.balance_band,
                    alternatives=old.alternatives,
                    prev_hash=old.prev_hash,
                )
                tag = self.keys.sign(
                    member, consent_message(draft.record())
                )
                fresh = ScopedConsent(
                    **{**draft.__dict__, "tag": tag}
                )
                chain[idx] = fresh
                return fresh
        raise KeyError(f"找不到成员 {member} 的范围同意")

    def import_consent(self, record: dict[str, Any]) -> ScopedConsent:
        """从另一工作站的交接文件导入一份范围同意并验签、接链。"""
        batch = record["batch"]
        consent = ScopedConsent(
            batch=batch,
            member=record["member"],
            policy=record["policy"],
            height=record["height"],
            payee=record["payee"],
            currency=record["currency"],
            allow_band=tuple(record["allow_band"]),
            also_pay=payop_from_tuple(record["also_pay"]) if record.get("also_pay") else None,
            balance_band=(
                tuple(record["balance_band"]) if record.get("balance_band") else None
            ),
            alternatives=tuple(tuple(a) for a in record.get("alternatives", [])),
            tag=record["tag"],
            prev_hash=record["prev_hash"],
        )
        if not self.verify_consent(consent):
            raise PermissionError(
                f"导入的 {consent.member} 范围同意标签验不过，拒绝接力"
            )
        chain = self.consents.setdefault(batch, [])
        if any(c.member == consent.member for c in chain):
            raise PermissionError(f"{consent.member} 的同意已在本站批次内")
        # 同站追加的确认必须严格接 prev_hash 链；
        # 跨站独立出具的首条同意允许以 GENESIS_PREV 起链，标签独立可验
        if chain and consent.prev_hash != chain[-1].hash():
            if consent.prev_hash != GENESIS_PREV:
                raise PermissionError(
                    f"{consent.member} 的范围同意与本站确认链接不上，拒绝接力"
                )
        chain.append(consent)
        return consent

    # ---- 范围判定 -------------------------------------------------------

    @staticmethod
    def _band_intersect(
        bands: list[tuple[int, int]],
    ) -> tuple[int, int] | None:
        lo = max(b[0] for b in bands)
        hi = min(b[1] for b in bands)
        return (lo, hi) if lo <= hi else None

    def _permit(self, c: ScopedConsent, op: Operation) -> bool:
        if isinstance(op, AllowOp):
            same = (op.payee, op.currency) == (c.payee, c.currency)
            # 有界替代收款单：收款方/币种可替代，但金额仍须落在批准区间内
            alt = (op.payee, op.currency) in c.alternatives
            if not (same or alt):
                return False
            return c.allow_band[0] <= op.amount <= c.allow_band[1]
        if isinstance(op, PayOp):
            return c.also_pay is not None and op == c.also_pay
        if isinstance(op, RevokeOp):
            return (op.payee, op.currency) == (c.payee, c.currency)
        return False

    def evaluate(
        self,
        proposal: Proposal,
        candidates: list[tuple[str, Operation]],
        height: int,
    ) -> ExecutionPlan:
        """把候选操作（带补单编号）套进每一项批准，产出执行计划。

        candidates 元素为 (补单编号, 操作)；基础操作编号即批号本身。
        """
        consents = self.consents.get(proposal.batch, [])
        current = self.book.at(height)

        # 1) 当前政策重核：中途被换掉的成员，其同意隔离不计权
        valid: list[ScopedConsent] = []
        checks: list[ConsentCheck] = []
        for c in consents:
            if not current.is_member(c.member):
                checks.append(
                    ConsentCheck(
                        c.member, False,
                        f"当前政策 {current.version} 已无此成员，同意隔离",
                    )
                )
                continue
            if not self.verify_consent(c):
                checks.append(ConsentCheck(c.member, False, "同意标签验不过"))
                continue
            valid.append(c)
            checks.append(
                ConsentCheck(
                    c.member, True,
                    f"在册（{current.version} 权重 {current.weight_of(c.member)}）",
                )
            )
        weight = sum(current.weight_of(c.member) for c in valid)

        plan = ExecutionPlan(
            batch=proposal.batch,
            height=height,
            current_policy=current.version,
            quorum=current.quorum,
            weight_valid=weight,
            common_band=None,
            consent_checks=checks,
        )
        if not valid:
            plan.returned.extend(
                ReturnedProposal(ref, op.to_tuple(), "无有效批准", height)
                for ref, op in candidates
            )
            return plan

        # 2) 共同金额区间（同币种授权区间的交集）
        bands = [c.allow_band for c in valid]
        plan.common_band = self._band_intersect(bands)

        # 3) 余额区间重核
        for c in valid:
            if c.balance_band is not None:
                bal = self.ledger.balances.get(c.currency, 0)
                if not (c.balance_band[0] <= bal <= c.balance_band[1]):
                    plan.consent_checks.append(
                        ConsentCheck(
                            c.member, False,
                            f"余额 {bal} 落在批准区间 "
                            f"[{c.balance_band[0]},{c.balance_band[1]}] 之外",
                        )
                    )

        # 4) 逐补单核对：必须满足每一项仍然有效的批准
        for ref, op in candidates:
            failures = [
                c.member for c in valid if not self._permit(c, op)
            ]
            if failures:
                reason = self._reject_reason(op, valid)
                plan.returned.append(
                    ReturnedProposal(ref, op.to_tuple(), reason, height)
                )
                continue
            # 共同金额区间只约束主收款单币种；
            # 有界替代收款单（异币种）已在上面逐成员过各自区间
            is_alternative = isinstance(op, AllowOp) and (
                op.payee, op.currency
            ) != (valid[0].payee, valid[0].currency)
            if (
                isinstance(op, AllowOp)
                and not is_alternative
                and plan.common_band is not None
            ):
                if not (
                    plan.common_band[0] <= op.amount <= plan.common_band[1]
                ):
                    plan.returned.append(
                        ReturnedProposal(
                            ref,
                            op.to_tuple(),
                            f"金额 {op.amount} 越出共同区间 "
                            f"[{plan.common_band[0]},{plan.common_band[1]}]",
                            height,
                        )
                    )
                    continue
            plan.executable.append(op)
        return plan

    @staticmethod
    def _reject_reason(op: Operation, valid: list[ScopedConsent]) -> str:
        if isinstance(op, AllowOp):
            currencies = sorted({c.currency for c in valid})
            payees = sorted({c.payee for c in valid})
            if op.currency not in currencies and not any(
                (op.payee, op.currency) in c.alternatives for c in valid
            ):
                return (
                    f"币种 {op.currency} 不在批准范围 {currencies} "
                    "或有界替代收款单内（总价相同也不接受异币补单）"
                )
            if op.payee not in payees and not any(
                (op.payee, op.currency) in c.alternatives for c in valid
            ):
                return f"收款方 {op.payee} 不在批准的收款单内"
            return "金额超出各成员批准区间的交集"
        if isinstance(op, PayOp):
            return f"转账 {op.pretty()} 不等于任何批准里固定的 also_pay"
        return "操作不在批准范围内"

    # ---- 执行 -----------------------------------------------------------

    def execute(
        self, proposal: Proposal, plan: ExecutionPlan
    ):
        if proposal.batch in self.ledger.receipts:
            return self.ledger.receipts[proposal.batch]  # 同批号幂等重试
        if not plan.approved:
            raise PermissionError(
                f"范围重核未通过（权重 {plan.weight_valid}/{plan.quorum} "
                f"或存在越界操作），只退回相应补单，整批不落链"
            )
        if proposal.precondition != self.ledger.state_hash():
            from .sealed import RetryableError

            raise RetryableError(
                f"批号 {proposal.batch} 前置条件漂移，未动账，可用同批号重试"
            )
        return self.ledger.apply_batch(
            batch=proposal.batch,
            ops=plan.executable,
            policy=plan.current_policy,
            source="scoped",
            seal=None,
        )

    # ---- 预览 -----------------------------------------------------------

    def preview(self, batch: str, height: int) -> dict[str, Any]:
        consents = self.consents.get(batch, [])
        current = self.book.at(height)
        rows = []
        for c in consents:
            rows.append(
                {
                    "member": c.member,
                    "signed_under": c.policy,
                    "at_height": c.height,
                    "payee": c.payee,
                    "currency": c.currency,
                    "allow_band": list(c.allow_band),
                    "balance_band": (
                        list(c.balance_band) if c.balance_band else None
                    ),
                    "also_pay": c.also_pay.to_tuple() if c.also_pay else None,
                    "alternatives": [list(a) for a in c.alternatives],
                    "recognized_now": current.is_member(c.member),
                    "weight_now": current.weight_of(c.member),
                    "tag": short(c.tag),
                }
            )
        bands = [c.allow_band for c in consents]
        common = self._band_intersect(bands) if bands else None
        return {
            "batch": batch,
            "route": "scoped",
            "height": height,
            "current_policy": current.version,
            "quorum": current.quorum,
            "consents": rows,
            "common_band": list(common) if common else None,
        }
