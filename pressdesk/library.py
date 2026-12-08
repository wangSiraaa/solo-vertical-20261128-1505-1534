"""分馆原稿袋：封袋、保密级别、当日保密约与只增借还台账。

每份原稿袋只有一份。一个工单点的几个袋必须一次齐交（原子），
已借出的袋不能用另一袋顶替；只有本次胜选者本人、在该馆获准的保密级别内、
且持当日有效保密约时，才能实际签收。归还后原始借用与之后的新选举仍分别可查。
"""

from __future__ import annotations

from dataclasses import dataclass

from .crypto import PublicKey, SigningKey, canonical_json, digest
from .election import Credential

# --- 保密级别：数字越大，级别越高 -------------------------------------------


@dataclass(frozen=True)
class Bag:
    bag_id: str
    title: str
    branch_id: str
    required_level: int  # 借阅所需最低保密级别

    def to_dict(self) -> dict:
        return {
            "bag_id": self.bag_id,
            "title": self.title,
            "branch_id": self.branch_id,
            "required_level": self.required_level,
        }


@dataclass(frozen=True)
class Clearance:
    """校对员在某分馆获准的保密级别。"""

    proofreader_id: str
    branch_id: str
    level: int

    def to_dict(self) -> dict:
        return {
            "proofreader_id": self.proofreader_id,
            "branch_id": self.branch_id,
            "level": self.level,
        }


@dataclass(frozen=True)
class NDA:
    """校对员当日签署的保密约，级别须覆盖所借袋，按日有效。"""

    proofreader_id: str
    branch_id: str
    level: int  # 本约覆盖的最高保密级别
    date: str  # ISO 日期 YYYY-MM-DD
    signature: bytes

    def signing_payload(self) -> bytes:
        return canonical_json(
            {
                "type": "pressdesk.nda",
                "proofreader_id": self.proofreader_id,
                "branch_id": self.branch_id,
                "level": self.level,
                "date": self.date,
            }
        )

    def covers(self, required_level: int) -> bool:
        return self.level >= required_level

    def to_dict(self) -> dict:
        return {
            "proofreader_id": self.proofreader_id,
            "branch_id": self.branch_id,
            "level": self.level,
            "date": self.date,
            "signature": self.signature.hex(),
        }


# --- 借还台账 ----------------------------------------------------------------


@dataclass(frozen=True)
class LoanRecord:
    loan_id: str
    season: str
    branch_id: str
    proofreader_id: str
    credential_hash: str
    bag_ids: tuple[str, ...]
    work_order_id: str
    date: str
    returned_at: str | None
    signature: bytes  # 领件人实际签收签名
    loan_hash: str

    def signing_body(self) -> dict:
        """领件人签收时覆盖的规范载荷（不含签名本身），供第三方验签。"""
        return {
            "type": "pressdesk.loan",
            "loan_id": self.loan_id,
            "season": self.season,
            "branch_id": self.branch_id,
            "proofreader_id": self.proofreader_id,
            "credential_hash": self.credential_hash,
            "bag_ids": list(self.bag_ids),
            "work_order_id": self.work_order_id,
            "date": self.date,
        }

    def to_dict(self) -> dict:
        return {
            "loan_id": self.loan_id,
            "season": self.season,
            "branch_id": self.branch_id,
            "proofreader_id": self.proofreader_id,
            "credential_hash": self.credential_hash,
            "bag_ids": list(self.bag_ids),
            "work_order_id": self.work_order_id,
            "date": self.date,
            "returned_at": self.returned_at,
            "signature": self.signature.hex(),
            "loan_hash": self.loan_hash,
        }


@dataclass(frozen=True)
class PickupSignature:
    """一次实际领件的签收证据（题面要求可查实际领件签名）。"""

    loan_id: str
    work_order_id: str
    proofreader_id: str
    bag_ids: tuple[str, ...]
    date: str
    signature: bytes
    loan_hash: str


@dataclass(frozen=True)
class BagPreview:
    bag: Bag
    available: bool
    blocker: str | None  # 不可给的原因；可给为 None


# --- 工单与错误 --------------------------------------------------------------


@dataclass(frozen=True)
class WorkOrder:
    work_order_id: str
    branch_id: str
    bag_ids: tuple[str, ...]  # 必须一次齐交


class LibraryError(Exception):
    """分馆业务错误基类。"""


class FulfillmentDenied(LibraryError):
    """工单被拒，附带逐条原因；不发生任何袋的状态变更。"""

    def __init__(self, reasons: list[str]):
        self.reasons = reasons
        super().__init__("；".join(reasons))


# --- 分馆 --------------------------------------------------------------------


class BranchLibrary:
    def __init__(self, branch_id: str):
        self.branch_id = branch_id
        self._bags: dict[str, Bag] = {}
        self._clearances: dict[str, Clearance] = {}
        self._ndas: dict[tuple[str, str], NDA] = {}  # (proofreader, date) -> NDA
        self._loans: list[LoanRecord] = []

    # 馆藏与授权登记 ----------------------------------------------------------

    def register_bag(self, bag: Bag) -> None:
        if bag.branch_id != self.branch_id:
            raise LibraryError(f"袋 {bag.bag_id} 不属于分馆 {self.branch_id}")
        if bag.bag_id in self._bags:
            raise LibraryError(f"袋 {bag.bag_id} 已登记，每份原稿只封一袋")
        self._bags[bag.bag_id] = bag

    def grant_clearance(self, clearance: Clearance) -> None:
        if clearance.branch_id != self.branch_id:
            raise LibraryError("保密级别登记的分馆不符")
        self._clearances[clearance.proofreader_id] = clearance

    def sign_nda(self, nda: NDA, signer: SigningKey) -> None:
        if nda.branch_id != self.branch_id:
            raise LibraryError("保密约所属分馆不符")
        if signer.public_key.id != nda.proofreader_id:
            raise LibraryError("保密约必须由校对员本人密钥签署")
        if not signer.public_key.verify(nda.signing_payload(), nda.signature):
            raise LibraryError("保密约签名核验失败")
        self._ndas[(nda.proofreader_id, nda.date)] = nda

    # 查询 --------------------------------------------------------------------

    def active_loans(self) -> tuple[LoanRecord, ...]:
        return tuple(loan for loan in self._loans if loan.returned_at is None)

    def _is_available(self, bag_id: str) -> bool:
        return not any(bag_id in loan.bag_ids and loan.returned_at is None
                       for loan in self._loans)

    def loan_history(self, proofreader_id: str | None = None) -> tuple[LoanRecord, ...]:
        if proofreader_id is None:
            return tuple(self._loans)
        return tuple(
            loan for loan in self._loans if loan.proofreader_id == proofreader_id
        )

    def pickup_signatures(self) -> tuple[PickupSignature, ...]:
        return tuple(
            PickupSignature(
                loan_id=loan.loan_id,
                work_order_id=loan.work_order_id,
                proofreader_id=loan.proofreader_id,
                bag_ids=loan.bag_ids,
                date=loan.date,
                signature=loan.signature,
                loan_hash=loan.loan_hash,
            )
            for loan in self._loans
        )

    def preview_for(
        self, credential: Credential, authority: PublicKey, date: str
    ) -> tuple[BagPreview, ...]:
        """持凭证看本馆能给她什么：逐袋给出可用性与阻挡原因，不改变状态。"""
        self._require_valid_credential(credential, authority)
        previews: list[BagPreview] = []
        for bag in sorted(self._bags.values(), key=lambda b: b.bag_id):
            blocker = self._bag_blocker(bag, credential, date)
            previews.append(BagPreview(bag=bag, available=blocker is None, blocker=blocker))
        return tuple(previews)

    # 领件（原子工单）---------------------------------------------------------

    def fulfill(
        self,
        work_order: WorkOrder,
        credential: Credential,
        authority: PublicKey,
        signer: SigningKey,
        date: str,
    ) -> LoanRecord:
        reasons: list[str] = []

        # 1) 凭证本身合法且确为本次胜选者
        cred_problem = self._credential_problem(credential, authority)
        if cred_problem:
            raise FulfillmentDenied([cred_problem])

        if work_order.branch_id != self.branch_id:
            reasons.append(f"工单 {work_order.work_order_id} 不属于本馆 {self.branch_id}")

        if not work_order.bag_ids:
            reasons.append(f"工单 {work_order.work_order_id} 未点任何原稿袋")
        if len(work_order.bag_ids) != len(set(work_order.bag_ids)):
            reasons.append(f"工单 {work_order.work_order_id} 存在重复袋号，每袋只有一份")

        # 2) 逐袋核验；任何一袋不过，整张工单拒绝（原子，不顶袋）
        resolved_bags: list[Bag] = []
        for bag_id in work_order.bag_ids:
            bag = self._bags.get(bag_id)
            if bag is None:
                reasons.append(f"原稿袋 {bag_id} 不在本馆馆藏")
                continue
            resolved_bags.append(bag)
            if not self._is_available(bag_id):
                reasons.append(f"原稿袋 {bag_id} 已被合法借出，独一份且不得以他袋顶替")
                continue
            blocker = self._bag_blocker(bag, credential, date)
            if blocker:
                reasons.append(blocker)

        if signer.public_key.id != credential.winner:
            reasons.append("签收密钥与胜选者身份不符，必须本人签收")

        if reasons:
            raise FulfillmentDenied(reasons)

        # 3) 全部通过：领件人对工单签收，一次齐交
        loan_id = f"loan-{len(self._loans) + 1:04d}"
        pending = LoanRecord(
            loan_id=loan_id,
            season=credential.season,
            branch_id=self.branch_id,
            proofreader_id=credential.winner,
            credential_hash=credential.result_hash,
            bag_ids=tuple(work_order.bag_ids),
            work_order_id=work_order.work_order_id,
            date=date,
            returned_at=None,
            signature=b"",
            loan_hash="",
        )
        signature = signer.sign(canonical_json(pending.signing_body()))
        loan_hash = digest({**pending.signing_body(), "signature": signature.hex()})
        record = LoanRecord(
            loan_id=pending.loan_id,
            season=pending.season,
            branch_id=pending.branch_id,
            proofreader_id=pending.proofreader_id,
            credential_hash=pending.credential_hash,
            bag_ids=pending.bag_ids,
            work_order_id=pending.work_order_id,
            date=pending.date,
            returned_at=None,
            signature=signature,
            loan_hash=loan_hash,
        )
        self._loans.append(record)
        return record

    def return_bags(self, loan_id: str, returned_at: str) -> LoanRecord:
        for index, loan in enumerate(self._loans):
            if loan.loan_id != loan_id:
                continue
            if loan.returned_at is not None:
                raise LibraryError(f"借出 {loan_id} 已于 {loan.returned_at} 归还")
            updated = LoanRecord(
                loan_id=loan.loan_id,
                season=loan.season,
                branch_id=loan.branch_id,
                proofreader_id=loan.proofreader_id,
                credential_hash=loan.credential_hash,
                bag_ids=loan.bag_ids,
                work_order_id=loan.work_order_id,
                date=loan.date,
                returned_at=returned_at,
                signature=loan.signature,
                loan_hash=loan.loan_hash,
            )
            self._loans[index] = updated
            return updated
        raise LibraryError(f"找不到借出记录 {loan_id}")

    # 内部规则 ----------------------------------------------------------------

    def _require_valid_credential(
        self, credential: Credential, authority: PublicKey
    ) -> None:
        problem = self._credential_problem(credential, authority)
        if problem:
            raise LibraryError(problem)

    def _credential_problem(
        self, credential: Credential, authority: PublicKey
    ) -> str | None:
        if not credential.verify(authority):
            return "选举凭证签名无效或主持机构不符"
        return None

    def _bag_blocker(
        self, bag: Bag, credential: Credential, date: str
    ) -> str | None:
        clearance = self._clearances.get(credential.winner)
        if clearance is None or clearance.level < bag.required_level:
            granted = clearance.level if clearance else None
            return (
                f"原稿袋 {bag.bag_id} 需 {bag.required_level} 级，"
                f"{credential.winner} 在本馆获准级别 {granted}，无权签收"
            )
        nda = self._ndas.get((credential.winner, date))
        if nda is None:
            return f"原稿袋 {bag.bag_id}：{credential.winner} 当日（{date}）未签保密约"
        if not nda.covers(bag.required_level):
            return (
                f"原稿袋 {bag.bag_id} 需 {bag.required_level} 级，"
                f"当日保密约仅覆盖 {nda.level} 级，级别不足"
            )
        return None
