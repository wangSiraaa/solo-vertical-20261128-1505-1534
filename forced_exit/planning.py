"""强制退出清单规划。

把具名仓簿拆成不可再分的“出清单元”：
- 独立头寸 -> SINGLE 单元；
- 合同约定成对归还的腿 -> COMBO 单元（splittable=False），枚举路线时整体出现，
  绝不在路线集合里把组合拆成单腿。

路线枚举全部单元子集（数据规模小，精确枚举），再用托管结算柜做逐格干跑，
按“估值覆盖 mandate -> 托管足额付清 -> 未付缺口 -> 少动仓位”的次序择优。
"""
from __future__ import annotations

import itertools
from dataclasses import dataclass, field
from typing import Any, Optional, Sequence

from .model import (
    CommitMode,
    Combo,
    CustodianProfile,
    Obligation,
    Position,
    ReceiptState,
    UnitKind,
)
from .pricing import UnitValuation, value_unit


@dataclass
class ExitUnit:
    unit_id: str
    kind: UnitKind
    title: str
    leg_ids: list[str]
    splittable: bool
    atomic: bool                 # 合同不可拆：必须整体核销
    source: str = "BOOK"         # BOOK / SCENARIO_OVERLAY
    contract_id: str = ""
    valuation: Optional[UnitValuation] = None

    @property
    def move_leg_count(self) -> int:
        return len(self.leg_ids)

    def to_dict(self) -> dict[str, Any]:
        return {
            "unit_id": self.unit_id,
            "kind": self.kind.value,
            "title": self.title,
            "leg_ids": list(self.leg_ids),
            "splittable": self.splittable,
            "atomic": self.atomic,
            "source": self.source,
            "contract_id": self.contract_id,
            "valuation": self.valuation.to_dict() if self.valuation else None,
        }


@dataclass
class LegCustodyView:
    leg_id: str
    releasable: bool
    blocking_pledge_id: Optional[str]
    blocking_reason: str
    current_window_receipt: float          # 第 0 格已确认回执金额
    confirmed_path: list[dict[str, Any]]   # 按格排序的确认到账路径
    missing_receipt: Optional[dict[str, Any]]

    def to_dict(self) -> dict[str, Any]:
        return {
            "leg_id": self.leg_id,
            "releasable": self.releasable,
            "blocking_pledge_id": self.blocking_pledge_id,
            "blocking_reason": self.blocking_reason,
            "current_window_receipt": self.current_window_receipt,
            "confirmed_path": self.confirmed_path,
            "missing_receipt": self.missing_receipt,
        }


@dataclass
class UnitCustodyView:
    unit_id: str
    blocked: bool = False
    blocked_reason: str = ""
    completable_cell: Optional[int] = None        # 全部腿凭据+回执齐备的最早格
    window_realizable: float = 0.0                # 当窗（第0格）该单元真正可释放净回款（组合按原子性）
    legs: dict[str, LegCustodyView] = field(default_factory=dict)
    missing_legs: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "unit_id": self.unit_id,
            "blocked": self.blocked,
            "blocked_reason": self.blocked_reason,
            "completable_cell": self.completable_cell,
            "window_realizable": self.window_realizable,
            "missing_legs": self.missing_legs,
            "legs": {k: v.to_dict() for k, v in self.legs.items()},
        }


@dataclass
class Route:
    route_id: str
    mode: CommitMode
    unit_ids: list[str]
    batch_id: Optional[str] = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "route_id": self.route_id,
            "mode": self.mode.value,
            "unit_ids": list(self.unit_ids),
            "batch_id": self.batch_id,
        }


def effective_combos(ws, customer_id: str, combo_overlay: Optional[list[dict]] = None) -> list[Combo]:
    """仓簿组合 + 场景合同覆盖；覆盖组合若与已有组合腿集相交则替换旧分组。"""
    combos = [c for c in ws.customer_combos.get(customer_id, [])]
    overlay = combo_overlay or []
    overlay_leg_sets = [set(o["leg_ids"]) for o in overlay]
    if overlay:
        combos = [c for c in combos if not any(set(c.leg_ids) & os_ for os_ in overlay_leg_sets)]
    for o in overlay:
        combos.append(
            Combo(
                combo_id=o["combo_id"],
                customer_id=customer_id,
                contract_id=o.get("contract_id", o["combo_id"]),
                title=o.get("title", o["combo_id"]),
                splittable=bool(o.get("splittable", False)),
                leg_ids=list(o["leg_ids"]),
                source="SCENARIO_OVERLAY",
            )
        )
    combos.sort(key=lambda c: c.combo_id)
    return combos


def build_units(
    ws,
    customer_id: str,
    snapshot: dict,
    combo_overlay: Optional[list[dict]] = None,
) -> list[ExitUnit]:
    """构建该客户的全部出清单元并完成同场景估值。"""
    positions = ws.customer_positions[customer_id]
    pos_map = {p.leg_id: p for p in positions}
    combos = effective_combos(ws, customer_id, combo_overlay)

    units: list[ExitUnit] = []
    grouped_legs: set[str] = set()
    for c in combos:
        missing = [lid for lid in c.leg_ids if lid not in pos_map]
        if missing:
            raise ValueError(f"组合 {c.combo_id} 引用了仓簿中不存在的腿：{missing}")
        grouped_legs.update(c.leg_ids)
        uv = value_unit(
            unit_id=c.combo_id,
            unit_kind=UnitKind.COMBO.value,
            title=c.title,
            leg_ids=c.leg_ids,
            positions=ws.positions,
            snapshot=snapshot,
            splittable=c.splittable,
        )
        units.append(
            ExitUnit(
                unit_id=c.combo_id,
                kind=UnitKind.COMBO,
                title=c.title,
                leg_ids=list(c.leg_ids),
                splittable=c.splittable,
                atomic=not c.splittable,
                source=c.source,
                contract_id=c.contract_id,
                valuation=uv,
            )
        )

    for p in sorted(positions, key=lambda p: p.leg_id):
        if p.leg_id in grouped_legs:
            continue
        uv = value_unit(
            unit_id=p.leg_id,
            unit_kind=UnitKind.SINGLE.value,
            title=p.name,
            leg_ids=[p.leg_id],
            positions=ws.positions,
            snapshot=snapshot,
            splittable=True,
        )
        units.append(
            ExitUnit(
                unit_id=p.leg_id,
                kind=UnitKind.SINGLE,
                title=p.name,
                leg_ids=[p.leg_id],
                splittable=True,
                atomic=False,
                source="BOOK",
                valuation=uv,
            )
        )
    units.sort(key=lambda u: (u.kind.value != UnitKind.SINGLE.value, u.unit_id))
    return units


def custody_view(unit: ExitUnit, profile: CustodianProfile) -> UnitCustodyView:
    view = UnitCustodyView(unit_id=unit.unit_id, blocked=False, blocked_reason="")
    earliest_cells: list[int] = []
    for lid in unit.leg_ids:
        cred = profile.credentials.get(lid)
        pledge = profile.blocking_pledge(lid)
        releasable = profile.is_releasable(lid)
        reason = ""
        if pledge is not None:
            reason = (
                f"质押冻结 {pledge.pledge_id}（{pledge.pledgee}，自 {pledge.since}）：{pledge.note or '不能释放'}"
            )
        elif cred is None or not cred.available:
            reason = f"账户可用持仓凭据不可用：{cred.note if cred else '无凭据记录'}"
        leg_receipts = [r for r in profile.receipts if r.leg_id == lid]
        confirmed = sorted(
            [r for r in leg_receipts if r.state == ReceiptState.CONFIRMED],
            key=lambda r: (r.cell, r.receipt_id),
        )
        missing = next((r for r in leg_receipts if r.state == ReceiptState.MISSING), None)
        current = round(sum(r.amount for r in confirmed if r.cell <= 0), 10)
        path = [
            {"cell": r.cell, "amount": r.amount, "receipt_no": r.receipt_no, "receipt_id": r.receipt_id}
            for r in confirmed
        ]
        view.legs[lid] = LegCustodyView(
            leg_id=lid,
            releasable=releasable,
            blocking_pledge_id=pledge.pledge_id if pledge else None,
            blocking_reason=reason,
            current_window_receipt=current,
            confirmed_path=path,
            missing_receipt=missing.to_dict() if missing else None,
        )
        if not releasable:
            view.blocked = True
            view.blocked_reason = reason
        if missing is not None:
            view.missing_legs.append(lid)
        if confirmed:
            earliest_cells.append(min(r.cell for r in confirmed))
        else:
            earliest_cells.append(None)  # type: ignore[arg-type]

    if view.blocked:
        view.completable_cell = None
    elif any(c is None for c in earliest_cells):
        view.completable_cell = None
    else:
        view.completable_cell = max(int(c) for c in earliest_cells)  # type: ignore[arg-type]

    # 当窗真正可用净回款：原子组合必须整体在第0格可齐，否则当窗可释放额记 0（腿级到账只作证据）
    if unit.atomic:
        if view.completable_cell == 0 and not view.blocked:
            view.window_realizable = round(
                sum(v.current_window_receipt for v in view.legs.values()), 10
            )
        else:
            view.window_realizable = 0.0
    else:
        view.window_realizable = round(sum(v.current_window_receipt for v in view.legs.values()), 10)
    return view


def enumerate_routes(
    units: Sequence[ExitUnit],
    mode: CommitMode,
    batch_id: Optional[str] = None,
) -> list[Route]:
    """枚举所有子集路线；空路线表示本轮不动仓。组合单元作为整体出现。"""
    routes: list[Route] = []
    ids = [u.unit_id for u in units]
    for size in range(len(ids) + 1):
        for combo in itertools.combinations(ids, size):
            uid_list = list(combo)
            rid = "ROUTE-EMPTY" if not uid_list else "ROUTE-" + "+".join(uid_list)
            routes.append(Route(route_id=rid, mode=mode, unit_ids=uid_list, batch_id=batch_id if mode == CommitMode.BATCH else None))
    return routes


def route_move_count(route: Route, units_by_id: dict[str, ExitUnit]) -> int:
    return sum(units_by_id[uid].move_leg_count for uid in route.unit_ids)


def valuation_cover(route: Route, units_by_id: dict[str, ExitUnit]) -> float:
    return round(sum(units_by_id[uid].valuation.net_valued for uid in route.unit_ids if units_by_id[uid].valuation), 10)


def target_total(obligations: Sequence[Obligation]) -> float:
    return round(sum(o.amount for o in obligations), 10)


def rank_route(
    route: Route,
    units_by_id: dict[str, ExitUnit],
    obligations: Sequence[Obligation],
    desk_outcome: dict[str, Any],
) -> tuple:
    """择优键（越小越优）。

    1) 更正后压力表口径的估值覆盖是否足额（强制清单的模型 mandate）；
    2) 托管实到账逐格结算后是否全部付清；
    3) 未付缺口（欠款+待确认）越小越好；
    4) 少动仓位（动的腿数）；5) 单元数；6) 路线 id 字典序保证确定性。
    """
    cover = valuation_cover(route, units_by_id)
    target = target_total(obligations)
    val_feasible = cover >= target - 1e-9
    all_paid = bool(desk_outcome.get("all_paid"))
    open_gap = float(desk_outcome.get("open_shortfall_amount", 0.0))
    moves = route_move_count(route, units_by_id)
    return (
        0 if val_feasible else 1,
        0 if all_paid else 1,
        open_gap,
        moves,
        len(route.unit_ids),
        route.route_id,
    )
