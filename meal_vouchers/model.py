"""社区餐券转换与公益店兑付 —— 领域模型。

术语对照（题目原文 -> 本模块）：
- 旧券 / 旧餐量          -> OldVoucher（一张旧券对应一份旧餐量）
- 捐款批准范围            -> DonationApproval.scope（"ALL" 面向所有会场，或限定宴席 code）
- 兑换确认记录            -> ExchangeConfirmation（两条旧号组成一次升级兑换）
- 新券（面值两份）        -> NewVoucher（含两个 PortionLot 分份来源）
- 每一份可独立花用的来源  -> PortionLot（保留 来源旧号 + 捐款编号 + 用途范围）
- 宴席 / 可交餐位 / 已领取簿 -> Banquet + CharityShop.seats_remaining + CharityShop.claims
- 转换凭据               -> NewVoucher / SplitVoucher（换发后的单份券）
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum
from typing import Any, Iterable

# 内置宴席代码；自定义宴席（如 CHILDREN / DIABETIC）通过输入登记，无需改代码。
SCOPE_ALL = "ALL"  # 捐款批准范围：面向所有会场


def now_iso() -> str:
    """返回带时区的 ISO 时间戳（测试与固定脚本可注入固定时钟）。"""
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


class VoucherError(Exception):
    """餐券业务错误基类。"""


class OldVoucherUsedError(VoucherError):
    """旧号已经参与过兑换，不可重复换。"""


class UnknownDonationError(VoucherError):
    """旧券引用了未收到批准范围的捐款编号。"""


class ConfirmationError(VoucherError):
    """兑换确认记录不合法（数量/持有人/配对等）。"""


class CredentialError(VoucherError):
    """转换凭据状态不允许该操作（已兑付/已换发等）。"""


class AlreadyClaimedError(VoucherError):
    """同一分份/凭据已在已领取簿中登记，不得重复交餐。"""


class SeatShortageError(VoucherError):
    """宴席可交餐位不足。"""


class NeedReissueError(VoucherError):
    """整券设备无法按用途兑付，需要先经可拆券设备重新出券。"""


class DeviceCapacityError(VoucherError):
    """唯一的可拆券设备班次作业额度已用尽。"""


class Disposition(str, Enum):
    """一次办理给出的结果。"""

    SERVED = "真实交餐"
    REISSUED = "换发"
    PENDING = "待补"
    REJECTED = "拒绝"


class Route(str, Enum):
    """题目给出的两种办理过程。"""

    SPLIT = "split"  # 路线一：保留每份独立来源，拆分到两种宴席
    WHOLE = "whole"  # 路线二：两份共同适用同一宴席时签整券走旧式整刷机


class EquipmentKind(str, Enum):
    WHOLE_READER = "whole_reader"  # 只会识别整张新券的旧式整刷机
    SPLIT_DEVICE = "split_device"  # 有拆分能力的柜台/设备


@dataclass(frozen=True)
class Banquet:
    """公益店独立掌握的宴席种类与餐位总量。"""

    code: str
    name: str
    seats_total: int
    custom: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {"code": self.code, "name": self.name, "seats_total": self.seats_total,
                "custom": self.custom}


@dataclass(frozen=True)
class DonationApproval:
    """捐款编号与其批准用途范围（转换窗口接收的“捐款批准范围”）。

    scope == ALL 表示面向所有会场；否则为受限宴席 code（如 ELDER / CHILDREN）。
    """

    donation_id: str
    name: str = ""
    scope: str = SCOPE_ALL
    note: str = ""

    def allows(self, banquet_code: str) -> bool:
        """该捐款的真实用途是否可用于指定宴席。"""
        return self.scope == SCOPE_ALL or self.scope == banquet_code

    def scope_label(self, banquet_names: dict[str, str] | None = None) -> str:
        if self.scope == SCOPE_ALL:
            return "所有会场（通用）"
        names = banquet_names or {}
        return f"仅限{names.get(self.scope, self.scope)}"


@dataclass(frozen=True)
class OldVoucher:
    """一张旧社区餐券，对应一份旧餐量。old_no 全局唯一、用过即废。"""

    old_no: str
    holder_id: str
    donation_id: str
    meal_portions: int = 1
    note: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {"old_no": self.old_no, "holder_id": self.holder_id,
                "donation_id": self.donation_id, "meal_portions": self.meal_portions,
                "note": self.note}


@dataclass(frozen=True)
class ExchangeConfirmation:
    """兑换确认记录：确认这两个旧号（合计两份旧餐量）升级为一张两份新券。"""

    confirmation_id: str
    old_nos: tuple[str, ...]
    holder_id: str
    confirmed_at: str = ""
    note: str = ""

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> "ExchangeConfirmation":
        return cls(
            confirmation_id=str(d["confirmation_id"]),
            old_nos=tuple(d.get("old_nos", [])),
            holder_id=str(d["holder_id"]),
            confirmed_at=str(d.get("confirmed_at", "")),
            note=str(d.get("note", "")),
        )


@dataclass
class PortionLot:
    """新券中的一个分份：永远保留它来自哪张旧券、哪笔捐款、什么用途。

    受限捐赠的用途跟随真实餐量：scope 在兑换时从捐款批准范围快照到本份，
    之后无论券如何合/拆，这份的用途都不变。
    """

    lot_id: str
    seq: int
    source_old_no: str
    donation_id: str
    scope: str  # SCOPE_ALL 或宴席 code
    consumed: bool = False

    def allows(self, banquet_code: str) -> bool:
        return self.scope == SCOPE_ALL or self.scope == banquet_code

    def purpose_code(self) -> str:
        """真实用途：受限即宴席 code，通用为 ALL。"""
        return self.scope

    def to_dict(self) -> dict[str, Any]:
        return {"lot_id": self.lot_id, "seq": self.seq,
                "source_old_no": self.source_old_no, "donation_id": self.donation_id,
                "scope": self.scope, "consumed": self.consumed}


@dataclass
class NewVoucher:
    """兑换产出的新券（面值 = len(lots) 份，合约升级后标准为 2 份）。

    kind:
      - "new_voucher"：转换窗口直接产出的整张新券；
      - "split_child"：经可拆券设备重新出券后得到的单份换发券。
    state:
      - "issued"    ：可按整券或分份办理；
      - "reissued"  ：整券已拆成 split_child，整券本身不再直接兑付；
      - "consumed"  ：所有分份均已交餐（已领取簿有记录）。
    """

    new_no: str
    holder_id: str
    lots: list[PortionLot]
    conversion_id: str
    issued_at: str = ""
    kind: str = "new_voucher"
    parent_no: str | None = None
    state: str = "issued"
    reissue_children: list[str] = field(default_factory=list)
    note: str = ""

    @property
    def face_portions(self) -> int:
        return len(self.lots)

    def active_lots(self) -> list[PortionLot]:
        return [lot for lot in self.lots if not lot.consumed]

    def common_scope(self) -> set[str]:
        """所有分份共同适用的宴席代码集合（不依赖店里宴席目录）。

        - 全部通用份 -> {SCOPE_ALL}（可去任何会场）；
        - 只有一种受限用途 R -> {R}（通用份不收窄）；
        - 存在两种不同受限用途 -> 空集（整张券无法在同一个宴席签整券）。
        """
        restricted = {lot.scope for lot in self.lots if lot.scope != SCOPE_ALL}
        if not restricted:
            return {SCOPE_ALL}
        if len(restricted) == 1:
            return set(restricted)
        return set()

    def common_banquet_codes(self, catalog_codes: Iterable[str]) -> set[str]:
        """结合公益店宴席目录，整券可共同适用的具体宴席 code。"""
        codes = set(catalog_codes)
        return {b for b in codes if all(lot.allows(b) for lot in self.lots)}

    def holder_view(self, banquet_names: dict[str, str] | None = None) -> dict[str, Any]:
        """领券人视角：只给份数与适用宴席，不含任何他人/捐款来源细节。"""
        names = banquet_names or {}

        def label(scope: str) -> str:
            return "所有会场" if scope == SCOPE_ALL else names.get(scope, scope)

        common = sorted(self.common_scope())
        return {
            "凭证号": self.new_no,
            "持有人": self.holder_id,
            "凭证类型": "换发单份券" if self.kind == "split_child" else "新面额餐券",
            "面值份数": self.face_portions,
            "当前可兑份数": len(self.active_lots()),
            "整券可共同适用宴席": [label(c) for c in common],
            "分份用途（不含捐款来源）": [
                {"份次": lot.seq, "可用于": label(lot.scope),
                 "状态": "已交餐" if lot.consumed else "可用"}
                for lot in self.lots
            ],
            "提示": "分份来源已留存；跨宴席使用需在可拆券柜台办理或先换发。",
        }

    def clerk_view(self, banquet_names: dict[str, str] | None = None,
                   donation_names: dict[str, str] | None = None) -> dict[str, Any]:
        """店员/核验视角：可验用途并查来源编号。"""
        names = banquet_names or {}
        dnames = donation_names or {}
        return {
            "凭证号": self.new_no,
            "持有人": self.holder_id,
            "凭证类型": self.kind,
            "当前状态": self.state,
            "母券号": self.parent_no,
            "兑换记录号": self.conversion_id,
            "面值份数": self.face_portions,
            "整券共同适用范围": sorted(self.common_scope()),
            "来源链（店员可查）": [
                {
                    "分份号": lot.lot_id,
                    "来源旧号": lot.source_old_no,
                    "捐款编号": lot.donation_id,
                    "捐款名称": dnames.get(lot.donation_id, ""),
                    "批准用途范围": lot.scope,
                    "实际可验用途": names.get(lot.scope, "所有会场" if lot.scope == SCOPE_ALL else lot.scope),
                    "是否已交餐": lot.consumed,
                }
                for lot in self.lots
            ],
            "换发子券": list(self.reissue_children),
        }

    def to_dict(self) -> dict[str, Any]:
        return {
            "new_no": self.new_no, "holder_id": self.holder_id,
            "conversion_id": self.conversion_id, "issued_at": self.issued_at,
            "kind": self.kind, "parent_no": self.parent_no, "state": self.state,
            "reissue_children": list(self.reissue_children), "note": self.note,
            "lots": [lot.to_dict() for lot in self.lots],
        }


@dataclass
class TableOrder:
    """一桌/一个宴席的就餐需求（订单）：在某宴席要若干份，出示某张凭据。"""

    order_id: str
    banquet_code: str
    portions: int
    credential_no: str
    equipment: str = EquipmentKind.WHOLE_READER.value
    note: str = ""

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> "TableOrder":
        return cls(
            order_id=str(d["order_id"]),
            banquet_code=str(d["banquet_code"]),
            portions=int(d.get("portions", 1)),
            credential_no=str(d["credential_no"]),
            equipment=str(d.get("equipment", EquipmentKind.WHOLE_READER.value)),
            note=str(d.get("note", "")),
        )


@dataclass
class ClaimRecord:
    """已领取簿条目：真实交出一份餐位的不可变记录。"""

    claim_id: str
    at: str
    shop_id: str
    banquet_code: str
    banquet_name: str
    order_id: str
    credential_no: str
    lot_id: str
    source_old_no: str
    donation_id: str
    scope: str
    route: str
    device_id: str = ""

    def to_dict(self) -> dict[str, Any]:
        return dataclass_asdict(self)


@dataclass
class PendingRecord:
    """待补记录：本次不能真实交餐，登记缺口与原因。"""

    pending_id: str
    at: str
    order_id: str
    banquet_code: str
    requested: int
    credential_no: str
    reason: str
    reason_text: str
    detail: dict[str, Any] = field(default_factory=dict)
    status: str = Disposition.PENDING.value

    def to_dict(self) -> dict[str, Any]:
        return dataclass_asdict(self)


@dataclass
class ReissueRecord:
    """换发记录：可拆券设备把整张新券拆成每份一张的单份券。"""

    reissue_id: str
    at: str
    device_id: str
    parent_no: str
    child_nos: list[str]
    source_old_nos: list[str]
    jobs_used_after: int

    def to_dict(self) -> dict[str, Any]:
        return dataclass_asdict(self)


def dataclass_asdict(obj: Any) -> dict[str, Any]:
    """dataclasses.asdict 的轻量替代（记录里没有嵌套 dataclass 需求时直接用）。"""
    from dataclasses import asdict

    return asdict(obj)
