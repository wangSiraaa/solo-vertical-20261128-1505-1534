"""办理编排：把桌单、凭据、设备与公益店台账串起来，给出 交餐/换发/待补。"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from .model import (
    ClaimRecord,
    Disposition,
    EquipmentKind,
    NewVoucher,
    PendingRecord,
    ReissueRecord,
    TableOrder,
    VoucherError,
)
from .shop import CharityShop, SplitDevice


# 待补/拒绝原因码
REASON_OK = "OK"
REASON_PURPOSE_MISMATCH = "PURPOSE_MISMATCH"        # 真实用途与宴席不相容
REASON_SEAT_SHORTFALL = "SEAT_SHORTFALL"            # 餐位不足
REASON_NEED_REISSUE = "NEED_REISSUE"                 # 整券设备需先换发
REASON_DEVICE_CAPACITY = "DEVICE_CAPACITY_EXHAUSTED"  # 唯一拆券设备额度用尽
REASON_CREDENTIAL_STATE = "CREDENTIAL_STATE"          # 凭据已换发/已兑付
REASON_BANQUET_UNKNOWN = "BANQUET_UNKNOWN"
REASON_CREDENTIAL_MISSING = "CREDENTIAL_MISSING"

REASON_TEXT = {
    REASON_PURPOSE_MISMATCH: "分份真实捐赠用途与该宴席不符，相容份数不足",
    REASON_SEAT_SHORTFALL: "该宴席可交餐位不足",
    REASON_NEED_REISSUE: "整券含不同用途分份，整刷机无法分宴兑付，须先换发",
    REASON_DEVICE_CAPACITY: "班次内唯一可拆券设备的换发作业额度已用尽",
    REASON_CREDENTIAL_STATE: "凭据状态不允许该办理",
    REASON_BANQUET_UNKNOWN: "宴席种类未在公益店登记",
    REASON_CREDENTIAL_MISSING: "公益店未接到该转换凭据",
}


@dataclass
class OrderEvaluation:
    order: TableOrder
    credential_no: str
    banquet_code: str
    requested: int
    free_seats: int
    compatible_lot_ids: list[str]
    whole_feasible: bool
    whole_reason: str = REASON_OK
    split_feasible: bool = False
    split_reason: str = REASON_OK
    common_banquets: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "order_id": self.order.order_id,
            "credential_no": self.credential_no,
            "banquet_code": self.banquet_code,
            "requested": self.requested,
            "free_seats": self.free_seats,
            "compatible_lot_ids": self.compatible_lot_ids,
            "whole_feasible": self.whole_feasible,
            "whole_reason": self.whole_reason,
            "split_feasible": self.split_feasible,
            "split_reason": self.split_reason,
            "common_banquets": self.common_banquets,
        }


def evaluate_order(shop: CharityShop, order: TableOrder) -> OrderEvaluation:
    """不产生副作用地评估一张桌单在两种路径下是否可办理。"""
    free = shop.remaining_seats(order.banquet_code) if order.banquet_code in shop.banquets else 0
    try:
        cred = shop.get_credential(order.credential_no)
    except KeyError:
        return OrderEvaluation(order, order.credential_no, order.banquet_code,
                               order.portions, free, [], False,
                               REASON_CREDENTIAL_MISSING, False,
                               REASON_CREDENTIAL_MISSING, [])

    active = cred.active_lots()
    compatible = [lot.lot_id for lot in active if lot.allows(order.banquet_code)]
    common = sorted(cred.common_banquet_codes(shop.banquets.keys()))

    # 整券路径：整张凭据的全部在效分份都要能在本宴席交，且份数与桌单一致、餐位够。
    whole_reason = REASON_OK
    whole_feasible = True
    if cred.state == "reissued":
        whole_feasible = False
        whole_reason = REASON_CREDENTIAL_STATE
    elif cred.state == "consumed":
        whole_feasible = False
        whole_reason = REASON_CREDENTIAL_STATE
    elif len(active) != order.portions:
        whole_feasible = False
        whole_reason = REASON_PURPOSE_MISMATCH if len(compatible) < order.portions \
            else REASON_NEED_REISSUE
    elif len(compatible) < order.portions:
        whole_feasible = False
        whole_reason = REASON_PURPOSE_MISMATCH
    elif free < order.portions:
        whole_feasible = False
        whole_reason = REASON_SEAT_SHORTFALL

    split_reason = REASON_OK
    split_usable_state = cred.state == "issued"
    split_feasible = (split_usable_state
                      and len(compatible) >= order.portions
                      and free >= order.portions)
    if cred.state == "consumed":
        split_feasible = False
        split_reason = REASON_CREDENTIAL_STATE
    elif cred.state == "reissued":
        # 母券已换发：桌单应直接针对子券办理
        split_feasible = False
        split_reason = REASON_CREDENTIAL_STATE
    elif len(compatible) < order.portions:
        split_feasible = False
        split_reason = REASON_PURPOSE_MISMATCH
    elif free < order.portions:
        split_feasible = False
        split_reason = REASON_SEAT_SHORTFALL

    return OrderEvaluation(order, order.credential_no, order.banquet_code,
                           order.portions, free, compatible,
                           whole_feasible, whole_reason,
                           split_feasible, split_reason, common)


@dataclass
class CaseResult:
    order_id: str
    disposition: str  # Disposition 值
    messages: list[str] = field(default_factory=list)
    claims: list[ClaimRecord] = field(default_factory=list)
    pending: PendingRecord | None = None
    reissue: ReissueRecord | None = None
    route_used: str | None = None
    evaluation: OrderEvaluation | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "order_id": self.order_id,
            "disposition": self.disposition,
            "route_used": self.route_used,
            "messages": self.messages,
            "claims": [c.to_dict() for c in self.claims],
            "pending": self.pending.to_dict() if self.pending else None,
            "reissue": self.reissue.to_dict() if self.reissue else None,
            "evaluation": self.evaluation.to_dict() if self.evaluation else None,
        }


class ShiftRunner:
    """按设备类型处理单张桌单；跨宴席混合券的换发由 scenarios 编排显式驱动。"""

    def __init__(self, shop: CharityShop):
        self.shop = shop

    def _pending(self, order: TableOrder, reason: str, detail: dict[str, Any],
                 messages: list[str], evaluation: OrderEvaluation | None = None) -> CaseResult:
        text = REASON_TEXT.get(reason, reason)
        rec = self.shop.record_pending(
            order.order_id, order.banquet_code, order.portions,
            order.credential_no, reason, text, detail)
        messages.append(f"[{order.order_id}] 待补：{text}（{detail}）")
        return CaseResult(order.order_id, Disposition.PENDING.value, messages,
                          pending=rec, evaluation=evaluation)

    def run_order(self, order: TableOrder) -> CaseResult:
        messages: list[str] = []
        ev = evaluate_order(self.shop, order)
        if ev.whole_reason == REASON_CREDENTIAL_MISSING:
            return self._pending(order, REASON_CREDENTIAL_MISSING,
                                 {"credential_no": order.credential_no}, messages, ev)

        if order.equipment == EquipmentKind.WHOLE_READER.value:
            if ev.whole_feasible:
                claims = self.shop.settle_whole(
                    order.credential_no, order.banquet_code, order.order_id,
                    route="whole", device_id="WHOLE-READER")
                messages.append(
                    f"[{order.order_id}] 旧式整刷机签整券交餐 {len(claims)} 份"
                    f"（{order.banquet_code}）")
                return CaseResult(order.order_id, Disposition.SERVED.value, messages,
                                  claims=claims, route_used="whole", evaluation=ev)
            return self._pending(order, ev.whole_reason,
                                 {"evaluation": ev.to_dict()}, messages, ev)

        # 可拆券柜台：按分份逐份交同一宴席桌单
        if ev.split_feasible:
            claims = self.shop.settle_order_lots(
                order.credential_no, order.banquet_code, order.portions,
                order.order_id, route="split", device_id="SPLIT-COUNTER")
            messages.append(
                f"[{order.order_id}] 可拆券柜台按分份交餐 {len(claims)} 份"
                f"（{order.banquet_code}）")
            return CaseResult(order.order_id, Disposition.SERVED.value, messages,
                              claims=claims, route_used="split", evaluation=ev)
        return self._pending(order, ev.split_reason,
                             {"evaluation": ev.to_dict()}, messages, ev)


def assign_lots_to_banquets(cred: NewVoucher, shop: CharityShop
                            ) -> list[str]:
    """为一张券的每个分份试分配一个当前有餐位的相容宴席（返回与 lots 对齐的 code）。

    纯试算、不写台账，但用本地试算餐位表逐份扣减，保证同一张券内多份分配
    不会超额；任一一份无法安置则抛错，调用方据此把整券登记为待补（原子受理）。
    受限份只有唯一选项；通用份在已登记宴席中选试算剩余餐位最充裕者，结果确定。
    """
    trial_seats = dict(shop.seats_remaining)
    assignment: list[str] = []
    for lot in cred.lots:
        if lot.consumed:
            raise VoucherError(f"分份 {lot.lot_id} 已交餐")
        allowed = [code for code in shop.banquets if lot.allows(code)]
        if not allowed:
            raise VoucherError(
                f"分份 {lot.lot_id} 用途 {lot.scope} 在店里没有对应宴席种类")
        with_seats = [c for c in allowed if trial_seats.get(c, 0) > 0]
        if not with_seats:
            raise VoucherError(
                f"分份 {lot.lot_id} 的相容宴席 {allowed} 均无剩余餐位")
        # 确定性：试算剩余餐位多者优先，并列按 code 字典序。
        chosen = sorted(with_seats,
                        key=lambda c: (-trial_seats[c], c))[0]
        assignment.append(chosen)
        trial_seats[chosen] -= 1
    return assignment


@dataclass
class BatchItemResult:
    new_no: str
    disposition: str
    assignments: list[dict[str, Any]] = field(default_factory=list)
    claims: list[ClaimRecord] = field(default_factory=list)
    pending: PendingRecord | None = None
    reason: str = REASON_OK
    route: str = "split"

    def to_dict(self) -> dict[str, Any]:
        return {
            "new_no": self.new_no, "disposition": self.disposition,
            "route": self.route, "reason": self.reason,
            "assignments": self.assignments,
            "claims": [c.to_dict() for c in self.claims],
            "pending": self.pending.to_dict() if self.pending else None,
        }


def run_split_batch(shop: CharityShop, vouchers: list[NewVoucher],
                    batch_id: str = "BATCH") -> list[BatchItemResult]:
    """路线一批量兑付：每张新券的每份独立匹配宴席与餐位，整券原子受理。"""
    results: list[BatchItemResult] = []
    for nv in vouchers:
        shop.register_credential(nv)
        try:
            assignment = assign_lots_to_banquets(nv, shop)
        except VoucherError as exc:
            reason = (REASON_SEAT_SHORTFALL if "餐位" in str(exc)
                      else REASON_PURPOSE_MISMATCH)
            order_id = f"{batch_id}-{nv.new_no}"
            rec = shop.record_pending(
                order_id, "", nv.face_portions, nv.new_no, reason, str(exc),
                {"lots": [lot.to_dict() for lot in nv.lots]})
            results.append(BatchItemResult(nv.new_no, Disposition.PENDING.value,
                                           pending=rec, reason=reason, route="split"))
            continue
        item = BatchItemResult(nv.new_no, Disposition.SERVED.value, route="split")
        for lot, banquet_code in zip(nv.lots, assignment):
            claim = shop.settle_lot(
                nv.new_no, lot.lot_id, banquet_code,
                order_id=f"{batch_id}-{nv.new_no}", route="split",
                device_id="BATCH-SPLIT-DESK")
            item.claims.append(claim)
            item.assignments.append({
                "lot_id": lot.lot_id, "source_old_no": lot.source_old_no,
                "donation_id": lot.donation_id, "scope": lot.scope,
                "banquet_code": banquet_code, "banquet_name": shop.banquet_names()[banquet_code],
            })
        results.append(item)
    return results


def run_whole_batch(shop: CharityShop, vouchers: list[NewVoucher],
                    batch_id: str = "BATCH-W") -> list[BatchItemResult]:
    """路线二批量受理：整券必须能在某个共同适用宴席一次性签两份。"""
    results: list[BatchItemResult] = []
    for nv in vouchers:
        shop.register_credential(nv)
        common = sorted(nv.common_banquet_codes(shop.banquets.keys()))
        target = next((b for b in sorted(common,
                                         key=lambda c: (-shop.remaining_seats(c), c))
                       if shop.remaining_seats(b) >= nv.face_portions), None)
        if target is None:
            if not common:
                reason, text = REASON_NEED_REISSUE, "两份用途无共同宴席，不能签整券"
            elif all(shop.remaining_seats(b) < nv.face_portions for b in common):
                reason, text = REASON_SEAT_SHORTFALL, "共同适用宴席均不足两份餐位"
            else:
                reason, text = REASON_PURPOSE_MISMATCH, "无可行整券宴席"
            rec = shop.record_pending(f"{batch_id}-{nv.new_no}",
                                      common[0] if common else "",
                                      nv.face_portions, nv.new_no, reason, text,
                                      {"common_banquets": common})
            results.append(BatchItemResult(nv.new_no, Disposition.PENDING.value,
                                           pending=rec, reason=reason, route="whole"))
            continue
        claims = shop.settle_whole(nv.new_no, target,
                                    order_id=f"{batch_id}-{nv.new_no}",
                                    route="whole", device_id="WHOLE-READER")
        item = BatchItemResult(nv.new_no, Disposition.SERVED.value, route="whole",
                               claims=claims)
        item.assignments.append({"banquet_code": target,
                                 "banquet_name": shop.banquet_names()[target],
                                 "portions": len(claims)})
        results.append(item)
    return results
