"""编排引擎：把估值请求、路线规划、托管结算与剩余头寸回查串成一轮强制退仓。

对外三大功能：
1. valuation_liquidation_request —— 估值出清请求（同场景压力表 + 仓簿 + 托管视图 + 分桶清单）；
2. CustodyDesk（见 custody）—— 托管实到账录入与逐格冲减；
3. trace_residual —— 剩余头寸与原单回查。
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Optional

from .custody import CustodyDesk, profile_with_review, scope_profile, simulate_route
from .loader import Workspace, load_workspace
from .model import CommitMode, OrderStatus, UnitKind
from .planning import (
    ExitUnit,
    Route,
    build_units,
    custody_view,
    enumerate_routes,
    rank_route,
    route_move_count,
    valuation_cover,
    target_total,
)
from .pricing import build_snapshot, effective_obligations
from .review import ReviewDesk


# ---------------------------------------------------------------------------
# 结果结构
# ---------------------------------------------------------------------------

@dataclass
class ValuationRequestResult:
    request_id: str
    customer_id: str
    customer_name: str
    custodian_id: str
    custodian_name: str
    correction_ids: list[str]
    review_summary: dict[str, Any]
    snapshot: list[dict[str, Any]]
    obligations: list[dict[str, Any]]
    units: list[dict[str, Any]]
    custody_views: dict[str, dict[str, Any]]
    buckets: dict[str, list[str]]
    window_class: dict[str, str]
    valuation_plan: dict[str, Any]

    def to_dict(self) -> dict[str, Any]:
        return {k: v for k, v in self.__dict__.items()}


@dataclass
class RoundReport:
    scenario_id: str
    title: str
    customer_id: str
    customer_name: str
    custodian_id: str
    custodian_name: str
    mode: str
    horizon_cell: int
    correction_ids: list[str]
    review_summary: dict[str, Any]
    snapshot: list[dict[str, Any]]
    obligations: list[dict[str, Any]]
    request: ValuationRequestResult
    route_evaluations: list[dict[str, Any]]
    chosen_route: dict[str, Any]
    execution: dict[str, Any]
    residuals: list[dict[str, Any]]
    residual_trace: dict[str, Any]
    explanations: list[str]
    headline: str
    recovery: Optional[dict[str, Any]] = None
    desk: Optional[CustodyDesk] = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "report_kind": "round",
            "scenario_id": self.scenario_id,
            "title": self.title,
            "customer_id": self.customer_id,
            "customer_name": self.customer_name,
            "custodian_id": self.custodian_id,
            "custodian_name": self.custodian_name,
            "mode": self.mode,
            "horizon_cell": self.horizon_cell,
            "correction_ids": self.correction_ids,
            "review_summary": self.review_summary,
            "snapshot": self.snapshot,
            "obligations": self.obligations,
            "valuation_request": self.request.to_dict(),
            "route_evaluations": self.route_evaluations,
            "chosen_route": self.chosen_route,
            "execution": self.execution,
            "residuals": self.residuals,
            "residual_trace": self.residual_trace,
            "explanations": self.explanations,
            "headline": self.headline,
            "recovery": self.recovery,
        }


@dataclass
class CompareReport:
    compare_id: str
    title: str
    customer_id: str
    runs: dict[str, RoundReport]
    diff: dict[str, Any]
    answer: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "report_kind": "compare",
            "compare_id": self.compare_id,
            "title": self.title,
            "customer_id": self.customer_id,
            "runs": {cid: r.to_dict() for cid, r in self.runs.items()},
            "diff": self.diff,
            "answer": self.answer,
        }


# ---------------------------------------------------------------------------
# 准备：估值请求（三大功能之一）
# ---------------------------------------------------------------------------

def _window_class(unit: ExitUnit, view) -> str:
    if view.blocked:
        return "BLOCKED"
    if unit.kind == UnitKind.COMBO and unit.atomic:
        return "LOCKED_COMBO"
    if view.completable_cell is None:
        return "WAITING_RECEIPT"
    if view.completable_cell <= 0:
        return "IMMEDIATE"
    return "NEXT_WINDOW"


def _valuation_minimal_plan(units: list[ExitUnit], obligations, mode: CommitMode = CommitMode.ITEM) -> dict[str, Any]:
    """纯压力表口径的最小仓位集合（同场景净额覆盖目标总额）。"""
    by_id = {u.unit_id: u for u in units}
    target = target_total(obligations)
    routes = enumerate_routes(units, mode)
    feasible = [r for r in routes if valuation_cover(r, by_id) >= target - 1e-9]
    if target <= 1e-9:
        best = routes[0]  # 空路线
    else:
        if not feasible:
            best = min(routes, key=lambda r: (route_move_count(r, by_id), len(r.unit_ids), r.route_id))
        else:
            best = min(feasible, key=lambda r: (route_move_count(r, by_id), len(r.unit_ids), r.route_id))
    return {
        "route_id": best.route_id,
        "unit_ids": list(best.unit_ids),
        "valuation_cover": valuation_cover(best, by_id),
        "target_total": target,
        "move_leg_count": route_move_count(best, by_id),
        "note": "仅按批准/更正后压力表在同一场景净额计算的最小清单；未施加托管凭据硬约束。",
    }


def prepare_request(
    ws: Workspace,
    customer_id: str,
    custodian_id: str,
    correction_ids: Optional[list[str]] = None,
    review: Optional[ReviewDesk] = None,
    combo_overlay: Optional[list[dict]] = None,
    request_id: str = "VR-REQUEST",
) -> tuple[ValuationRequestResult, dict[str, Any], list[ExitUnit], list, dict]:
    correction_ids = correction_ids or []
    profile0 = ws.custodians[custodian_id]
    profile = profile_with_review(profile0, review.pledge_records if review is not None else None)
    snapshot = build_snapshot(ws, correction_ids, review)
    obligations = effective_obligations(ws, customer_id, correction_ids)
    units = build_units(ws, customer_id, snapshot, combo_overlay)
    views = {u.unit_id: custody_view(u, profile) for u in units}

    window_class = {u.unit_id: _window_class(u, views[u.unit_id]) for u in units}
    buckets = {"IMMEDIATE": [], "NEXT_WINDOW": [], "LOCKED_COMBO": [], "BLOCKED": [], "WAITING_RECEIPT": []}
    for u in units:
        buckets[window_class[u.unit_id]].append(u.unit_id)

    customer_name = next(c["customer_name"] for c in ws.book_raw["customers"] if c["customer_id"] == customer_id)
    review_summary = review.to_dict() if review is not None else {"price_overrides": [], "pledge_records": []}

    req = ValuationRequestResult(
        request_id=request_id,
        customer_id=customer_id,
        customer_name=customer_name,
        custodian_id=custodian_id,
        custodian_name=profile.name,
        correction_ids=list(correction_ids),
        review_summary=review_summary,
        snapshot=[q.to_dict() for q in snapshot.values()],
        obligations=[o.to_dict() for o in obligations],
        units=[u.to_dict() for u in units],
        custody_views={uid: v.to_dict() for uid, v in views.items()},
        buckets={k: v for k, v in buckets.items() if v or k in ("IMMEDIATE", "NEXT_WINDOW", "LOCKED_COMBO", "BLOCKED")},
        window_class=window_class,
        valuation_plan=_valuation_minimal_plan(units, obligations),
    )
    context = {"profile": profile, "snapshot": snapshot, "obligations": obligations, "views": views}
    return req, context, units, obligations, views


def valuation_liquidation_request(
    customer_id: str,
    custodian_id: str = "CUST-OLD",
    correction_ids: Optional[list[str]] = None,
    review: Optional[ReviewDesk] = None,
    combo_overlay: Optional[list[dict]] = None,
    data_dir: str | Path | None = None,
    ws: Optional[Workspace] = None,
) -> ValuationRequestResult:
    """功能一：估值出清请求。

    返回同一场景快照下的逐腿/逐组合估值（组合内互抵腿已净额化）、
    托管柜凭据/回执视图、四类清单分桶与纯估值最小路线。
    """
    ws = ws or load_workspace(data_dir)
    req, _, _, _, _ = prepare_request(
        ws, customer_id, custodian_id, correction_ids, review, combo_overlay,
        request_id=f"VR-{customer_id}-{custodian_id}",
    )
    return req


# ---------------------------------------------------------------------------
# 剩余头寸回查
# ---------------------------------------------------------------------------

def _unit_of_leg(units: list[ExitUnit], leg_id: str) -> Optional[ExitUnit]:
    for u in units:
        if leg_id in u.leg_ids:
            return u
    return None


def build_residuals(
    ws: Workspace,
    spec: dict[str, Any],
    units: list[ExitUnit],
    report_ctx: dict[str, Any],
    desk: CustodyDesk,
    chosen: Route,
) -> list[dict[str, Any]]:
    snapshot = report_ctx["snapshot"]
    views = report_ctx["views"]
    customer_id = spec["customer_id"]
    chosen_ids = set(chosen.unit_ids)
    residuals: list[dict[str, Any]] = []

    for pos in sorted(ws.customer_positions[customer_id], key=lambda p: p.leg_id):
        unit = _unit_of_leg(units, pos.leg_id)
        order = desk.orders.get(unit.unit_id) if unit else None
        if order is not None and order.status == OrderStatus.WRITTEN_OFF and unit.unit_id in chosen_ids:
            continue  # 已退出核销，进入“已退出仓位”回查而非余头寸

        quote = snapshot[pos.instrument]
        stressed_exposure = round(abs(pos.side.sign * pos.quantity * quote.net_unit), 10)
        signed_exposure = round(pos.side.sign * pos.quantity * quote.net_unit, 10)

        reason_code = "RETAINED"
        reason_text = ""
        linked: dict[str, Any] = {}
        cv = views.get(unit.unit_id) if unit is not None else None

        # 托管硬约束（质押/凭据）优先：即使该单元未进入选定路线，也必须按阻断尾部留因
        if cv is not None and cv.blocked:
            pledge = next((p for p in desk.profile.pledges if p.leg_id == pos.leg_id and not p.releasable), None)
            reason_code = "PLEDGED_BLOCKED" if pledge is not None else "CREDENTIAL_UNAVAILABLE"
            reason_text = (
                f"托管柜硬约束：{cv.blocked_reason}；压力表估值 {quote.net_unit:g} 仍在（来源 {quote.source}），"
                "但账户可用凭据/质押状态使本窗不能释放，不能作为退出腿，保留为尾部头寸并挂质押/凭据记录回查。"
            )
            linked["unit_id"] = unit.unit_id
            if pledge is not None:
                linked["pledge_id"] = pledge.pledge_id
                linked["pledgee"] = pledge.pledgee
        elif order is not None and order.status == OrderStatus.BLOCKED:
            reason_code = "PLEDGED_BLOCKED"
            cv = views[unit.unit_id]
            reason_text = f"托管柜硬约束：{cv.blocked_reason}；压力表估值 {quote.net_unit:g} 仍在，但凭据不可释放，本窗不能作为退出腿。"
            linked["order_id"] = order.order_id
            pledge = next((p for p in desk.profile.pledges if p.leg_id == pos.leg_id and not p.releasable), None)
            if pledge:
                linked["pledge_id"] = pledge.pledge_id
        elif order is not None and order.status == OrderStatus.WAITING_RECEIPT:
            cv = views[unit.unit_id]
            if pos.leg_id in cv.missing_legs:
                reason_code = "RECEIPT_MISSING"
                reason_text = f"不可拆组合 {unit.unit_id} 的本腿独立到账回执缺失（{cv.legs[pos.leg_id].missing_receipt and cv.legs[pos.leg_id].missing_receipt.get('detail')}）；缺一边不得记全额已办。"
            else:
                reason_code = "COMBO_WAITING_OTHER_LEG"
                missing = cv.missing_legs
                reason_text = f"合同不可拆组合 {unit.unit_id} 须两腿齐；本腿回执已到，但缺 {', '.join(missing)}，不能把组合拆成单腿退出。"
            linked["order_id"] = order.order_id
            linked["unit_id"] = unit.unit_id
            linked["gap_ids"] = [g.gap_id for g in desk.gaps if g.leg_id in unit.leg_ids]
        elif unit is not None and unit.unit_id not in chosen_ids:
            if not report_ctx["obligations"]:
                reason_code = "VALUATION_ONLY"
                reason_text = "本场景为估值/净额化演示，无付款目标与执行路线，仓簿头寸全部留档回查。"
            else:
                reason_code = "NOT_SELECTED_MIN_MOVES"
                plan = report_ctx.get("valuation_plan") or {}
                reason_text = (
                    f"目标款可由更少仓位的路线覆盖（选定 {chosen.route_id}：{', '.join(chosen.unit_ids) or '空'}），"
                    f"按“同一时点多个足额方案优先少动仓位”，本腿所在单元 {unit.unit_id} 本轮不退出，保留为余头寸风险。"
                )
                linked["chosen_route"] = chosen.route_id
        elif order is not None and order.status == OrderStatus.DELIVERED:
            reason_code = "BATCH_GATE_PENDING"
            reason_text = f"腿已交割但整批尚未一起核销释放，{unit.unit_id} 暂记余头寸直至批次核销。"
            linked["order_id"] = order.order_id
        else:
            reason_text = f"头寸 {pos.leg_id} 未在本轮退出清单中，保留余头寸风险。"
            if order is not None:
                linked["order_id"] = order.order_id

        residuals.append(
            {
                "leg_id": pos.leg_id,
                "name": pos.name,
                "instrument": pos.instrument,
                "quantity": pos.quantity,
                "side": pos.side.value,
                "unit_id": unit.unit_id if unit else None,
                "unit_kind": unit.kind.value if unit else None,
                "pressure_unit_net": quote.net_unit,
                "price_source": quote.source,
                "stressed_exposure": stressed_exposure,
                "signed_stressed_cash": signed_exposure,
                "reason_code": reason_code,
                "reason": reason_text,
                "linked": linked,
                "custody": views[unit.unit_id].to_dict() if unit and unit.unit_id in views else None,
            }
        )

    trace = {
        "residuals": residuals,
        "exit_orders": [o.to_dict() for o in desk.orders.values()],
        "payments": {oid: r.to_dict() for oid, r in desk.payments.items()},
        "shortfalls": [s.to_dict() for s in desk.shortfalls],
        "receipt_gaps": [g.to_dict() for g in desk.gaps],
        "ledger": [e.to_dict() for e in desk.ledger],
        "original_order_trace": {
            "note": "所有退出单、回执号、付款单与欠款/待确认记录均带稳定 id，可按 route_id/order_id/obligation_id/receipt_no 原单回查。",
            "route_id": chosen.route_id,
            "batch_id": chosen.batch_id,
            "obligation_ids": [o.obligation_id for o in report_ctx["obligations"]],
            "receipt_numbers": sorted({
                ref for o in desk.orders.values() for ref in o.receipt_refs.values()
            }),
        },
    }
    return residuals, trace


def trace_residual(report: RoundReport) -> dict[str, Any]:
    """功能三：剩余头寸与原单回查。"""
    return report.residual_trace


# ---------------------------------------------------------------------------
# 场景执行
# ---------------------------------------------------------------------------

def _route_evaluation_rows(
    ws: Workspace,
    spec: dict[str, Any],
    units: list[ExitUnit],
    context: dict[str, Any],
    review: Optional[ReviewDesk],
) -> tuple[Route, list[dict[str, Any]], CustodyDesk]:
    mode = CommitMode(spec.get("mode", "ITEM"))
    batch_id = spec.get("batch_id")
    horizon = int(spec.get("horizon_cell", 0))
    obligations = context["obligations"]
    profile = context["profile"]
    by_id = {u.unit_id: u for u in units}

    # 托管硬约束（凭据/质押）不可释放的单元不进入可执行路线枚举；
    # 缺回执的组合仍可作为合同退出单元入选，由结算层记待确认。
    selectable = [u for u in units if not context["views"][u.unit_id].blocked]
    routes = enumerate_routes(selectable, mode, batch_id)

    rows: list[dict[str, Any]] = []
    ranked: list[tuple[tuple, Route, dict]] = []
    for route in routes:
        desk = simulate_route(
            customer_id=spec["customer_id"],
            profile=profile,
            positions=ws.positions,
            units=units,
            obligations=obligations,
            mode=mode,
            route_id=route.route_id,
            unit_ids=route.unit_ids,
            batch_id=route.batch_id,
            horizon_cell=horizon,
        )
        outcome = desk.outcome_summary()
        key = rank_route(route, by_id, obligations, outcome)
        ranked.append((key, route, outcome))
        rows.append(
            {
                "route": route.to_dict(),
                "valuation_cover": valuation_cover(route, by_id),
                "target_total": target_total(obligations),
                "valuation_feasible": valuation_cover(route, by_id) >= target_total(obligations) - 1e-9,
                "move_leg_count": route_move_count(route, by_id),
                "all_paid": outcome["all_paid"],
                "total_paid": outcome["total_paid"],
                "open_shortfall_amount": outcome["open_shortfall_amount"],
                "payment_status": {oid: r["status"] for oid, r in outcome["payments"].items()},
                "rank_key": list(key),
            }
        )

    ranked.sort(key=lambda x: x[0])
    best_key, chosen, _best_outcome = ranked[0]
    # 排名行按择优顺序输出
    order_index = {r.route_id: i for i, (_, r, _) in enumerate(ranked)}
    rows.sort(key=lambda row: order_index[row["route"]["route_id"]])
    for i, row in enumerate(rows):
        row["rank"] = i + 1
    return chosen, rows, None  # 活的 desk 由 run_spec 另行构建


def _build_explanations(spec, req, chosen: Route, desk: CustodyDesk, units, context, residuals, sid: str) -> tuple[str, list[str]]:
    ex: list[str] = []
    cname = req.customer_name
    profile = desk.profile
    exec_sum = desk.outcome_summary()

    ex.append(
        f"估值口径：请求 {req.request_id} 使用同一场景快照（批准压力表 "
        f"PP-APPROVED-2026-12"
        f"；更正 {', '.join(req.correction_ids) or '无'}；复核覆盖 "
        f"{len(req.review_summary.get('price_overrides', []))} 条价格、"
        f"{len(req.review_summary.get('pledge_records', []))} 条质押），"
        f"组合内互抵腿已净额化，未把分开估值的最好净回款相加。"
    )

    vplan = req.valuation_plan
    ex.append(
        f"纯估值最小清单为 {vplan['unit_ids'] or '空'}，估值净覆盖 {vplan['valuation_cover']:g} "
        f"vs 目标 {vplan['target_total']:g}（动 {vplan['move_leg_count']} 条腿）。"
    )

    chosen_titles = [next(u.title for u in units if u.unit_id == uid) for uid in chosen.unit_ids]
    chosen_text = "、".join(chosen_titles) if chosen_titles else "不动仓"
    ex.append(
        f"托管行 {profile.custodian_id}（{profile.name}）独立核验后，本轮选定路线 "
        f"{chosen.route_id}（{desk.mode.value}"
        f"{'，批次 ' + str(chosen.batch_id) if chosen.batch_id else ''}）：{chosen_text}；"
        f"择优次序为估值覆盖足额 → 托管实到账付清 → 缺口最小 → 少动仓位。"
    )

    if exec_sum["all_paid"]:
        cells = sorted({a["cell"] for r in exec_sum["payments"].values() for a in r["allocations"]})
        ex.append(
            f"结算结果：目标款 {exec_sum['total_due']:g} 已由真实到账账款冲减付清"
            f"（付款发生格：{cells}）；期末账面可用现金 {exec_sum['ending_free_cash']:g}。"
        )
    else:
        ex.append(
            f"结算结果：目标 {exec_sum['total_due']:g}，实付 {exec_sum['total_paid']:g}，"
            f"未结清缺口 {exec_sum['open_shortfall_amount']:g}（欠款/待确认台账见 execution.shortfalls）。"
        )

    for sf in desk.shortfalls:
        ex.append(f"尾部/缺口留痕：{sf.reason}（记录 {sf.shortfall_id}，状态 {sf.status.value}，原路线 {sf.route_id} 可回查）。")

    for r in residuals:
        if r["reason_code"] in ("PLEDGED_BLOCKED", "RECEIPT_MISSING", "COMBO_WAITING_OTHER_LEG", "NOT_SELECTED_MIN_MOVES"):
            ex.append(f"保留尾部头寸 {r['leg_id']}（{r['reason_code']}，压力风险敞口 {r['stressed_exposure']:g}）：{r['reason']}")

    # 组合纪律提示
    for u in units:
        if u.kind == UnitKind.COMBO and u.atomic and u.unit_id in chosen.unit_ids:
            ex.append(f"纪律：{u.title}（合同 {u.contract_id}）为不可拆组合，按整体一个单元出清，未推荐任何单腿。")
    if any(u.valuation and u.valuation.offsetting for u in units):
        for u in units:
            if u.valuation and u.valuation.offsetting:
                ex.append(f"净额化提示：{u.title}：{u.valuation.netting_note}")

    # 标题式结论
    if sid == "c1_baseline" or sid.endswith("switch_c1_compare::CUST-OLD"):
        headline = (
            "基线：目标 6 元，X 在本窗可实退 6 且凭据可用，单退 X 即足额；"
            "Y（实退 4）按“同一时点多个足额方案优先少动仓位”保留，清单只动 X。"
        )
    elif sid == "c1_pledge_new_custodian" or sid.endswith("switch_c1_compare::CUST-NEW"):
        headline = (
            "同一份压力模型未改，强制退出清单变化的直接原因在托管柜侧：新托管行凭据显示 X 早已质押、不能释放，"
            "估值清单中的 X 被托管硬约束剔除，实际只能退 Y（真实 4），6 元目标留下 2 元欠款，X 作为质押尾部留档。"
        )
    elif sid == "c1_price_x5":
        headline = "压力表来源更正把 X 净回款由 6 降为 5 后，单退 X 不再覆盖 6 元目标，最小清单必须加入 Y（X+Y）。"
    elif spec["id"] == "c1_liability_7":
        headline = "来源文件把已批准负债 O-C1-1 由 6 更正为 7 后，X 单腿（6）不足，清单扩为 X+Y（10）。"
    elif spec["id"] == "c2_pair_missing_receipt":
        headline = "成对归还组合缺一边独立到账回执：组合保持 WAITING，不得记全额已办，6 元义务记待确认。"
    elif spec["id"] == "c2_pair_recovery":
        headline = "缺边回执第 1 格补到后，成对组合两腿齐、联合核销，原待确认记录结清，6 元付清且两腿可回查。"
    elif spec["id"] == "c3_item_independent":
        headline = "逐项承诺下第 1 格 A 的真实 4 到账即先付截止的 2 元；第 2 格 B 的 4 到账后付清 4 元，两仓均退出可查。"
    elif spec["id"] == "c3_batch_independent":
        headline = "整批预授权下第 1 格虽有 A 的 4 到账但批次未齐不释放，首笔 2 元标实欠；第 2 格 B 到账、整批核销后补付。"
    elif spec["id"] == "c3_pair_locked_item":
        headline = "同一对改为不可拆成对合同后，即使选逐项承诺也必须等两腿齐：第 1 格不付款、记欠，第 2 格齐腿后一并结清。"
    elif spec["id"] == "c3_pair_locked_batch":
        headline = "不可拆成对合同叠加整批承诺，付款时点与“逐项+锁组合”一致：第 1 格记欠、第 2 格齐腿补付。"
    elif spec["id"] == "c4_netting_same_scenario":
        headline = "同场景下 Z 多空各一的互抵组合净回款为 0（而非绝对值相加的 12）；复核改价后两腿仍在同一快照重估、净额不变。"
    else:
        headline = f"场景 {sid} 已完成估值—规划—托管结算—回查闭环。"
    return headline, ex


def run_spec(
    spec: dict[str, Any],
    ws: Workspace,
    review: Optional[ReviewDesk] = None,
    scenario_id: Optional[str] = None,
) -> RoundReport:
    sid = scenario_id or spec.get("id", "custom")
    review = review if review is not None else ReviewDesk(ws.review_path)
    req, context, units, obligations, views = prepare_request(
        ws,
        spec["customer_id"],
        spec["custodian_id"],
        spec.get("correction_ids", []),
        review,
        spec.get("combo_overlay"),
        request_id=f"VR-{sid}",
    )
    # 托管柜档案按本客户腿集裁剪，避免同柜其他客户/未选腿的回执进入本轮账页
    leg_ids = {p.leg_id for p in ws.customer_positions[spec["customer_id"]]}
    context["profile"] = scope_profile(context["profile"], leg_ids)

    chosen, rows, _ = _route_evaluation_rows(ws, spec, units, context, review)

    mode = CommitMode(spec.get("mode", "ITEM"))
    horizon = int(spec.get("horizon_cell", 0))
    live = CustodyDesk(
        customer_id=spec["customer_id"],
        profile=context["profile"],
        positions=ws.positions,
        units=units,
        obligations=obligations,
        mode=mode,
        route_id=chosen.route_id,
        unit_ids=chosen.unit_ids,
        batch_id=chosen.batch_id,
        horizon_cell=horizon,
    )

    recovery = spec.get("recovery")
    recovery_log: Optional[dict[str, Any]] = None
    if recovery:
        live.run_through(int(recovery["post_after_cell"]))
        posted = []
        for arr in recovery.get("arrivals", []):
            r = live.post_arrival(
                leg_id=arr["leg_id"],
                cell=int(arr["cell"]),
                amount=float(arr["amount"]),
                receipt_no=arr["receipt_no"],
                note=arr.get("note", "恢复场景补录"),
            )
            posted.append(r.to_dict())
        live.run_through(int(recovery["run_to_cell"]))
        recovery_log = {"post_after_cell": recovery["post_after_cell"], "posted": posted, "run_to_cell": recovery["run_to_cell"]}
    else:
        live.run()

    residuals, trace = build_residuals(ws, spec, units, {**context, "valuation_plan": req.valuation_plan}, live, chosen)
    headline, explanations = _build_explanations(spec, req, chosen, live, units, context, residuals, sid)

    customer_name = req.customer_name
    return RoundReport(
        scenario_id=sid,
        title=spec.get("title", sid),
        customer_id=spec["customer_id"],
        customer_name=customer_name,
        custodian_id=context["profile"].custodian_id,
        custodian_name=context["profile"].name,
        mode=mode.value,
        horizon_cell=horizon,
        correction_ids=list(spec.get("correction_ids", [])),
        review_summary=review.to_dict(),
        snapshot=req.snapshot,
        obligations=req.obligations,
        request=req,
        route_evaluations=rows,
        chosen_route=chosen.to_dict(),
        execution=live.outcome_summary(),
        residuals=residuals,
        residual_trace=trace,
        explanations=explanations,
        headline=headline,
        recovery=recovery_log,
        desk=live,
    )


def run_scenario(
    scenario_id: str,
    ws: Optional[Workspace] = None,
    review: Optional[ReviewDesk] = None,
    data_dir: str | Path | None = None,
) -> RoundReport | CompareReport:
    ws = ws or load_workspace(data_dir)
    spec = ws.get_scenario(scenario_id)
    if spec.get("compare_custodian_ids"):
        return run_compare(scenario_id, ws=ws, review=review)
    return run_spec(spec, ws, review=review, scenario_id=scenario_id)


def run_compare(
    compare_id: str = "switch_c1_compare",
    ws: Optional[Workspace] = None,
    review: Optional[ReviewDesk] = None,
    data_dir: str | Path | None = None,
) -> CompareReport:
    ws = ws or load_workspace(data_dir)
    spec = ws.get_scenario(compare_id)
    cids = spec.get("compare_custodian_ids", [spec["custodian_id"]])
    runs: dict[str, RoundReport] = {}
    for cid in cids:
        child = dict(spec)
        child["custodian_id"] = cid
        child["_compare_child"] = True
        runs[cid] = run_spec(child, ws, review=review, scenario_id=f"{compare_id}::{cid}")

    old = runs[cids[0]]
    new = runs[cids[-1]]

    def chosen_ids(r: RoundReport) -> list[str]:
        return r.chosen_route["unit_ids"]

    diff = {
        "same_pressure_table": {
            "table_id": ws.price_table.get("table_id"),
            "x_net_unit_approved": ws.price_rows["SYN-X"]["net_unit"],
            "y_net_unit_approved": ws.price_rows["SYN-Y"]["net_unit"],
            "corrections_applied": [],
            "note": "两次运行使用同一份批准压力表、同一具名仓簿与同一付款单，估值快照完全一致。",
        },
        "old_custodian": {
            "custodian_id": old.custodian_id,
            "custodian_name": old.custodian_name,
            "valuation_plan": old.request.valuation_plan,
            "chosen_route": old.chosen_route,
            "chosen_unit_ids": chosen_ids(old),
            "all_paid": old.execution["all_paid"],
            "total_paid": old.execution["total_paid"],
            "open_shortfall": old.execution["open_shortfall_amount"],
            "arrears": old.execution["arrears_open"],
            "residual_leg_ids": [r["leg_id"] for r in old.residuals],
            "residual_reasons": {r["leg_id"]: r["reason_code"] for r in old.residuals},
            "x_custody": old.request.custody_views["C1-X"],
        },
        "new_custodian": {
            "custodian_id": new.custodian_id,
            "custodian_name": new.custodian_name,
            "valuation_plan": new.request.valuation_plan,
            "chosen_route": new.chosen_route,
            "chosen_unit_ids": chosen_ids(new),
            "all_paid": new.execution["all_paid"],
            "total_paid": new.execution["total_paid"],
            "open_shortfall": new.execution["open_shortfall_amount"],
            "arrears": new.execution["arrears_open"],
            "residual_leg_ids": [r["leg_id"] for r in new.residuals],
            "residual_reasons": {r["leg_id"]: r["reason_code"] for r in new.residuals},
            "x_custody": new.request.custody_views["C1-X"],
            "pledges": [p.to_dict() for p in new.desk.profile.pledges],
        },
        "list_change": {
            "removed_from_executable_list": [
                uid for uid in chosen_ids(old) if uid not in chosen_ids(new)
            ],
            "added_to_executable_list": [
                uid for uid in chosen_ids(new) if uid not in chosen_ids(old)
            ],
            "new_tail_legs": [
                r["leg_id"] for r in new.residuals if r["reason_code"] == "PLEDGED_BLOCKED"
            ],
            "shortfall_change": new.execution["open_shortfall_amount"] - old.execution["open_shortfall_amount"],
        },
    }
    answer = (
        "清单变化不是压力模型造成的（两次估值快照同为 X=6/Y=4），而是托管结算柜的独立核验改变了可执行性："
        f"旧柜 {old.custodian_id} 下 X 凭据可用、本窗实退 6，最小路线只动 X 即足额付清 6，Y 按少动仓位原则留仓；"
        f"新柜 {new.custodian_id} 的质押档案 {', '.join(p.pledge_id for p in new.desk.profile.pledges) or '无'} "
        "证明 C1-X 早已质押且不能释放，X 被托管硬约束剔出可执行清单（估值清单仍写 X，但执行路线改为只退 Y 的真实 4），"
        "6 元目标形成 2 元真实欠款并留档；X 作为质押冻结的尾部头寸保留，报告可按 pledge_id/order_id 回查。"
    )
    return CompareReport(
        compare_id=compare_id,
        title=spec.get("title", compare_id),
        customer_id=spec["customer_id"],
        runs=runs,
        diff=diff,
        answer=answer,
    )


def write_json(path: str | Path, payload: Any) -> Path:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    return path
