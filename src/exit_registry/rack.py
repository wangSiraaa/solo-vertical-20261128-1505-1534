"""Physical rack records, redundancy checks, versioned registration and locks."""

from __future__ import annotations

import threading
import time
import uuid
from contextlib import contextmanager
from dataclasses import asdict, dataclass, field
from typing import Any, Callable, Dict, Iterable, List, Optional, Tuple


class RackError(RuntimeError):
    pass


class RemovalRejected(RackError):
    def __init__(self, message: str, report: Optional["ConstraintReport"] = None) -> None:
        super().__init__(message)
        self.report = report


class ProtectionConflict(RackError):
    def __init__(self, conflicts: List[Dict[str, str]]) -> None:
        super().__init__(f"protected nodes are already reserved: {conflicts}")
        self.conflicts = conflicts


@dataclass
class Node:
    node_id: str
    asset_no: str
    card_no: str
    name: str
    branch_id: str
    group_ids: List[str] = field(default_factory=list)
    hardware_removable: bool = True
    state: str = "installed"  # installed | reserved | removed
    exit_case_id: Optional[str] = None
    recycling_price: Optional[int] = None

    def asset_sort_key(self) -> Tuple[str, str]:
        return (self.asset_no, self.node_id)

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass
class PowerBranch:
    branch_id: str
    name: str
    required_healthy_spares: int

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass
class ServiceGroup:
    group_id: str
    name: str
    member_node_ids: List[str]
    required_healthy_spares: int

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass
class FaultEvent:
    fault_id: str
    node_id: str
    reported_at: str
    reason: str
    active: bool = True
    resolved_at: Optional[str] = None

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass
class Reservation:
    reservation_id: str
    batch_id: str
    strategy: str
    locked_node_ids: List[str]
    reason: str
    created_at: str
    base_version: int
    status: str = "active"  # active | released | committed | canceled
    released_at: Optional[str] = None

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass
class RemovalBatch:
    batch_id: str
    night: str
    strategy: str
    selected_node_ids: List[str]
    total_price: int
    retained_spares: Dict[str, List[str]]
    violations: List[str]
    version: int
    committed_at: str
    price_by_node: Dict[str, int] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass
class RackEvent:
    event_id: str
    at: str
    kind: str
    payload: Dict[str, Any]
    version: int

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass
class RackRecord:
    version: int = 1
    nodes: Dict[str, Node] = field(default_factory=dict)
    branches: Dict[str, PowerBranch] = field(default_factory=dict)
    groups: Dict[str, ServiceGroup] = field(default_factory=dict)
    faults: List[FaultEvent] = field(default_factory=list)
    reservations: Dict[str, Reservation] = field(default_factory=dict)
    batches: Dict[str, RemovalBatch] = field(default_factory=dict)
    events: List[RackEvent] = field(default_factory=list)

    def active_fault_nodes(self) -> set[str]:
        return {fault.node_id for fault in self.faults if fault.active}

    def to_dict(self) -> Dict[str, Any]:
        return {
            "version": self.version,
            "nodes": {k: v.to_dict() for k, v in self.nodes.items()},
            "branches": {k: v.to_dict() for k, v in self.branches.items()},
            "groups": {k: v.to_dict() for k, v in self.groups.items()},
            "faults": [f.to_dict() for f in self.faults],
            "reservations": {k: r.to_dict() for k, r in self.reservations.items()},
            "batches": {k: b.to_dict() for k, b in self.batches.items()},
            "events": [e.to_dict() for e in self.events],
        }


@dataclass
class MarginCheck:
    scope_type: str
    scope_id: str
    scope_name: str
    required: int
    remaining_healthy: List[str]
    margin: int
    ok: bool

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass
class ConstraintReport:
    feasible: bool
    checks: List[MarginCheck]
    retained_spares: Dict[str, List[str]]
    violations: List[str]

    def to_dict(self) -> Dict[str, Any]:
        return {
            "feasible": self.feasible,
            "checks": [c.to_dict() for c in self.checks],
            "retained_spares": self.retained_spares,
            "violations": self.violations,
        }


def evaluate_constraints(record: RackRecord, selected_ids: Iterable[str]) -> ConstraintReport:
    """Evaluate all service-group and power-branch health margins after removal."""
    selected = set(selected_ids)
    fault_nodes = record.active_fault_nodes()
    checks: List[MarginCheck] = []
    retained: Dict[str, List[str]] = {}
    violations: List[str] = []

    def healthy_remaining(member_ids: List[str]) -> List[str]:
        remaining: List[str] = []
        for node_id in member_ids:
            node = record.nodes.get(node_id)
            if node is None:
                violations.append(f"missing rack node {node_id}")
                continue
            if node_id in selected or node.state == "removed":
                continue
            if node_id in fault_nodes:
                continue
            remaining.append(node_id)
        remaining.sort(key=lambda nid: record.nodes[nid].asset_sort_key())
        return remaining

    for group_id in sorted(record.groups):
        group = record.groups[group_id]
        remaining = healthy_remaining(group.member_node_ids)
        margin = len(remaining) - group.required_healthy_spares
        ok = margin >= 0
        checks.append(
            MarginCheck(
                "service_group",
                group.group_id,
                group.name,
                group.required_healthy_spares,
                remaining,
                margin,
                ok,
            )
        )
        retained[f"group:{group_id}"] = remaining[: max(0, group.required_healthy_spares)]
        if not ok:
            violations.append(
                f"服务组 {group.group_id}({group.name}) 余健康热备 {len(remaining)} "
                f"< 要求 {group.required_healthy_spares}; remaining={remaining}"
            )

    branch_members: Dict[str, List[str]] = {bid: [] for bid in record.branches}
    for node in record.nodes.values():
        if node.branch_id in branch_members:
            branch_members[node.branch_id].append(node.node_id)

    for branch_id in sorted(record.branches):
        branch = record.branches[branch_id]
        remaining = healthy_remaining(branch_members.get(branch_id, []))
        margin = len(remaining) - branch.required_healthy_spares
        ok = margin >= 0
        checks.append(
            MarginCheck(
                "power_branch",
                branch.branch_id,
                branch.name,
                branch.required_healthy_spares,
                remaining,
                margin,
                ok,
            )
        )
        retained[f"branch:{branch_id}"] = remaining[: max(0, branch.required_healthy_spares)]
        if not ok:
            violations.append(
                f"电源支路 {branch.branch_id}({branch.name}) 余健康热备 {len(remaining)} "
                f"< 要求 {branch.required_healthy_spares}; remaining={remaining}"
            )

    return ConstraintReport(
        feasible=not violations and all(c.ok for c in checks),
        checks=checks,
        retained_spares=retained,
        violations=violations,
    )


def all_protected_witness_ids(report: ConstraintReport) -> List[str]:
    ids = {node_id for witnesses in report.retained_spares.values() for node_id in witnesses}
    return sorted(ids)


def protection_targets(
    record: RackRecord,
    selected_ids: Iterable[str],
    report: ConstraintReport,
) -> List[str]:
    """Protect selected machines plus witnesses in scopes touched by this batch.

    Unrelated groups/branches are still checked by ``evaluate_constraints``, but
    their spare identities do not need a short-term lock for this removal case.
    """
    selected = sorted(set(selected_ids))
    affected_keys = set()
    for node_id in selected:
        node = record.nodes[node_id]
        affected_keys.update(f"group:{group_id}" for group_id in node.group_ids)
        affected_keys.add(f"branch:{node.branch_id}")

    targets = set(selected)
    for key in affected_keys:
        targets.update(report.retained_spares.get(key, []))
    return sorted(targets)


class RackLedger:
    """Versioned rack record with a re-entrant lock and condition for waits."""

    def __init__(self, record: Optional[RackRecord] = None) -> None:
        self.record = record or RackRecord()
        self._lock = threading.RLock()
        self._condition = threading.Condition(self._lock)
        self._event_counter = 0

    @contextmanager
    def locked(self):
        with self._condition:
            yield self.record

    def _next_event_id(self, prefix: str) -> str:
        self._event_counter += 1
        return f"EVT-{prefix}-{self._event_counter:04d}-{uuid.uuid4().hex[:6]}"

    def append_event(self, at: str, kind: str, payload: Dict[str, Any]) -> RackEvent:
        event = RackEvent(
            event_id=self._next_event_id(kind.upper().replace("_", "")),
            at=at,
            kind=kind,
            payload=payload,
            version=self.record.version,
        )
        self.record.events.append(event)
        return event

    def report_fault(self, node_id: str, at: str, reason: str, fault_id: Optional[str] = None) -> FaultEvent:
        with self._condition:
            if node_id not in self.record.nodes:
                raise RackError(f"unknown node {node_id}")
            fault = FaultEvent(
                fault_id=fault_id or f"FLT-{node_id}-{len(self.record.faults) + 1:03d}",
                node_id=node_id,
                reported_at=at,
                reason=reason,
                active=True,
            )
            self.record.faults.append(fault)
            self.record.version += 1
            self.append_event(
                at,
                "fault_reported",
                {"fault_id": fault.fault_id, "node_id": node_id, "reason": reason},
            )
            self._condition.notify_all()
            return fault

    def resolve_fault(self, fault_id: str, at: str) -> FaultEvent:
        with self._condition:
            for fault in self.record.faults:
                if fault.fault_id == fault_id:
                    fault.active = False
                    fault.resolved_at = at
                    self.record.version += 1
                    self.append_event(at, "fault_resolved", {"fault_id": fault_id})
                    self._condition.notify_all()
                    return fault
            raise RackError(f"unknown fault {fault_id}")

    def reserve_protected(
        self,
        batch_id: str,
        locked_node_ids: List[str],
        at: str,
        reason: str,
        wait: bool = False,
        timeout: Optional[float] = 10.0,
        on_wait: Optional[Callable[[List[Dict[str, str]]], None]] = None,
    ) -> Reservation:
        """Create a short-term logical protection over candidates and spares."""
        wanted = sorted(set(locked_node_ids))
        with self._condition:
            existing = self.record.reservations.get(f"RES-{batch_id}")
            if existing is not None and existing.status == "active":
                if set(existing.locked_node_ids) == set(wanted):
                    return existing
                raise ProtectionConflict(
                    [
                        {
                            "batch_id": batch_id,
                            "reservation_id": existing.reservation_id,
                            "node_ids": ",".join(existing.locked_node_ids),
                            "reason": "batch already has a different active protection",
                        }
                    ]
                )

            end = None if timeout is None else time.monotonic() + timeout

            while True:
                conflicts: List[Dict[str, str]] = []
                for node_id in wanted:
                    node = self.record.nodes.get(node_id)
                    if node is None:
                        raise RackError(f"cannot protect unknown node {node_id}")
                    if node.state == "removed":
                        raise RackError(f"cannot protect removed node {node_id}")
                    for reservation in self.record.reservations.values():
                        if reservation.status != "active" or reservation.batch_id == batch_id:
                            continue
                        if node_id in reservation.locked_node_ids:
                            conflicts.append(
                                {
                                    "node_id": node_id,
                                    "reservation_id": reservation.reservation_id,
                                    "blocking_batch_id": reservation.batch_id,
                                }
                            )

                if not conflicts:
                    reservation = Reservation(
                        reservation_id=f"RES-{batch_id}",
                        batch_id=batch_id,
                        strategy="protected",
                        locked_node_ids=wanted,
                        reason=reason,
                        created_at=at,
                        base_version=self.record.version,
                        status="active",
                    )
                    self.record.reservations[reservation.reservation_id] = reservation
                    self.record.version += 1
                    self.append_event(
                        at,
                        "protection_reserved",
                        {
                            "reservation_id": reservation.reservation_id,
                            "batch_id": batch_id,
                            "locked_node_ids": wanted,
                            "base_version": reservation.base_version,
                        },
                    )
                    self._condition.notify_all()
                    return reservation

                if not wait:
                    raise ProtectionConflict(conflicts)
                if on_wait is not None:
                    on_wait(conflicts)
                remaining = None if end is None else max(0.0, end - time.monotonic())
                if end is not None and remaining <= 0:
                    raise ProtectionConflict(conflicts)
                self._condition.wait(timeout=0.02 if remaining is None else min(0.02, remaining))

    def cancel_reservation(self, batch_id: str, at: str, reason: str) -> Optional[Reservation]:
        with self._condition:
            reservation = self.record.reservations.get(f"RES-{batch_id}")
            if reservation is None or reservation.status != "active":
                return reservation
            reservation.status = "canceled"
            reservation.released_at = at
            self.record.version += 1
            self.append_event(
                at,
                "protection_canceled",
                {"reservation_id": reservation.reservation_id, "reason": reason},
            )
            self._condition.notify_all()
            return reservation

    def commit_removal(
        self,
        batch_id: str,
        night: str,
        strategy: str,
        selected_node_ids: List[str],
        at: str,
        total_price: int,
        price_by_node: Optional[Dict[str, int]] = None,
        reservation_batch_id: Optional[str] = None,
    ) -> Tuple[RemovalBatch, ConstraintReport]:
        """Atomically re-check the whole batch and register disassembly."""
        selected = sorted(set(selected_node_ids))
        with self._condition:
            report = evaluate_constraints(self.record, selected)
            if not report.feasible:
                raise RemovalRejected(
                    f"batch {batch_id} rejected at commit: redundancy margins insufficient",
                    report,
                )

            for node_id in selected:
                node = self.record.nodes.get(node_id)
                if node is None:
                    raise RemovalRejected(f"batch {batch_id} references unknown node {node_id}")
                if node.state == "removed":
                    raise RemovalRejected(f"node {node_id} is already registered removed")
                if not node.hardware_removable:
                    raise RemovalRejected(f"node {node_id} is not hardware-removable")

            committed_version = self.record.version + 1
            batch = RemovalBatch(
                batch_id=batch_id,
                night=night,
                strategy=strategy,
                selected_node_ids=selected,
                total_price=int(total_price),
                retained_spares=report.retained_spares,
                violations=list(report.violations),
                version=committed_version,
                committed_at=at,
                price_by_node=dict(price_by_node or {}),
            )
            self.record.batches[batch_id] = batch

            for node_id in selected:
                node = self.record.nodes[node_id]
                node.state = "removed"
                self.append_event(
                    at,
                    "node_removed",
                    {
                        "batch_id": batch_id,
                        "node_id": node_id,
                        "asset_no": node.asset_no,
                        "card_no": node.card_no,
                        "version": committed_version,
                    },
                )

            if reservation_batch_id is not None:
                reservation = self.record.reservations.get(f"RES-{reservation_batch_id}")
                if reservation is not None:
                    reservation.status = "committed"
                    reservation.released_at = at

            self.record.version = committed_version
            self.append_event(
                at,
                "removal_committed",
                {
                    "batch_id": batch_id,
                    "night": night,
                    "strategy": strategy,
                    "selected_node_ids": selected,
                    "total_price": total_price,
                    "retained_spares": report.retained_spares,
                    "state_version": committed_version,
                },
            )
            self._condition.notify_all()
            return batch, report

    def query_card(self, card_no: str) -> Optional[Dict[str, Any]]:
        for node in self.record.nodes.values():
            if node.card_no == card_no:
                active_fault = next(
                    (f for f in self.record.faults if f.node_id == node.node_id and f.active),
                    None,
                )
                if node.state == "removed":
                    duty = "REMOVED"
                elif node.state == "reserved":
                    duty = "RESERVED"
                elif active_fault is not None:
                    duty = "ON_DUTY_FAULT"
                else:
                    duty = "ON_DUTY_HEALTHY"
                return {
                    "card_no": card_no,
                    "node_id": node.node_id,
                    "asset_no": node.asset_no,
                    "name": node.name,
                    "state": node.state,
                    "duty_status": duty,
                    "active_fault": active_fault.to_dict() if active_fault else None,
                    "branch_id": node.branch_id,
                    "group_ids": node.group_ids,
                }
        return None

    def query_cards(self, card_numbers: Iterable[str]) -> List[Dict[str, Any]]:
        """Query exact card numbers, including cards whose machines were removed."""
        result: List[Dict[str, Any]] = []
        for card_no in card_numbers:
            info = self.query_card(str(card_no))
            if info is not None:
                result.append(info)
        return result

    def on_duty_cards(self, card_numbers: Optional[Iterable[str]] = None) -> List[Dict[str, Any]]:
        wanted = set(card_numbers) if card_numbers is not None else None
        result: List[Dict[str, Any]] = []
        for card_no in sorted(node.card_no for node in self.record.nodes.values()):
            if wanted is not None and card_no not in wanted:
                continue
            info = self.query_card(card_no)
            assert info is not None
            if info["state"] != "removed":
                result.append(info)
        return result
