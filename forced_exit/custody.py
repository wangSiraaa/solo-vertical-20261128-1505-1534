"""托管结算柜 + 逐格结算编排。

托管柜独立持有：账户可用持仓凭据、真正走到账页的交割回款回执、客户付款截止。
它消费退出路线，按所选承诺方式（逐项 / 整批）逐格把实落账款冲减本轮目标：

- ITEM：单腿回执到账即释放；不可拆组合须所有腿回执齐备才联合核销释放；
  每个截止格先把可用现金按到期顺序冲减付款单。
- BATCH：整批所有腿（全部单元）一起核销后才释放批次现金；截止日未付部分
  按路线承诺记“欠款（ARREARS）”，后续格补付并把原欠款记录置为 CURED。
- 独立到账回执缺一边（MISSING）时，组合不得记全额已办，未付部分记“待确认（PENDING）”。
"""
from __future__ import annotations

from typing import Any, Optional, Sequence, TYPE_CHECKING

from .model import (
    CommitMode,
    ExitOrder,
    LedgerEntry,
    Obligation,
    OrderStatus,
    PaymentAllocation,
    PaymentRecord,
    PaymentStatus,
    Pledge,
    Receipt,
    ReceiptState,
    ReceiptGap,
    ShortfallKind,
    ShortfallRecord,
    ShortfallStatus,
    UnitKind,
)

if TYPE_CHECKING:
    from .planning import ExitUnit
    from .model import CustodianProfile, Position


def profile_with_review(profile: "CustodianProfile", review_pledges: Optional[list[Pledge]]) -> "CustodianProfile":
    """叠加复核员另录的质押记录（不改托管柜原始档案）。"""
    if not review_pledges:
        return profile
    from .model import CustodianProfile

    return CustodianProfile(
        custodian_id=profile.custodian_id,
        name=profile.name,
        desk_note=profile.desk_note + "（已叠加复核员另录质押）",
        credentials=dict(profile.credentials),
        pledges=list(profile.pledges) + list(review_pledges),
        receipts=list(profile.receipts),
    )


def scope_profile(profile: "CustodianProfile", leg_ids: set[str]) -> "CustodianProfile":
    """把托管柜档案裁剪到某客户的腿集（柜级档案本可持有多客户记录）。"""
    from .model import CustodianProfile

    leg_set = set(leg_ids)
    return CustodianProfile(
        custodian_id=profile.custodian_id,
        name=profile.name,
        desk_note=profile.desk_note,
        credentials={k: v for k, v in profile.credentials.items() if k in leg_set},
        pledges=[p for p in profile.pledges if p.leg_id in leg_set],
        receipts=[r for r in profile.receipts if r.leg_id in leg_set],
    )


class CustodyDesk:
    """一个客户一轮强制退仓的托管结算柜（有状态、可逐格推进、可补录实到账）。"""

    def __init__(
        self,
        *,
        customer_id: str,
        profile: "CustodianProfile",
        positions: dict[str, "Position"],
        units: Sequence["ExitUnit"],
        obligations: Sequence[Obligation],
        mode: CommitMode,
        route_id: str,
        unit_ids: Sequence[str],
        batch_id: Optional[str] = None,
        horizon_cell: int = 0,
    ):
        self.customer_id = customer_id
        self.profile = profile
        self.positions = positions
        self.units_by_id: dict[str, "ExitUnit"] = {u.unit_id: u for u in units}
        self.obligations = sorted(
            obligations, key=lambda o: (o.due_cell, 0 if not o.deferrable else 1, o.obligation_id)
        )
        self.mode = mode
        self.route_id = route_id
        self.unit_ids = list(unit_ids)
        self.batch_id = batch_id
        self.horizon_cell = horizon_cell

        self.injected_receipts: list[Receipt] = []
        self._processed: set[str] = set()
        self._ledger_seq = 0
        self._sf_seq = 0
        self._gap_seq = 0

        self.free_cash = 0.0
        self.held_cash = 0.0
        self.batch_held = 0.0
        self.held_by_unit: dict[str, float] = {}

        self.ledger: list[LedgerEntry] = []
        self.timeline: list[dict[str, Any]] = []
        self.gaps: list[ReceiptGap] = []
        self.shortfalls: list[ShortfallRecord] = []
        self.shortfall_by_obligation: dict[str, ShortfallRecord] = {}
        self.payments: dict[str, PaymentRecord] = {
            o.obligation_id: PaymentRecord(
                obligation_id=o.obligation_id,
                due_cell=o.due_cell,
                amount_due=o.amount,
            )
            for o in self.obligations
        }
        self.orders: dict[str, ExitOrder] = {}
        for uid in self.unit_ids:
            u = self.units_by_id[uid]
            self.orders[uid] = ExitOrder(
                order_id=f"ORD-{uid}",
                route_id=route_id,
                unit_id=uid,
                unit_kind=u.kind,
                title=u.title,
                leg_ids=list(u.leg_ids),
                mode=mode,
                batch_id=batch_id if mode == CommitMode.BATCH else None,
            )
        self._last_cell = -1
        self.batch_written_off = False

    # ---------------- 托管实到账（外部回执录入） ----------------

    def post_arrival(
        self,
        leg_id: str,
        cell: int,
        amount: float,
        receipt_no: str,
        receipt_id: Optional[str] = None,
        note: str = "托管柜补录：独立到账回执到达、款真正走到账页",
    ) -> Receipt:
        """录入一笔真正到账的交割回款回执；推进到对应格时入帐并参与核销。"""
        rid = receipt_id or f"RCPT-INJ-{leg_id}-{cell}-{len(self.injected_receipts) + 1}"
        receipt = Receipt(
            receipt_id=rid,
            leg_id=leg_id,
            cell=int(cell),
            amount=float(amount),
            state=ReceiptState.CONFIRMED,
            receipt_no=receipt_no,
            note=note,
            injected=True,
        )
        self.injected_receipts.append(receipt)
        self.timeline.append(
            {"cell": int(cell), "phase": "arrival_recorded", "detail": f"补录到账回执 {receipt_no}：{leg_id} +{amount:g}"}
        )
        return receipt

    def next_deadline(self, from_cell: int = 0) -> Optional[Obligation]:
        upcoming = [o for o in self.obligations if o.due_cell >= from_cell]
        return upcoming[0] if upcoming else None

    # ---------------- 推进 ----------------

    def run_through(self, last_cell: int) -> "CustodyDesk":
        for c in range(self._last_cell + 1, int(last_cell) + 1):
            self.step(c)
        self._last_cell = max(self._last_cell, int(last_cell))
        return self

    def run(self) -> "CustodyDesk":
        return self.run_through(self.horizon_cell)

    def step(self, c: int) -> None:
        self.timeline.append({"cell": c, "phase": "cell_start", "detail": f"第 {c} 格开始"})
        self._post_due_receipts(c)
        for uid in self.unit_ids:
            self._evaluate_unit(uid, c)
        if self.mode == CommitMode.BATCH:
            self._release_batch_if_complete(c)
        self._cutoff_waterfall(c)
        self.timeline.append(
            {
                "cell": c,
                "phase": "cell_end",
                "detail": f"可用现金 {self.free_cash:g}，冻结/在途批次款 {self.held_cash:g}",
            }
        )

    # ---------------- 回执入账 ----------------

    def _all_receipts(self) -> list[Receipt]:
        return list(self.profile.receipts) + list(self.injected_receipts)

    def _unit_of_leg(self, leg_id: str) -> Optional["ExitUnit"]:
        for uid in self.unit_ids:
            if leg_id in self.units_by_id[uid].leg_ids:
                return self.units_by_id[uid]
        return None

    def _ledger(self, c: int, kind: str, amount: float, ref: str, note: str) -> None:
        self._ledger_seq += 1
        self.ledger.append(
            LedgerEntry(
                entry_id=f"LE-{self._ledger_seq:04d}",
                cell=c,
                kind=kind,
                amount=round(amount, 10),
                free_balance=round(self.free_cash, 10),
                held_balance=round(self.held_cash, 10),
                ref=ref,
                note=note,
            )
        )

    def _post_due_receipts(self, c: int) -> None:
        for r in self._all_receipts():
            if r.cell != c or r.receipt_id in self._processed:
                continue
            self._processed.add(r.receipt_id)
            unit = self._unit_of_leg(r.leg_id)
            if unit is None:
                # 回执属于本路线未选择的腿：托管柜仍独立持有，但不进入本轮目标冲减
                self.timeline.append(
                    {"cell": c, "phase": "receipt_outside_route",
                     "detail": f"腿 {r.leg_id} 的回执 {r.receipt_no or r.receipt_id} 不属于路线 {self.route_id}，不冲减本轮"}
                )
                continue
            order = self.orders.get(unit.unit_id)

            if r.state == ReceiptState.MISSING:
                self._record_gap(r, c, unit, order)
                continue

            # CONFIRMED：款真正走到账页
            if order is not None:
                order.receipt_refs[r.leg_id] = r.receipt_no or r.receipt_id
                order.add_event(c, "receipt_posted", f"独立回执 {r.receipt_no or r.receipt_id} 到账 {r.amount:g}")

            if unit is not None and self.mode == CommitMode.BATCH:
                self.batch_held += r.amount
                self.held_cash += r.amount
                self._ledger(c, "POST", r.amount, r.receipt_id, "交割回款已走到账页；整批齐腿联合核销前冻结（不释放）")
            elif unit is not None and unit.kind == UnitKind.COMBO and unit.atomic:
                self.held_by_unit[unit.unit_id] = self.held_by_unit.get(unit.unit_id, 0.0) + r.amount
                self.held_cash += r.amount
                self._ledger(c, "POST", r.amount, r.receipt_id, "交割回款已走到账页；不可拆组合两腿齐核销前冻结（不释放）")
            else:
                self.free_cash += r.amount
                self._ledger(c, "POST", r.amount, r.receipt_id, "交割回款真正走到账页，计入可用现金")

    def _record_gap(self, r: Receipt, c: int, unit: Optional["ExitUnit"], order: Optional[ExitOrder]) -> None:
        self._gap_seq += 1
        uid = unit.unit_id if unit else "-"
        gap = ReceiptGap(
            gap_id=f"GAP-{self._gap_seq:03d}",
            leg_id=r.leg_id,
            unit_id=uid,
            expected_cell=c,
            detail=r.note or f"腿 {r.leg_id} 独立到账回执缺失（应有回执 {r.expected_receipt_no or r.receipt_id}）",
        )
        self.gaps.append(gap)
        if order is not None and order.status not in (OrderStatus.WRITTEN_OFF, OrderStatus.BLOCKED):
            order.status = OrderStatus.WAITING_RECEIPT
            order.add_event(c, "receipt_missing", gap.detail)
        self.timeline.append({"cell": c, "phase": "receipt_gap", "detail": gap.detail})

    # ---------------- 单元核销判定 ----------------

    def _leg_posted_confirmed(self, leg_id: str, c: int) -> list[Receipt]:
        return [
            r
            for r in self._all_receipts()
            if r.leg_id == leg_id
            and r.state == ReceiptState.CONFIRMED
            and r.receipt_id in self._processed
            and r.cell <= c
        ]

    def _evaluate_unit(self, uid: str, c: int) -> None:
        order = self.orders[uid]
        unit = self.units_by_id[uid]
        if order.status in (OrderStatus.WRITTEN_OFF, OrderStatus.BLOCKED):
            return

        # 1) 托管凭据 / 质押硬约束
        for lid in unit.leg_ids:
            pledge = self.profile.blocking_pledge(lid)
            if pledge is not None or not self.profile.is_releasable(lid):
                reason = (
                    f"托管柜证明 {lid} 已质押（{pledge.pledge_id}，{pledge.pledgee}，自 {pledge.since}）且不能释放"
                    if pledge
                    else f"托管柜账户可用持仓凭据不足：{lid}"
                )
                order.status = OrderStatus.BLOCKED
                order.add_event(c, "custody_blocked", reason)
                self.timeline.append({"cell": c, "phase": "unit_blocked", "detail": f"{uid}：{reason}"})
                return

        # 2) 每条腿都要有已到账的独立回执
        missing_legs: list[str] = []
        for lid in unit.leg_ids:
            if not self._leg_posted_confirmed(lid, c):
                missing_legs.append(lid)
        if missing_legs:
            if order.status != OrderStatus.WAITING_RECEIPT:
                order.status = OrderStatus.WAITING_RECEIPT
                order.add_event(c, "waiting_legs", f"等待腿回执齐备：{', '.join(missing_legs)}")
            return

        # 3) 齐备 -> 交付
        if order.status != OrderStatus.DELIVERED:
            order.status = OrderStatus.DELIVERED
            order.delivered_cell = c
            order.add_event(c, "delivered", "全部腿独立回执齐备，交割完成")
            self.timeline.append({"cell": c, "phase": "unit_delivered", "detail": f"{uid} 全部腿交付"})

        # 4) 逐项承诺下的即时核销 / 组合联合核销
        if self.mode == CommitMode.ITEM:
            self._write_off_unit(uid, c, release_hold=True)

    def _write_off_unit(self, uid: str, c: int, release_hold: bool) -> None:
        order = self.orders[uid]
        unit = self.units_by_id[uid]
        if order.status == OrderStatus.WRITTEN_OFF:
            return
        if release_hold and unit.kind == UnitKind.COMBO and unit.atomic:
            held = self.held_by_unit.pop(uid, 0.0)
            if held > 0:
                self.held_cash -= held
                self.free_cash += held
                self._ledger(c, "RELEASE", held, uid, "不可拆组合两腿齐，联合核销并释放回款")
        order.status = OrderStatus.WRITTEN_OFF
        order.written_off_cell = c
        order.add_event(c, "written_off", "退出仓位已核销记账，原单可回查")
        self.timeline.append({"cell": c, "phase": "unit_written_off", "detail": f"{uid} 已退出核销"})

    def _release_batch_if_complete(self, c: int) -> None:
        if self.batch_written_off:
            return
        orders = [self.orders[uid] for uid in self.unit_ids]
        if any(o.status == OrderStatus.BLOCKED for o in orders):
            return
        if not all(o.status == OrderStatus.DELIVERED for o in orders):
            return
        # 整批所有腿一起核销才释放现金
        held = self.batch_held
        self.batch_held = 0.0
        if held > 0:
            self.held_cash -= held
            self.free_cash += held
            self._ledger(c, "RELEASE", held, self.batch_id or self.route_id, "整批所有腿齐，一起核销并释放批次现金")
        for uid in self.unit_ids:
            self._write_off_unit(uid, c, release_hold=False)
        self.batch_written_off = True
        self.timeline.append(
            {"cell": c, "phase": "batch_written_off", "detail": f"批次 {self.batch_id or self.route_id} 全部腿一起核销，释放 {held:g}"}
        )

    # ---------------- 付款冲减与欠款/待确认 ----------------

    def _cutoff_waterfall(self, c: int) -> None:
        for o in self.obligations:
            if o.due_cell > c:
                continue  # 未到截止格的付款单不得提前冲减（按到期付款单逐步处理）
            rec = self.payments[o.obligation_id]
            if rec.balance <= 1e-9:
                continue
            # 已到截止格（或更早格遗留）：用当前真正可用现金按单冲减
            while self.free_cash > 1e-9 and rec.balance > 1e-9:
                m = min(self.free_cash, rec.balance)
                m = round(m, 10)
                self.free_cash = round(self.free_cash - m, 10)
                rec.amount_paid = round(rec.amount_paid + m, 10)
                rec.allocations.append(
                    PaymentAllocation(cell=c, amount=m, order_ref=self.route_id, note="实落账款冲减本轮目标")
                )
                self._ledger(c, "APPLY", m, o.obligation_id, f"冲减付款单 {o.obligation_id}（第 {o.due_cell} 格截止 {o.amount:g}）")
            if rec.balance <= 1e-9:
                rec.amount_paid = o.amount
                rec.status = PaymentStatus.PAID
                rec.paid_cell = c
                rec.late = c > o.due_cell
                if rec.shortfall_id:
                    self._resolve_shortfall(rec.shortfall_id, c)
            elif c >= o.due_cell:
                self._ensure_shortfall(o, rec, c)

    def _confirmed_cure_outlook(self, c: int, need: float) -> tuple[bool, Optional[int], float]:
        """评估未付余额是否有“已确认的后续到账/冻结释放”路径。"""
        route_legs = {lid for uid in self.unit_ids for lid in self.units_by_id[uid].leg_ids}
        future = 0.0
        earliest: Optional[int] = None
        for r in self._all_receipts():
            if r.leg_id in route_legs and r.state == ReceiptState.CONFIRMED and r.cell > c:
                future += r.amount
                earliest = r.cell if earliest is None else min(earliest, r.cell)
        gated = self.held_cash
        outlook = round(gated + future, 10)
        return outlook >= need - 1e-9, earliest, outlook

    def _ensure_shortfall(self, o: Obligation, rec: PaymentRecord, c: int) -> None:
        existing = self.shortfall_by_obligation.get(o.obligation_id)
        balance = rec.balance
        has_gap = any(g.unit_id in self.unit_ids for g in self.gaps)
        cure_path, cure_cell, outlook = self._confirmed_cure_outlook(c, balance)

        if existing is not None:
            existing.amount = balance
            existing.history.append({"cell": c, "detail": f"未付余额更新为 {balance:g}"})
            return

        if has_gap and not cure_path:
            kind = ShortfallKind.PENDING
            reason = (
                f"付款单 {o.obligation_id} 第 {o.due_cell} 格截止仍缺 {balance:g}；"
                "所选成对组合存在独立到账回执缺失，待回执确认，不得记全额已办。"
            )
            commitment = f"按路线 {self.route_id} 的合同承诺：缺边回执确认并组合齐腿后核销"
            expected_cure = None
        else:
            kind = ShortfallKind.ARREARS
            if self.mode == CommitMode.BATCH:
                reason = (
                    f"付款单 {o.obligation_id} 第 {o.due_cell} 格截止未足额付款 {balance:g}；"
                    "整批承诺下批次尚未齐腿核销，按承诺记实欠，待批次齐腿到第"
                    f"{cure_cell if cure_cell is not None else '后'}格补付。"
                )
                commitment = f"按整批预授权批次 {self.batch_id or self.route_id} 承诺：齐批后补付欠款"
            elif any(u.kind == UnitKind.COMBO and u.atomic for u in self.units_by_id.values() if u.unit_id in self.unit_ids):
                reason = (
                    f"付款单 {o.obligation_id} 截止未付 {balance:g}；不可拆成对合同须两腿齐，"
                    f"逐项方式同样等待，预计第 {cure_cell} 格齐腿后补付。"
                )
                commitment = f"按逐项路线 {self.route_id} + 不可拆成对归还合同承诺：两腿齐后补付"
            else:
                reason = f"付款单 {o.obligation_id} 已过第 {o.due_cell} 格截止，实落账款不足，真实欠款 {balance:g}。"
                commitment = f"按所选路线 {self.route_id} 承诺记录欠款，原单可回查"
            expected_cure = cure_cell if cure_path else None

        self._sf_seq += 1
        sf = ShortfallRecord(
            shortfall_id=f"SF-{self._sf_seq:03d}-{o.obligation_id}",
            obligation_id=o.obligation_id,
            customer_id=self.customer_id,
            amount=balance,
            kind=kind,
            status=ShortfallStatus.OPEN,
            opened_cell=c,
            expected_cure_cell=expected_cure,
            reason=reason,
            route_id=self.route_id,
            commitment=commitment,
            history=[{"cell": c, "detail": reason}],
        )
        self.shortfalls.append(sf)
        self.shortfall_by_obligation[o.obligation_id] = sf
        rec.shortfall_id = sf.shortfall_id
        rec.status = PaymentStatus.PENDING if kind == ShortfallKind.PENDING else PaymentStatus.ARREARS
        self.timeline.append({"cell": c, "phase": "shortfall_recorded", "detail": f"{sf.shortfall_id} {kind.value} {balance:g}：{reason}"})

    def _resolve_shortfall(self, sf_id: str, c: int) -> None:
        sf = next((s for s in self.shortfalls if s.shortfall_id == sf_id), None)
        if sf is None or sf.status != ShortfallStatus.OPEN:
            return
        sf.status = ShortfallStatus.CURED if sf.kind == ShortfallKind.ARREARS else ShortfallStatus.RESOLVED
        sf.cured_cell = c
        sf.cured_amount = sf.amount
        sf.history.append({"cell": c, "detail": f"第 {c} 格实落账款补付，{sf.kind.value} 结清"})
        self.timeline.append({"cell": c, "phase": "shortfall_resolved", "detail": f"{sf.shortfall_id} 于第 {c} 格结清"})

    # ---------------- 结果视图 ----------------

    def all_paid(self) -> bool:
        return all(r.status == PaymentStatus.PAID for r in self.payments.values())

    def open_shortfall_amount(self) -> float:
        return round(sum(s.amount for s in self.shortfalls if s.status == ShortfallStatus.OPEN), 10)

    def outcome_summary(self) -> dict[str, Any]:
        total_due = round(sum(o.amount for o in self.obligations), 10)
        total_paid = round(sum(r.amount_paid for r in self.payments.values()), 10)
        return {
            "customer_id": self.customer_id,
            "route_id": self.route_id,
            "mode": self.mode.value,
            "batch_id": self.batch_id,
            "horizon_cell": self.horizon_cell,
            "total_due": total_due,
            "total_paid": total_paid,
            "ending_free_cash": round(self.free_cash, 10),
            "ending_held_cash": round(self.held_cash, 10),
            "all_paid": self.all_paid(),
            "open_shortfall_amount": self.open_shortfall_amount(),
            "arrears_open": [s.to_dict() for s in self.shortfalls if s.kind == ShortfallKind.ARREARS and s.status == ShortfallStatus.OPEN],
            "pending_open": [s.to_dict() for s in self.shortfalls if s.kind == ShortfallKind.PENDING and s.status == ShortfallStatus.OPEN],
            "shortfalls": [s.to_dict() for s in self.shortfalls],
            "payments": {oid: r.to_dict() for oid, r in self.payments.items()},
            "orders": {uid: o.to_dict() for uid, o in self.orders.items()},
            "ledger": [e.to_dict() for e in self.ledger],
            "gaps": [g.to_dict() for g in self.gaps],
            "timeline": self.timeline,
        }

    def to_dict(self) -> dict[str, Any]:
        return {
            "custodian_id": self.profile.custodian_id,
            "custodian_name": self.profile.name,
            "profile": self.profile.to_dict(),
            "desk": self.outcome_summary(),
        }


def simulate_route(
    *,
    customer_id: str,
    profile: "CustodianProfile",
    positions: dict[str, "Position"],
    units: Sequence["ExitUnit"],
    obligations: Sequence[Obligation],
    mode: CommitMode,
    route_id: str,
    unit_ids: Sequence[str],
    batch_id: Optional[str] = None,
    horizon_cell: int = 0,
) -> CustodyDesk:
    desk = CustodyDesk(
        customer_id=customer_id,
        profile=profile,
        positions=positions,
        units=units,
        obligations=obligations,
        mode=mode,
        route_id=route_id,
        unit_ids=unit_ids,
        batch_id=batch_id,
        horizon_cell=horizon_cell,
    )
    desk.run()
    return desk
