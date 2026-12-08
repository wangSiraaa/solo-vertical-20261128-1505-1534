"""Exit-queue acceptance and independent daily quota allocation."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import Any, Dict, List, Optional

from .chain import ChainCoord, ConfirmationChain


class ExitRegistryError(RuntimeError):
    """Base class for exit-ledger rule violations."""


class DuplicateOpenExit(ExitRegistryError):
    pass


class InsufficientLockedWeight(ExitRegistryError):
    pass


class InvalidQuota(ExitRegistryError):
    pass


@dataclass
class AllocationItem:
    case_id: str
    validator_id: str
    node_id: str
    chain_coord: ChainCoord
    day: str
    units: int
    sequence: int
    remaining_before: int
    remaining_after: int

    def to_dict(self) -> Dict[str, Any]:
        return {
            "case_id": self.case_id,
            "validator_id": self.validator_id,
            "node_id": self.node_id,
            "chain_coord": self.chain_coord.label(),
            "day": self.day,
            "units": self.units,
            "sequence": self.sequence,
            "remaining_before": self.remaining_before,
            "remaining_after": self.remaining_after,
        }


@dataclass
class ExitCase:
    case_id: str
    validator_id: str
    node_id: str
    requested_units: int
    locked_weight: int
    chain_coord: ChainCoord
    status: str = "open"
    remaining: int = 0
    allocations: List[AllocationItem] = field(default_factory=list)

    def __post_init__(self) -> None:
        if self.remaining == 0:
            self.remaining = self.requested_units

    @property
    def last_effective_day(self) -> Optional[str]:
        return max((item.day for item in self.allocations), default=None)

    @property
    def fully_effective(self) -> bool:
        return self.remaining == 0 and bool(self.allocations)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "case_id": self.case_id,
            "validator_id": self.validator_id,
            "node_id": self.node_id,
            "requested_units": self.requested_units,
            "locked_weight": self.locked_weight,
            "chain_coord": self.chain_coord.label(),
            "status": self.status,
            "remaining": self.remaining,
            "last_effective_day": self.last_effective_day,
            "fully_effective": self.fully_effective,
            "allocations": [item.to_dict() for item in self.allocations],
        }


@dataclass
class DayPlan:
    day: str
    quota_total: int
    quota_used: int
    quota_remaining: int
    queue_head_case_id: Optional[str] = None
    allocations: List[AllocationItem] = field(default_factory=list)
    end_effective_weights: Dict[str, int] = field(default_factory=dict)
    notes: List[str] = field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "day": self.day,
            "quota_total": self.quota_total,
            "quota_used": self.quota_used,
            "quota_remaining": self.quota_remaining,
            "queue_head_case_id": self.queue_head_case_id,
            "allocations": [item.to_dict() for item in self.allocations],
            "end_effective_weights": self.end_effective_weights,
            "notes": self.notes,
        }


@dataclass
class ExitPlan:
    start_date: str
    default_quota: int
    order: List[str]
    cases: Dict[str, ExitCase]
    days: List[DayPlan]

    def case_for_node(self, node_id: str) -> Optional[ExitCase]:
        for case in self.cases.values():
            if case.node_id == node_id:
                return case
        return None

    def is_complete_on(self, case: ExitCase, night: str) -> bool:
        """A night may remove a machine only after its last effective day."""
        if not case.fully_effective or case.last_effective_day is None:
            return False
        return case.last_effective_day <= night[:10]

    def allocation_detail_rows(self) -> List[Dict[str, Any]]:
        rows: List[Dict[str, Any]] = []
        for day in self.days:
            for item in day.allocations:
                rows.append(
                    {
                        "effective_day": day.day,
                        "sequence": item.sequence,
                        "case_id": item.case_id,
                        "validator_id": item.validator_id,
                        "node_id": item.node_id,
                        "chain_order": item.chain_coord.label(),
                        "allocated_units": item.units,
                        "remaining_after": item.remaining_after,
                        "day_end_effective_weight": day.end_effective_weights.get(
                            item.validator_id
                        ),
                    }
                )
        return rows

    def to_dict(self) -> Dict[str, Any]:
        return {
            "start_date": self.start_date,
            "default_quota": self.default_quota,
            "queue_order": [
                {
                    "case_id": cid,
                    "validator_id": self.cases[cid].validator_id,
                    "node_id": self.cases[cid].node_id,
                    "chain_coord": self.cases[cid].chain_coord.label(),
                    "requested_units": self.cases[cid].requested_units,
                }
                for cid in self.order
            ],
            "cases": {cid: case.to_dict() for cid, case in self.cases.items()},
            "days": [day.to_dict() for day in self.days],
            "detail_rows": self.allocation_detail_rows(),
        }


def build_exit_plan(
    chain: ConfirmationChain,
    start_date: str = "2026-12-02",
    default_quota: int = 5,
) -> ExitPlan:
    """Accept chain-confirmed exits and allocate independent daily quotas.

    Acceptance locks the whole requested quantity against the integer weight
    visible when the exit event is replayed.  The queue is the chain-coordinate
    order of exit events only.
    """
    if default_quota <= 0:
        raise InvalidQuota("default daily quota must be a positive integer")

    replayed = chain.replay()
    cases: Dict[str, ExitCase] = {}
    order: List[str] = []

    for event in replayed.exits:
        payload = event.payload
        case_id = str(payload.get("case_id") or event.event_id or f"EXIT-{len(cases) + 1}")
        validator_id = str(payload["validator_id"])
        node_id = str(payload["node_id"])
        units = int(payload["units"])

        if case_id in cases:
            raise DuplicateOpenExit(f"duplicate exit case {case_id}")
        if any(c.validator_id == validator_id and c.status != "closed" for c in cases.values()):
            raise DuplicateOpenExit(
                f"validator {validator_id} already has an unfinished exit case"
            )
        if units <= 0:
            raise ExitRegistryError(f"exit {case_id} has non-positive units {units}")

        locked_weight = replayed.weight_at_exit_event(event)
        if locked_weight is None:
            locked_weight = replayed.weight_of(validator_id)
        if locked_weight is None:
            raise InsufficientLockedWeight(
                f"no integer weight registration for validator {validator_id}"
            )
        if units > locked_weight:
            raise InsufficientLockedWeight(
                f"{validator_id}: requested {units} exceeds in-service integer weight "
                f"{locked_weight} at {event.coord.label()}"
            )

        cases[case_id] = ExitCase(
            case_id=case_id,
            validator_id=validator_id,
            node_id=node_id,
            requested_units=units,
            locked_weight=locked_weight,
            chain_coord=event.coord,
            remaining=units,
        )
        order.append(case_id)

    start = date.fromisoformat(start_date)
    current_day = start
    days: List[DayPlan] = []
    global_sequence = 0
    max_days = 366

    while any(case.remaining > 0 for case in cases.values()):
        if len(days) >= max_days:
            raise ExitRegistryError("allocation did not finish within one classroom year")

        day_key = current_day.isoformat()
        quota = int(replayed.quotas.get(day_key, default_quota))
        if quota <= 0:
            raise InvalidQuota(f"quota for {day_key} must be positive, got {quota}")

        day_plan = DayPlan(day=day_key, quota_total=quota, quota_used=0, quota_remaining=quota)
        quota_left = quota

        for case_id in order:
            case = cases[case_id]
            if case.remaining <= 0 or quota_left <= 0:
                continue

            take = min(case.remaining, quota_left)
            global_sequence += 1
            item = AllocationItem(
                case_id=case_id,
                validator_id=case.validator_id,
                node_id=case.node_id,
                chain_coord=case.chain_coord,
                day=day_key,
                units=take,
                sequence=global_sequence,
                remaining_before=case.remaining,
                remaining_after=case.remaining - take,
            )
            case.remaining -= take
            case.allocations.append(item)
            day_plan.allocations.append(item)
            quota_left -= take

            if case.remaining > 0:
                day_plan.notes.append(
                    f"{case_id} ({case.validator_id}) is partially allocated "
                    f"{take}/{case.requested_units}; remainder stays at queue head"
                )

        day_plan.quota_used = quota - quota_left
        day_plan.quota_remaining = quota_left
        day_plan.queue_head_case_id = next(
            (cid for cid in order if cases[cid].remaining > 0), None
        )

        # End-of-day effective weight: only allocations whose effective day has
        # arrived reduce the validator's weight.  Later chain snapshots are not
        # projected backwards.
        for case in cases.values():
            effective_exited = sum(item.units for item in case.allocations)
            day_plan.end_effective_weights[case.validator_id] = (
                case.locked_weight - effective_exited
            )

        days.append(day_plan)
        current_day += timedelta(days=1)

    return ExitPlan(
        start_date=start_date,
        default_quota=default_quota,
        order=order,
        cases=cases,
        days=days,
    )
