"""Deterministic optimal recycling-batch selection under redundancy constraints."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, Iterable, List, Optional, Sequence, Tuple

from .exits import ExitPlan
from .rack import ConstraintReport, RackRecord, RemovalRejected, evaluate_constraints


@dataclass
class RecyclingPlan:
    night: str
    candidate_ids: List[str]
    selected_ids: List[str]
    total_price: int
    prices: Dict[str, int]
    report: ConstraintReport
    mandatory_ids: List[str]
    tie_break: str
    recycling_order: List[Dict[str, object]] = field(default_factory=list)

    def to_dict(self) -> Dict[str, object]:
        return {
            "night": self.night,
            "candidate_ids": self.candidate_ids,
            "selected_ids": self.selected_ids,
            "total_price": self.total_price,
            "prices": self.prices,
            "mandatory_ids": self.mandatory_ids,
            "tie_break": self.tie_break,
            "recycling_order": self.recycling_order,
            "constraint_report": self.report.to_dict(),
        }


def eligible_removal_nodes(
    record: RackRecord,
    exit_plan: ExitPlan,
    night: str,
    candidate_ids: Optional[Sequence[str]] = None,
) -> List[str]:
    """Nodes that are installed, hardware-removable and chain-fully exited."""
    if candidate_ids is None:
        candidate_ids = list(record.nodes)
    eligible: List[str] = []
    for node_id in candidate_ids:
        node = record.nodes.get(node_id)
        if node is None:
            raise RemovalRejected(f"candidate node {node_id} does not exist")
        if node.state != "installed" or not node.hardware_removable:
            continue
        if not node.exit_case_id:
            continue
        case = exit_plan.cases.get(node.exit_case_id)
        if case is None or not exit_plan.is_complete_on(case, night):
            continue
        eligible.append(node_id)
    eligible.sort(key=lambda nid: record.nodes[nid].asset_sort_key())
    return eligible


def _price_for(node_id: str, record: RackRecord, prices: Optional[Dict[str, int]]) -> int:
    if prices is not None and node_id in prices:
        return int(prices[node_id])
    node_price = record.nodes[node_id].recycling_price
    if node_price is None:
        raise RemovalRejected(f"no recycling price specified for {node_id}")
    return int(node_price)


def optimize_recycling(
    record: RackRecord,
    exit_plan: ExitPlan,
    night: str,
    prices: Optional[Dict[str, int]] = None,
    mandatory_ids: Sequence[str] = (),
    candidate_ids: Optional[Sequence[str]] = None,
) -> RecyclingPlan:
    """Enumerate classroom-scale subsets and maximize realizable recovery price.

    Tie rule: equal maximum total price chooses the lexicographically smallest
    sorted asset-number list.  The displayed pickup order is price descending,
    then asset number ascending (``同价按资产号列表排序``).
    """
    candidates = eligible_removal_nodes(record, exit_plan, night, candidate_ids)
    candidate_set = set(candidates)

    mandatory = sorted(set(mandatory_ids), key=lambda nid: record.nodes[nid].asset_sort_key())
    for node_id in mandatory:
        node = record.nodes.get(node_id)
        if node is None:
            raise RemovalRejected(f"mandatory removal node {node_id} does not exist")
        if node_id not in candidate_set:
            reason = "not chain-fully exited"
            if node.state != "installed":
                reason = f"state={node.state}"
            elif not node.hardware_removable:
                reason = "hardware not removable"
            elif not node.exit_case_id:
                reason = "no exit case"
            else:
                case = exit_plan.cases.get(node.exit_case_id)
                reason = f"exit case {node.exit_case_id} not effective by {night}"
            raise RemovalRejected(f"mandatory batch node {node_id} is ineligible: {reason}")

    price_map = {nid: _price_for(nid, record, prices) for nid in candidates}

    best_selected: Optional[Tuple[str, ...]] = None
    best_total = -1
    best_report: Optional[ConstraintReport] = None

    n = len(candidates)
    for mask in range(1 << n):
        selected = tuple(candidates[i] for i in range(n) if mask & (1 << i))
        if not selected:
            continue
        if not all(mid in selected for mid in mandatory):
            continue
        report = evaluate_constraints(record, selected)
        if not report.feasible:
            continue
        total = sum(price_map[nid] for nid in selected)
        asset_list_key = tuple(
            record.nodes[nid].asset_no for nid in sorted(selected, key=lambda x: record.nodes[x].asset_sort_key())
        )
        if (
            best_selected is None
            or total > best_total
            or (total == best_total and asset_list_key < tuple(
                record.nodes[nid].asset_no
                for nid in sorted(best_selected, key=lambda x: record.nodes[x].asset_sort_key())
            ))
        ):
            best_selected = selected
            best_total = total
            best_report = report

    if best_selected is None or best_report is None:
        mandatory_probe = evaluate_constraints(record, mandatory) if mandatory else None
        if mandatory_probe is not None and not mandatory_probe.feasible:
            raise RemovalRejected(
                "no feasible recycling batch contains the mandatory removal request",
                mandatory_probe,
            )
        raise RemovalRejected("no feasible non-empty recycling batch satisfies all margins")

    selected_sorted = sorted(best_selected, key=lambda nid: record.nodes[nid].asset_sort_key())
    order = sorted(
        selected_sorted,
        key=lambda nid: (-price_map[nid], record.nodes[nid].asset_no, nid),
    )
    recycling_order = [
        {
            "order": index + 1,
            "node_id": node_id,
            "asset_no": record.nodes[node_id].asset_no,
            "card_no": record.nodes[node_id].card_no,
            "recycling_price": price_map[node_id],
        }
        for index, node_id in enumerate(order)
    ]

    return RecyclingPlan(
        night=night,
        candidate_ids=candidates,
        selected_ids=selected_sorted,
        total_price=best_total,
        prices=price_map,
        report=best_report,
        mandatory_ids=mandatory,
        tie_break="max total recycling price; equal total -> lexicographically smallest sorted asset-no list; pickup list sorts equal prices by asset no",
        recycling_order=recycling_order,
    )
