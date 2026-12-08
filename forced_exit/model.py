"""领域模型与枚举：压力表、具名仓簿、付款单、托管柜记录与运行态台账。"""
from __future__ import annotations

from dataclasses import dataclass, field, asdict
from enum import Enum
from typing import Any, Optional


class Side(str, Enum):
    LONG = "LONG"   # 平仓为现金流入，符号 +1
    SHORT = "SHORT"  # 平仓为现金流出（买回），符号 -1

    @property
    def sign(self) -> int:
        return 1 if self is Side.LONG else -1


class CommitMode(str, Enum):
    ITEM = "ITEM"      # 逐项承诺：每出一腿后重算，已入账现金按到期单先冲不可延义务
    BATCH = "BATCH"    # 整批预授权：批次所有腿一起核销才释放现金


class ReceiptState(str, Enum):
    CONFIRMED = "CONFIRMED"  # 独立到账回执已到、款真正走到账页
    MISSING = "MISSING"      # 应有回执但缺失（不得记全额已办）


class UnitKind(str, Enum):
    SINGLE = "SINGLE"    # 独立单腿头寸
    COMBO = "COMBO"      # 合同不可拆（或估值组合）单元


class UnitStatus(str, Enum):
    PLANNED = "PLANNED"
    VALUED = "VALUED"
    SELECTED = "SELECTED"
    BLOCKED = "BLOCKED"            # 凭据/质押硬约束不可释放
    WAITING_RECEIPT = "WAITING_RECEIPT"  # 组合缺边回执
    READY = "READY"                # 条件齐备待核销


class OrderStatus(str, Enum):
    PLANNED = "PLANNED"
    DELIVERED = "DELIVERED"        # 交割回执齐备（腿已交付）
    WRITTEN_OFF = "WRITTEN_OFF"    # 已核销/退出记账
    WAITING_RECEIPT = "WAITING_RECEIPT"
    BLOCKED = "BLOCKED"


class PaymentStatus(str, Enum):
    UNPAID = "UNPAID"
    PAID = "PAID"
    PARTIAL = "PARTIAL"
    ARREARS = "ARREARS"        # 已过截止、按所选路线承诺记欠款
    PENDING = "PENDING"        # 回执/确认缺失，待确认


class ShortfallKind(str, Enum):
    ARREARS = "ARREARS"
    PENDING = "PENDING"


class ShortfallStatus(str, Enum):
    OPEN = "OPEN"
    CURED = "CURED"        # 欠款已按承诺补付
    RESOLVED = "RESOLVED"  # 待确认事项落实后结清


@dataclass
class PriceQuote:
    instrument: str
    net_unit: float
    source: str               # APPROVED / SOURCE_CORRECTION / REVIEWER
    source_id: str = ""
    note: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class Position:
    leg_id: str
    customer_id: str
    instrument: str
    name: str
    quantity: float
    side: Side = Side.LONG
    portfolio_id: Optional[str] = None
    combo_id: Optional[str] = None

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d["side"] = self.side.value
        return d


@dataclass
class Combo:
    combo_id: str
    customer_id: str
    contract_id: str
    title: str
    splittable: bool
    leg_ids: list[str]
    source: str = "BOOK"  # BOOK / SCENARIO_OVERLAY

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class Portfolio:
    portfolio_id: str
    title: str
    leg_ids: list[str]
    offsetting: bool = True

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class Obligation:
    obligation_id: str
    customer_id: str
    title: str
    amount: float
    due_cell: int
    deferrable: bool = False
    source: str = "approved-payment-order"
    corrected_from: Optional[float] = None
    correction_id: Optional[str] = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class Credential:
    leg_id: str
    account_ref: str
    available: bool
    note: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class Pledge:
    pledge_id: str
    leg_id: str
    pledgee: str
    since: str
    releasable: bool = False
    source: str = "CUSTODIAN"   # CUSTODIAN / REVIEWER
    recorded_by: str = ""
    note: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class Receipt:
    receipt_id: str
    leg_id: str
    cell: int
    amount: float
    state: ReceiptState = ReceiptState.CONFIRMED
    receipt_no: Optional[str] = None
    expected_receipt_no: Optional[str] = None
    note: str = ""
    injected: bool = False

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d["state"] = self.state.value
        return d


@dataclass
class Correction:
    correction_id: str
    kind: str            # price / obligation
    value: float
    old_value: Optional[float]
    source_file: str
    source_title: str
    recorded_at: str
    authority: str
    reason: str
    target_instrument: Optional[str] = None
    target_id: Optional[str] = None
    field: str = "net_unit"

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class CustodianProfile:
    custodian_id: str
    name: str
    desk_note: str
    credentials: dict[str, Credential] = field(default_factory=dict)
    pledges: list[Pledge] = field(default_factory=list)
    receipts: list[Receipt] = field(default_factory=list)

    def blocking_pledge(self, leg_id: str) -> Optional[Pledge]:
        for p in self.pledges:
            if p.leg_id == leg_id and not p.releasable:
                return p
        return None

    def is_releasable(self, leg_id: str) -> bool:
        cred = self.credentials.get(leg_id)
        if cred is None or not cred.available:
            return False
        return self.blocking_pledge(leg_id) is None

    def to_dict(self) -> dict[str, Any]:
        return {
            "custodian_id": self.custodian_id,
            "name": self.name,
            "desk_note": self.desk_note,
            "credentials": {k: v.to_dict() for k, v in self.credentials.items()},
            "pledges": [p.to_dict() for p in self.pledges],
            "receipts": [r.to_dict() for r in self.receipts],
        }


# ----------------------------- 运行态台账记录 -----------------------------

@dataclass
class LedgerEntry:
    entry_id: str
    cell: int
    kind: str          # POST / HOLD / RELEASE / APPLY
    amount: float
    free_balance: float
    held_balance: float
    ref: str = ""
    note: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class PaymentAllocation:
    cell: int
    amount: float
    order_ref: str
    note: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class PaymentRecord:
    obligation_id: str
    due_cell: int
    amount_due: float
    amount_paid: float = 0.0
    status: PaymentStatus = PaymentStatus.UNPAID
    allocations: list[PaymentAllocation] = field(default_factory=list)
    paid_cell: Optional[int] = None
    late: bool = False
    shortfall_id: Optional[str] = None

    @property
    def balance(self) -> float:
        return round(self.amount_due - self.amount_paid, 10)

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d["status"] = self.status.value
        d["balance"] = self.balance
        return d


@dataclass
class ExitOrder:
    order_id: str
    route_id: str
    unit_id: str
    unit_kind: UnitKind
    title: str
    leg_ids: list[str]
    mode: CommitMode
    batch_id: Optional[str]
    status: OrderStatus = OrderStatus.PLANNED
    created_cell: int = 0
    delivered_cell: Optional[int] = None
    written_off_cell: Optional[int] = None
    receipt_refs: dict[str, str] = field(default_factory=dict)
    events: list[dict[str, Any]] = field(default_factory=list)

    def add_event(self, cell: int, kind: str, detail: str) -> None:
        self.events.append({"cell": cell, "kind": kind, "detail": detail})

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d["unit_kind"] = self.unit_kind.value
        d["mode"] = self.mode.value
        d["status"] = self.status.value
        return d


@dataclass
class ShortfallRecord:
    shortfall_id: str
    obligation_id: str
    customer_id: str
    amount: float
    kind: ShortfallKind
    status: ShortfallStatus = ShortfallStatus.OPEN
    opened_cell: int = 0
    expected_cure_cell: Optional[int] = None
    cured_cell: Optional[int] = None
    cured_amount: float = 0.0
    reason: str = ""
    route_id: str = ""
    commitment: str = ""
    history: list[dict[str, Any]] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d["kind"] = self.kind.value
        d["status"] = self.status.value
        return d


@dataclass
class ReceiptGap:
    gap_id: str
    leg_id: str
    unit_id: str
    expected_cell: int
    detail: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)
