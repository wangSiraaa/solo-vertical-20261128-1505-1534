"""Deterministic classroom scenarios covering every rule in the prompt."""

from __future__ import annotations

import threading
from typing import Any, Dict, List, Optional

from .chain import ChainCoord, ChainEvent, ConfirmationChain
from .exits import ExitPlan, build_exit_plan
from .optimize import optimize_recycling
from .rack import (
    ConstraintReport,
    FaultEvent,
    RackLedger,
    RackRecord,
    RemovalRejected,
    ServiceGroup,
    PowerBranch,
    Node,
    protection_targets,
)

DAY1 = "2026-12-02"
DAY2 = "2026-12-03"
NIGHT1 = f"{DAY1}T22:00:00+08:00"
NIGHT2 = f"{DAY2}T22:00:00+08:00"
FAULT_AT = f"{DAY1}T15:10:00+08:00"
CONC_DAY = DAY1
CONC_NIGHT = NIGHT1

B_CARD = "CARD-B002"
H_CARD = "CARD-H003"


class Trace:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self.events: List[Dict[str, Any]] = []
        self._seq = 0

    def add(self, stage: str, **detail: Any) -> Dict[str, Any]:
        with self._lock:
            self._seq += 1
            event = {"seq": self._seq, "stage": stage, **detail}
            self.events.append(event)
            return event

    def list(self) -> List[Dict[str, Any]]:
        with self._lock:
            return [dict(event) for event in self.events]


def rejection_dict(exc: RemovalRejected) -> Dict[str, Any]:
    return {
        "ok": False,
        "error": str(exc),
        "constraint_report": exc.report.to_dict() if exc.report is not None else None,
    }


def plan_summary(plan: ExitPlan) -> Dict[str, Any]:
    return {
        "start_date": plan.start_date,
        "default_quota": plan.default_quota,
        "queue_order": [
            {
                "case_id": cid,
                "validator_id": plan.cases[cid].validator_id,
                "chain_coord": plan.cases[cid].chain_coord.label(),
                "units": plan.cases[cid].requested_units,
            }
            for cid in plan.order
        ],
        "days": [day.to_dict() for day in plan.days],
    }


# ---------------------------------------------------------------------------
# Chain and rack fixtures
# ---------------------------------------------------------------------------


def build_classroom_chain(confirmed_day1_quota: int = 5, adjust_from: Optional[int] = None) -> ConfirmationChain:
    """A/B queue with a weight registration sandwiched between their exits."""
    chain = ConfirmationChain()
    chain.add(
        ChainEvent(
            ChainCoord(1, 100, 0),
            "weight_registered",
            {"validator_id": "A", "node_id": "AST-A001", "weight": 2},
            "CHAIN-W-A-001",
        )
    )
    chain.add(
        ChainEvent(
            ChainCoord(1, 101, 0),
            "exit_submitted",
            {"case_id": "EXIT-A", "validator_id": "A", "node_id": "AST-A001", "units": 2},
            "CHAIN-X-A-001",
        )
    )
    # This registration is confirmed between the A and B exit applications.
    chain.add(
        ChainEvent(
            ChainCoord(1, 102, 0),
            "weight_registered",
            {"validator_id": "B", "node_id": "AST-B002", "weight": 3},
            "CHAIN-W-B-001",
        )
    )
    chain.add(
        ChainEvent(
            ChainCoord(1, 103, 0),
            "exit_submitted",
            {"case_id": "EXIT-B", "validator_id": "B", "node_id": "AST-B002", "units": 3},
            "CHAIN-X-B-001",
        )
    )
    chain.add(
        ChainEvent(
            ChainCoord(1, 104, 0),
            "quota_set",
            {"date": DAY1, "quota": adjust_from if adjust_from is not None else confirmed_day1_quota},
            "CHAIN-Q-D1-INIT",
        )
    )
    if adjust_from is not None:
        chain.add(
            ChainEvent(
                ChainCoord(1, 105, 1),
                "quota_changed",
                {
                    "date": DAY1,
                    "quota": confirmed_day1_quota,
                    "reason": "本地确认链确认第一天独立配额由5改为4",
                },
                "CHAIN-Q-D1-CHANGE",
            )
        )
    return chain


def build_history_replay_chain() -> ConfirmationChain:
    """Sandwiched registration plus a later final weight snapshot that must not rewrite history."""
    chain = ConfirmationChain()
    chain.add(
        ChainEvent(
            ChainCoord(7, 300, 0),
            "weight_registered",
            {"validator_id": "A", "node_id": "AST-A001", "weight": 2},
            "HIST-W-A",
        )
    )
    chain.add(
        ChainEvent(
            ChainCoord(7, 301, 0),
            "exit_submitted",
            {"case_id": "EXIT-HA", "validator_id": "A", "node_id": "AST-A001", "units": 2},
            "HIST-X-A",
        )
    )
    chain.add(
        ChainEvent(
            ChainCoord(7, 302, 0),
            "weight_registered",
            {"validator_id": "B", "node_id": "AST-B002", "weight": 3},
            "HIST-W-B-BETWEEN",
        )
    )
    chain.add(
        ChainEvent(
            ChainCoord(7, 303, 0),
            "exit_submitted",
            {"case_id": "EXIT-HB", "validator_id": "B", "node_id": "AST-B002", "units": 3},
            "HIST-X-B",
        )
    )
    chain.add(
        ChainEvent(ChainCoord(7, 304, 0), "quota_set", {"date": DAY1, "quota": 5}, "HIST-Q1")
    )
    # A later registration changes the final snapshot, after B was accepted/locked.
    chain.add(
        ChainEvent(
            ChainCoord(7, 305, 0),
            "weight_registered",
            {"validator_id": "B", "node_id": "AST-B002", "weight": 9},
            "HIST-W-B-FINAL",
        )
    )
    return chain


def build_basic_rack() -> RackRecord:
    record = RackRecord(version=1)
    record.branches["BR-A"] = PowerBranch("BR-A", "甲机电源支路", 1)
    record.branches["BR-1"] = PowerBranch("BR-1", "乙机与热备电源支路", 1)
    record.branches["BR-2"] = PowerBranch("BR-2", "既有故障所在支路", 1)

    record.groups["G-A"] = ServiceGroup("G-A", "甲机服务组", ["AST-A001"], 0)
    record.groups["G1"] = ServiceGroup("G1", "组网课堂乙机组", ["AST-B002", "AST-H003"], 1)
    # The same healthy H is also listed in a second service group.
    record.groups["G2"] = ServiceGroup("G2", "组网课堂第二共用组", ["AST-A001", "AST-H003"], 1)

    record.nodes["AST-A001"] = Node(
        node_id="AST-A001",
        asset_no="AST-A001",
        card_no="CARD-A001",
        name="验证机甲",
        branch_id="BR-A",
        group_ids=["G-A", "G2"],
        exit_case_id="EXIT-A",
        recycling_price=100,
    )
    record.nodes["AST-B002"] = Node(
        node_id="AST-B002",
        asset_no="AST-B002",
        card_no=B_CARD,
        name="验证机乙",
        branch_id="BR-1",
        group_ids=["G1"],
        exit_case_id="EXIT-B",
        recycling_price=88,
    )
    record.nodes["AST-H003"] = Node(
        node_id="AST-H003",
        asset_no="AST-H003",
        card_no=H_CARD,
        name="可作本组热备的健康机 H（同时列入 G1/G2）",
        branch_id="BR-1",
        group_ids=["G1", "G2"],
        recycling_price=120,
    )
    record.nodes["AST-D005"] = Node(
        node_id="AST-D005",
        asset_no="AST-D005",
        card_no="CARD-D005",
        name="支路常驻健康节点丁",
        branch_id="BR-2",
        group_ids=[],
    )
    record.nodes["AST-F006"] = Node(
        node_id="AST-F006",
        asset_no="AST-F006",
        card_no="CARD-F006",
        name="既有故障节点戊",
        branch_id="BR-2",
        group_ids=[],
        hardware_removable=True,
    )
    record.faults.append(
        FaultEvent(
            fault_id="FLT-EXISTING-F006",
            node_id="AST-F006",
            reported_at="2026-12-01T09:20:00+08:00",
            reason="既有电源支路告警，硬件故障未恢复",
            active=True,
        )
    )
    return record


def build_concurrency_chain() -> ConfirmationChain:
    chain = ConfirmationChain()
    chain.add(
        ChainEvent(
            ChainCoord(9, 500, 0),
            "weight_registered",
            {"validator_id": "B", "node_id": "AST-B002", "weight": 3},
            "CONC-W-B",
        )
    )
    chain.add(
        ChainEvent(
            ChainCoord(9, 501, 0),
            "exit_submitted",
            {"case_id": "EXIT-CONC-B", "validator_id": "B", "node_id": "AST-B002", "units": 3},
            "CONC-X-B",
        )
    )
    chain.add(
        ChainEvent(
            ChainCoord(9, 502, 0),
            "weight_registered",
            {"validator_id": "H", "node_id": "AST-H003", "weight": 2},
            "CONC-W-H",
        )
    )
    chain.add(
        ChainEvent(
            ChainCoord(9, 503, 0),
            "exit_submitted",
            {"case_id": "EXIT-CONC-H", "validator_id": "H", "node_id": "AST-H003", "units": 2},
            "CONC-X-H",
        )
    )
    chain.add(
        ChainEvent(
            ChainCoord(9, 504, 0),
            "quota_set",
            {"date": CONC_DAY, "quota": 5},
            "CONC-Q1",
        )
    )
    return chain


def build_concurrency_record() -> RackRecord:
    record = RackRecord(version=1)
    record.branches["BR-CONC"] = PowerBranch("BR-CONC", "并发试验支路", 1)
    record.groups["GC"] = ServiceGroup("GC", "并发共用冗余组", ["AST-B002", "AST-H003"], 1)
    record.nodes["AST-B002"] = Node(
        node_id="AST-B002",
        asset_no="AST-B002",
        card_no=B_CARD,
        name="验证机乙（本案候拆）",
        branch_id="BR-CONC",
        group_ids=["GC"],
        exit_case_id="EXIT-CONC-B",
        recycling_price=90,
    )
    record.nodes["AST-H003"] = Node(
        node_id="AST-H003",
        asset_no="AST-H003",
        card_no=H_CARD,
        name="链上已全退且担任本案热备的健康机 H",
        branch_id="BR-CONC",
        group_ids=["GC"],
        exit_case_id="EXIT-CONC-H",
        recycling_price=150,
    )
    return record


def build_final_chain() -> ConfirmationChain:
    chain = ConfirmationChain()
    coords = [
        (4, 400, 0, "weight_registered", "CHAIN-F-W-A", {"validator_id": "A", "node_id": "AST-A001", "weight": 2}),
        (4, 401, 0, "exit_submitted", "CHAIN-F-X-A", {"case_id": "EXIT-A", "validator_id": "A", "node_id": "AST-A001", "units": 2}),
        (4, 402, 0, "weight_registered", "CHAIN-F-W-B", {"validator_id": "B", "node_id": "AST-B002", "weight": 3}),
        (4, 403, 0, "exit_submitted", "CHAIN-F-X-B", {"case_id": "EXIT-B", "validator_id": "B", "node_id": "AST-B002", "units": 3}),
        (4, 404, 0, "quota_set", "CHAIN-F-Q-D1", {"date": DAY1, "quota": 5}),
        (4, 405, 0, "weight_registered", "CHAIN-F-W-C", {"validator_id": "C", "node_id": "AST-C004", "weight": 1}),
        (4, 406, 0, "exit_submitted", "CHAIN-F-X-C", {"case_id": "EXIT-C", "validator_id": "C", "node_id": "AST-C004", "units": 1}),
        (4, 407, 0, "weight_registered", "CHAIN-F-W-E", {"validator_id": "E", "node_id": "AST-E007", "weight": 1}),
        (4, 408, 0, "exit_submitted", "CHAIN-F-X-E", {"case_id": "EXIT-E", "validator_id": "E", "node_id": "AST-E007", "units": 1}),
        (4, 409, 0, "quota_set", "CHAIN-F-Q-D2", {"date": DAY2, "quota": 5}),
    ]
    for batch, height, pos, kind, event_id, payload in coords:
        chain.add(ChainEvent(ChainCoord(batch, height, pos), kind, payload, event_id))
    return chain


def build_final_record() -> RackRecord:
    record = RackRecord(version=1)
    record.branches["BR-1"] = PowerBranch("BR-1", "甲组乙机与共享热备支路", 1)
    record.branches["BR-2"] = PowerBranch("BR-2", "丙机与既有故障支路", 1)
    record.branches["BR-3"] = PowerBranch("BR-3", "戊机独占热备支路", 1)

    # H is explicitly listed in both service groups and must count in both.
    record.groups["G1"] = ServiceGroup("G1", "第一夜班服务组", ["AST-A001", "AST-B002", "AST-H003"], 1)
    record.groups["G2"] = ServiceGroup("G2", "第二夜班服务组", ["AST-C004", "AST-H003"], 1)
    record.groups["G3"] = ServiceGroup("G3", "戊机独占冗余组", ["AST-E007"], 1)

    record.nodes["AST-A001"] = Node(
        "AST-A001", "AST-A001", "CARD-A001", "验证机甲", "BR-1", ["G1"],
        exit_case_id="EXIT-A", recycling_price=120,
    )
    record.nodes["AST-B002"] = Node(
        "AST-B002", "AST-B002", B_CARD, "验证机乙", "BR-1", ["G1"],
        exit_case_id="EXIT-B", recycling_price=120,
    )
    record.nodes["AST-H003"] = Node(
        "AST-H003", "AST-H003", H_CARD, "两组共用健康热备 H", "BR-1", ["G1", "G2"],
        recycling_price=200,
    )
    record.nodes["AST-C004"] = Node(
        "AST-C004", "AST-C004", "CARD-C004", "验证机丙", "BR-2", ["G2"],
        exit_case_id="EXIT-C", recycling_price=150,
    )
    record.nodes["AST-D005"] = Node(
        "AST-D005", "AST-D005", "CARD-D005", "支路常驻健康节点丁", "BR-2", [],
        recycling_price=None,
    )
    record.nodes["AST-F006"] = Node(
        "AST-F006", "AST-F006", "CARD-F006", "既有故障节点戊", "BR-2", [],
        hardware_removable=True,
    )
    record.nodes["AST-E007"] = Node(
        "AST-E007", "AST-E007", "CARD-E007", "高价但独占热备的验证机戊", "BR-3", ["G3"],
        exit_case_id="EXIT-E", recycling_price=500,
    )
    record.faults.append(
        FaultEvent(
            "FLT-F006-FINAL", "AST-F006", "2026-12-01T18:00:00+08:00",
            "既有故障未恢复，不计健康余量", True,
        )
    )
    return record


# ---------------------------------------------------------------------------
# Scenario runners
# ---------------------------------------------------------------------------


def run_queue_scenarios() -> Dict[str, Any]:
    five_chain = build_classroom_chain(5)
    five_plan = build_exit_plan(five_chain, DAY1, 5)

    four_chain = build_classroom_chain(confirmed_day1_quota=4, adjust_from=5)
    four_plan = build_exit_plan(four_chain, DAY1, 5)

    history_chain = build_history_replay_chain()
    history_plan = build_exit_plan(history_chain, DAY1, 5)
    b_case = history_plan.cases["EXIT-HB"]
    history_day1 = history_plan.days[0]

    return {
        "baseline_quota5": {
            "chain": five_chain.to_dicts(),
            "plan": five_plan.to_dict(),
            "conclusion": "首日配额5恰好依次分配甲2、乙3；乙在2026-12-02当日最后一份生效，当晚可拆。",
        },
        "chain_adjusted_quota4": {
            "chain": four_chain.to_dicts(),
            "plan": four_plan.to_dict(),
            "conclusion": "确认链把首日配额改为4后，甲先占2，乙仅分到2；乙余1保留队首并在次日生效，首晚不可拆。",
        },
        "weight_replay": {
            "chain": history_chain.to_dicts(),
            "plan_summary": plan_summary(history_plan),
            "checks": {
                "b_weight_at_acceptance": b_case.locked_weight,
                "b_locked_exit_units": b_case.requested_units,
                "b_day1_end_effective_weight": history_day1.end_effective_weights["B"],
                "later_final_registered_weight": history_chain.replay().weights["B"],
                "naive_final_snapshot_would_show": history_chain.replay().weights["B"]
                - sum(item.units for item in b_case.allocations),
                "rule": "夹在两笔申请之间的权重登记按链序重放；受理后锁定3，后续最终权重9不得套回历史日。",
            },
        },
    }


def _basic_prices() -> Dict[str, int]:
    return {"AST-A001": 100, "AST-B002": 88, "AST-H003": 120}


def run_basic_success(strategy: str) -> Dict[str, Any]:
    chain = build_classroom_chain(5)
    plan = build_exit_plan(chain, DAY1, 5)
    ledger = RackLedger(build_basic_rack())
    trace = Trace()
    prices = {"AST-B002": 88}
    batch_id = "B-OK-PROTECTED" if strategy == "protected" else "B-OK-LATE"
    at_prepare = f"{DAY1}T21:00:00+08:00"
    at_commit = f"{DAY1}T22:10:00+08:00"

    if strategy == "protected":
        planned = optimize_recycling(
            ledger.record, plan, NIGHT1, prices,
            mandatory_ids=["AST-B002"], candidate_ids=["AST-B002"],
        )
        locked = protection_targets(ledger.record, planned.selected_ids, planned.report)
        trace.add(
            "candidate_plan",
            at=at_prepare,
            version=ledger.record.version,
            selected=planned.selected_ids,
            total_price=planned.total_price,
            retained_spares=planned.report.retained_spares,
        )
        reservation = ledger.reserve_protected(
            batch_id, locked, at=at_prepare,
            reason="本批候拆乙机及唯一需要留架的健康热备 H 短期保护",
        )
        trace.add(
            "protection_reserved",
            at=at_prepare,
            reservation_id=reservation.reservation_id,
            locked_node_ids=locked,
            base_version=reservation.base_version,
        )
        batch, report = ledger.commit_removal(
            batch_id, NIGHT1, "protected", planned.selected_ids, at_commit,
            total_price=planned.total_price, price_by_node=planned.prices,
            reservation_batch_id=batch_id,
        )
        trace.add(
            "removal_committed",
            at=at_commit,
            batch_id=batch.batch_id,
            state_version=batch.version,
            selected=batch.selected_node_ids,
            retained_spares=report.retained_spares,
        )
        reservation_dict = reservation.to_dict()
    else:
        candidate = optimize_recycling(
            ledger.record, plan, NIGHT1, prices,
            mandatory_ids=["AST-B002"], candidate_ids=["AST-B002"],
        )
        trace.add(
            "candidate_list_without_protection",
            at=at_prepare,
            version=ledger.record.version,
            selected=candidate.selected_ids,
            retained_spares=candidate.report.retained_spares,
            note="形成候拆清单时不加锁；保留候选快照但不把未来状态当成已办登记",
        )
        with ledger.locked():
            fresh = optimize_recycling(
                ledger.record, plan, NIGHT1, prices,
                mandatory_ids=["AST-B002"], candidate_ids=["AST-B002"],
            )
            batch, report = ledger.commit_removal(
                batch_id, NIGHT1, "late-confirm", fresh.selected_ids, at_commit,
                total_price=fresh.total_price, price_by_node=fresh.prices,
            )
        trace.add(
            "late_recheck_and_commit",
            at=at_commit,
            recomputed_selected=fresh.selected_ids,
            state_version=batch.version,
            retained_spares=report.retained_spares,
            same_registration=True,
        )
        reservation_dict = None

    cards_after = ledger.query_cards(["CARD-A001", B_CARD, H_CARD, "CARD-D005", "CARD-F006"])
    return {
        "ok": True,
        "strategy": strategy,
        "conclusion": "配额5且 H 为真实健康热备时，乙机链上已全退，两种路径均在第一晚办妥乙机拆机。",
        "plan": planned.to_dict() if strategy == "protected" else candidate.to_dict(),
        "reservation": reservation_dict,
        "batch": batch.to_dict(),
        "constraint_report": report.to_dict(),
        "trace": trace.list(),
        "cards_after": cards_after,
    }


def run_quota_four_blocked() -> Dict[str, Any]:
    chain = build_classroom_chain(confirmed_day1_quota=4, adjust_from=5)
    plan = build_exit_plan(chain, DAY1, 5)
    ledger = RackLedger(build_basic_rack())
    case_b = plan.cases["EXIT-B"]
    complete = plan.is_complete_on(case_b, NIGHT1)

    rejection: Optional[Dict[str, Any]] = None
    try:
        optimize_recycling(
            ledger.record, plan, NIGHT1, {"AST-B002": 88},
            mandatory_ids=["AST-B002"], candidate_ids=["AST-B002"],
        )
    except RemovalRejected as exc:
        rejection = rejection_dict(exc)

    return {
        "ok": False,
        "strategy": "queue_gate",
        "b_remaining_after_day1": plan.days[0].queue_head_case_id and next(
            item.remaining_after
            for day in plan.days[:1]
            for item in day.allocations
            if item.case_id == "EXIT-B"
        ),
        "b_last_effective_day": case_b.last_effective_day,
        "complete_on_first_night": complete,
        "day1_queue_head": plan.days[0].queue_head_case_id,
        "optimization_rejection": rejection,
        "cards_after": ledger.query_cards([B_CARD, H_CARD]),
        "conclusion": "首日配额改为4后乙尚有1份未轮到，最后生效日为次日；首晚链上未全退，拆机单不得办理。",
    }


def run_fault_rejection(strategy: str) -> Dict[str, Any]:
    chain = build_classroom_chain(5)
    plan = build_exit_plan(chain, DAY1, 5)
    ledger = RackLedger(build_basic_rack())
    trace = Trace()
    prices = {"AST-B002": 88}
    batch_id = f"B-FAULT-{strategy.upper()}"
    prepare_at = f"{DAY1}T14:00:00+08:00"
    commit_at = f"{DAY1}T22:05:00+08:00"

    planned = optimize_recycling(
        ledger.record, plan, NIGHT1, prices,
        mandatory_ids=["AST-B002"], candidate_ids=["AST-B002"],
    )
    trace.add("candidate_before_afternoon_fault", at=prepare_at, selected=planned.selected_ids,
              retained=planned.report.retained_spares)

    reservation = None
    if strategy == "protected":
        locked = protection_targets(ledger.record, planned.selected_ids, planned.report)
        reservation = ledger.reserve_protected(
            batch_id, locked, at=prepare_at,
            reason="候拆乙与留架热备 H 的短期保护",
        )
        trace.add("protection_reserved_before_fault", at=prepare_at, locked=locked)

    fault = ledger.report_fault(
        "AST-H003", FAULT_AT, "热备机 H 当天下午实报故障，健康余量归零",
        fault_id="FLT-H-AFTERNOON",
    )
    recompute = evaluate_constraints_direct(ledger, ["AST-B002"])
    trace.add(
        "actual_fault_recomputed",
        at=FAULT_AT,
        fault_id=fault.fault_id,
        record_version=ledger.record.version,
        feasible=recompute.feasible,
        violations=recompute.violations,
    )

    outcome: Dict[str, Any]
    try:
        if strategy == "protected":
            batch, report = ledger.commit_removal(
                batch_id, NIGHT1, "protected", planned.selected_ids, commit_at,
                total_price=planned.total_price, price_by_node=planned.prices,
                reservation_batch_id=batch_id,
            )
            outcome = {"ok": True, "batch": batch.to_dict(), "report": report.to_dict()}
        else:
            with ledger.locked():
                fresh = optimize_recycling(
                    ledger.record, plan, NIGHT1, prices,
                    mandatory_ids=["AST-B002"], candidate_ids=["AST-B002"],
                )
            outcome = {"ok": True, "fresh_plan": fresh.to_dict()}
    except RemovalRejected as exc:
        outcome = rejection_dict(exc)
        if strategy == "protected":
            ledger.cancel_reservation(batch_id, commit_at, "实际故障后重算不满足热备余量，退回拆机单并释放保护")
            trace.add("order_returned_and_protection_canceled", at=commit_at, reason=str(exc))
        else:
            trace.add("late_confirm_recomputed_and_returned", at=commit_at, reason=str(exc))

    cards_after = ledger.query_cards([B_CARD, H_CARD, "CARD-F006"])
    return {
        "ok": bool(outcome.get("ok")),
        "strategy": strategy,
        "fault": fault.to_dict(),
        "pre_fault_plan": planned.to_dict(),
        "reservation": reservation.to_dict() if reservation else None,
        "outcome": outcome,
        "trace": trace.list(),
        "cards_after": cards_after,
        "conclusion": "配额仍为5且乙已全退，但热备 H 下午实报故障；两路在实际故障后重算均退回乙机拆机单。",
    }


def evaluate_constraints_direct(ledger: RackLedger, selected: List[str]) -> ConstraintReport:
    from .rack import evaluate_constraints

    return evaluate_constraints(ledger.record, selected)


def run_protected_concurrency() -> Dict[str, Any]:
    chain = build_concurrency_chain()
    plan = build_exit_plan(chain, CONC_DAY, 5)
    ledger = RackLedger(build_concurrency_record())
    trace = Trace()

    plan_b = optimize_recycling(
        ledger.record, plan, CONC_NIGHT, {"AST-B002": 90},
        mandatory_ids=["AST-B002"], candidate_ids=["AST-B002"],
    )
    locked_b = protection_targets(ledger.record, plan_b.selected_ids, plan_b.report)
    res_b = ledger.reserve_protected(
        "P1-B", locked_b, at=f"{CONC_DAY}T20:00:00+08:00",
        reason="第一案保护候拆乙及其唯一热备 H",
    )
    trace.add("first_batch_protected", batch_id="P1-B", locked=locked_b,
              retained=plan_b.report.retained_spares, version=res_b.base_version)

    waiting_event = threading.Event()
    worker_result: Dict[str, Any] = {}
    worker_error: Optional[str] = None

    def second_worker() -> None:
        nonlocal worker_error, worker_result
        logged_wait = False
        try:
            def on_wait(conflicts: List[Dict[str, str]]) -> None:
                nonlocal logged_wait
                if not logged_wait:
                    trace.add("second_batch_blocked_by_protection",
                              batch_id="P2-H", conflicts=conflicts,
                              note="第二批要拆的 H 是第一案受保护健康热备，等待第一案实办")
                    logged_wait = True
                waiting_event.set()

            res_h = ledger.reserve_protected(
                "P2-H", ["AST-H003"], at=f"{CONC_DAY}T20:01:00+08:00",
                reason="第二批候选 H 的候选保护", wait=True, timeout=5.0, on_wait=on_wait,
            )
            trace.add("second_batch_acquired_after_first_commit",
                      reservation_id=res_h.reservation_id, locked=res_h.locked_node_ids)

            # Recompute against the new real rack margin after P1 removed B.
            fresh_h = optimize_recycling(
                ledger.record, plan, CONC_NIGHT, {"AST-H003": 150},
                mandatory_ids=["AST-H003"], candidate_ids=["AST-H003"],
            )
            batch_h, report_h = ledger.commit_removal(
                "P2-H", CONC_NIGHT, "protected", fresh_h.selected_ids,
                f"{CONC_DAY}T20:06:00+08:00", total_price=fresh_h.total_price,
                price_by_node=fresh_h.prices, reservation_batch_id="P2-H",
            )
            worker_result["ok"] = True
            worker_result["batch"] = batch_h.to_dict()
            worker_result["report"] = report_h.to_dict()
        except RemovalRejected as exc:
            worker_result = rejection_dict(exc)
            worker_result["rearrangement"] = "挂起第二批 H：第一案实办后 B 已下架，H 成为该组唯一剩余节点；再拆 H 将使健康余量为0。需先补登/调入健康热备后重排。"
            ledger.cancel_reservation("P2-H", f"{CONC_DAY}T20:06:30+08:00",
                                      "按新真实余量重算不达标，第二批挂起")
            trace.add("second_batch_suspended_after_recompute", **{
                "error": str(exc), "violations": exc.report.violations if exc.report else []
            })
        except Exception as exc:  # pragma: no cover - diagnostic guard for demo thread
            worker_error = repr(exc)
            worker_result["ok"] = False
            worker_result["error"] = worker_error

    thread = threading.Thread(target=second_worker, name="protected-second-batch")
    thread.start()
    if not waiting_event.wait(timeout=2.0):
        trace.add("wait_event_timeout", note="second worker did not reach protection wait")

    trace.add("first_batch_actual_commit", at=f"{CONC_DAY}T20:05:00+08:00", batch_id="P1-B")
    batch_b, report_b = ledger.commit_removal(
        "P1-B", CONC_NIGHT, "protected", plan_b.selected_ids,
        f"{CONC_DAY}T20:05:00+08:00", total_price=plan_b.total_price,
        price_by_node=plan_b.prices, reservation_batch_id="P1-B",
    )
    thread.join(timeout=5.0)

    cards = ledger.query_cards([B_CARD, H_CARD])
    return {
        "strategy": "protected",
        "threaded_wait_observed": waiting_event.is_set() and not thread.is_alive(),
        "thread_error": worker_error,
        "first_batch": {
            "ok": True,
            "batch": batch_b.to_dict(),
            "report": report_b.to_dict(),
            "reservation": ledger.record.reservations["RES-P1-B"].to_dict(),
        },
        "second_batch": worker_result,
        "trace": trace.list(),
        "cards_after": cards,
        "conclusion": "先保护的一路中，第二批 H 被第一案对 H 的热备保护挡住，等乙机本案实办后才继续；随后按新余量重算，H 拆机不达标而挂起。",
    }


def run_late_concurrency() -> Dict[str, Any]:
    chain = build_concurrency_chain()
    plan = build_exit_plan(chain, CONC_DAY, 5)
    ledger = RackLedger(build_concurrency_record())
    trace = Trace()

    plan_b_candidate = optimize_recycling(
        ledger.record, plan, CONC_NIGHT, {"AST-B002": 90},
        mandatory_ids=["AST-B002"], candidate_ids=["AST-B002"],
    )
    trace.add(
        "first_batch_candidate_formed_no_protection",
        batch_id="P1-B", version=ledger.record.version,
        selected=plan_b_candidate.selected_ids,
        retained=plan_b_candidate.report.retained_spares,
        note="清单只作候选，不锁原机架记录",
    )

    # Second batch reaches the late-confirm registration first.  At this moment
    # B is still physically installed and healthy, so it can count as the group's
    # remaining spare after H is removed.
    second_outcome: Dict[str, Any]
    try:
        with ledger.locked():
            plan_h = optimize_recycling(
                ledger.record, plan, CONC_NIGHT, {"AST-H003": 150},
                mandatory_ids=["AST-H003"], candidate_ids=["AST-H003"],
            )
            batch_h, report_h = ledger.commit_removal(
                "P2-H", CONC_NIGHT, "late-confirm", plan_h.selected_ids,
                f"{CONC_DAY}T20:03:00+08:00", total_price=plan_h.total_price,
                price_by_node=plan_h.prices,
            )
        second_outcome = {"ok": True, "batch": batch_h.to_dict(), "report": report_h.to_dict()}
        trace.add("second_batch_committed_first", batch_id="P2-H",
                  state_version=batch_h.version, selected=batch_h.selected_node_ids,
                  remaining_healthy=report_h.checks[0].remaining_healthy)
    except RemovalRejected as exc:
        second_outcome = rejection_dict(exc)
        trace.add("second_batch_unexpected_rejection", **second_outcome)

    first_outcome: Dict[str, Any]
    try:
        with ledger.locked():
            fresh_b = optimize_recycling(
                ledger.record, plan, CONC_NIGHT, {"AST-B002": 90},
                mandatory_ids=["AST-B002"], candidate_ids=["AST-B002"],
            )
            batch_b, report_b = ledger.commit_removal(
                "P1-B", CONC_NIGHT, "late-confirm", fresh_b.selected_ids,
                f"{CONC_DAY}T20:05:00+08:00", total_price=fresh_b.total_price,
                price_by_node=fresh_b.prices,
            )
        first_outcome = {"ok": True, "batch": batch_b.to_dict(), "report": report_b.to_dict()}
        trace.add("first_batch_late_recheck_committed", batch_id="P1-B")
    except RemovalRejected as exc:
        first_outcome = rejection_dict(exc)
        first_outcome["rearrangement"] = "第一案临办时在同一次登记中重算整批：H 已被第二批拆走，若再拆 B，GC 组健康余量为0；本批挂起，等待补入健康热备或改选批次。"
        trace.add("first_batch_recomputed_and_suspended", batch_id="P1-B",
                  violations=exc.report.violations if exc.report else [])

    cards = ledger.query_cards([B_CARD, H_CARD])
    return {
        "strategy": "late-confirm",
        "second_batch": second_outcome,
        "first_batch": first_outcome,
        "trace": trace.list(),
        "cards_after": cards,
        "conclusion": "临办确认一路不预先保护，第二批 H 可先办；当时 B 仍在架并计入余量。第一案随后按新真实余量重算，因 H 已下架而挂起/需重排。",
    }


def run_final_night() -> Dict[str, Any]:
    chain = build_final_chain()
    plan = build_exit_plan(chain, DAY1, 5)
    ledger = RackLedger(build_final_record())
    prices = {
        "AST-A001": 120,
        "AST-B002": 120,
        "AST-H003": 200,
        "AST-C004": 150,
        "AST-D005": 0,
        "AST-F006": 0,
        "AST-E007": 500,
    }

    candidate_plan = optimize_recycling(
        ledger.record, plan, NIGHT2, prices, mandatory_ids=(), candidate_ids=None,
    )

    with ledger.locked():
        final_plan = optimize_recycling(
            ledger.record, plan, NIGHT2, prices, mandatory_ids=(), candidate_ids=None,
        )
        batch, report = ledger.commit_removal(
            "FINAL-NIGHT-2", NIGHT2, "late-confirm-optimal", final_plan.selected_ids,
            f"{DAY2}T22:30:00+08:00", total_price=final_plan.total_price,
            price_by_node=final_plan.prices,
        )

    cards = ledger.query_cards([
        "CARD-A001", B_CARD, H_CARD, "CARD-C004", "CARD-D005", "CARD-F006", "CARD-E007",
    ])
    excluded = [
        {
            "node_id": "AST-E007",
            "asset_no": "AST-E007",
            "price": 500,
            "reason": "E 是 G3 与 BR-3 唯一要求留架的健康热备；选它会使该组/支路余量为0，故高价也不可兑现。",
        },
        {
            "node_id": "AST-H003",
            "asset_no": "AST-H003",
            "price": 200,
            "reason": "H 没有退出单/未进入链上全退候选；它是 G1、G2 共用热备，必须留架。",
        },
    ]
    return {
        "exit_plan": plan.to_dict(),
        "operator_prices": prices,
        "candidate_optimization": candidate_plan.to_dict(),
        "committed_optimal_batch": batch.to_dict(),
        "final_constraint_report": report.to_dict(),
        "excluded_or_retained": excluded,
        "cards_after_removal": cards,
        "handover": {
            "successor_note": (
                "退出明细按生效日交付：2026-12-02 配额5分配甲2、乙3；"
                "2026-12-03 配额5分配丙1、戊1。最优可兑现回收单为 "
                "AST-C004(150) → AST-A001(120) → AST-B002(120)，总价390；"
                "H 同时满足 G1/G2 热备，丁满足 BR-2，戊因独占热备不拆。"
            ),
        },
    }


def build_classroom_report() -> Dict[str, Any]:
    return {
        "title": "组网课堂退出登记簿：全场景运行报告",
        "narrative_dates": {"day1": DAY1, "day2": DAY2, "night1": NIGHT1, "night2": NIGHT2, "fault_at": FAULT_AT},
        "queue_scenarios": run_queue_scenarios(),
        "basic_success": {
            "protected": run_basic_success("protected"),
            "late_confirm": run_basic_success("late"),
        },
        "quota_four_first_night_blocked": run_quota_four_blocked(),
        "afternoon_fault_returns_order": {
            "protected": run_fault_rejection("protected"),
            "late_confirm": run_fault_rejection("late"),
        },
        "concurrency_experiment": {
            "protected_waits_for_first_commit": run_protected_concurrency(),
            "late_confirm_second_goes_first": run_late_concurrency(),
        },
        "final_two_group_shared_spare_night": run_final_night(),
    }
