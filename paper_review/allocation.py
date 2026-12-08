"""Pre-opening allocation manifest and per-beat seat occupancy board."""

from __future__ import annotations

from datetime import date, datetime
from fractions import Fraction

from .domain import (
    AllocationManifest,
    BeatAllocationResult,
    CapitalSnapshot,
    LateReviewAttempt,
    OccupancyAudit,
    OverflowRecord,
    ReviewCase,
    SeatDecisionReceipt,
    EvidenceRoute,
)
from .errors import AllocationSealedError, BeatFinalizedError, VerificationError
from .security import KeyRing, Signer, sign_hash_field, verify_hash_field


def seal_allocation_manifest(
    *,
    session_id: str,
    allocations,
    seats,
    issued_before_open: datetime,
    chair_signer: Signer,
) -> AllocationManifest:
    manifest = AllocationManifest(
        session_id=session_id,
        issued_before_open=issued_before_open,
        allocations=tuple(allocations),
        seats=tuple(seats),
    )
    return sign_hash_field(manifest, "manifest_hash", chair_signer)


def issue_seat_decision_receipt(
    *,
    session_id: str,
    result: BeatAllocationResult,
    manifest_hash: str,
    decided_at: datetime,
    chair_signer: Signer,
) -> SeatDecisionReceipt:
    """Sign the deterministic occupancy decision for one finalized beat."""

    receipt = SeatDecisionReceipt(
        receipt_id=f"SEAT-DECISION-{session_id}-B{result.beat:02d}",
        session_id=session_id,
        beat=result.beat,
        manifest_hash=manifest_hash,
        assigned_case_ids=tuple(case.case_id for case in result.assigned),
        overflow_ids=tuple(record.overflow_id for record in result.overflow),
        evidence_refs=tuple(
            [case.evidence_ref for case in result.assigned]
            + [record.evidence_ref for record in result.overflow]
        ),
        decided_at=decided_at,
    )
    return sign_hash_field(receipt, "decision_hash", chair_signer)


class ReviewBoard:
    """Applies first-crossing eligibility and deterministic seat assignment."""

    def __init__(self, manifest: AllocationManifest) -> None:
        self.manifest = manifest
        self.cases: list[ReviewCase] = []
        self.overflow: list[OverflowRecord] = []
        self.late_attempts: list[LateReviewAttempt] = []
        self.finalized_beats: set[int] = set()
        self._attempt_seq = 0
        self._overflow_seq = 0

    def verify_manifest(self, key_ring: KeyRing) -> None:
        verify_hash_field(self.manifest, "manifest_hash", key_ring)

    @property
    def cases_by_trial(self) -> dict[str, ReviewCase]:
        return {case.trial_id: case for case in self.cases}

    def seat_case(self, seat_id: str) -> ReviewCase | None:
        for case in self.cases:
            if case.seat_id == seat_id:
                return case
        return None

    def allocate_beat(
        self,
        beat: int,
        snapshots: list[CapitalSnapshot],
        *,
        route: EvidenceRoute,
        assigned_at: datetime,
    ) -> BeatAllocationResult:
        if beat in self.finalized_beats:
            raise BeatFinalizedError(f"Beat {beat} seat allocation has already been finalized")

        eligible: list[CapitalSnapshot] = []
        for snapshot in snapshots:
            allocation = self.manifest.allocation(snapshot.trial_id)
            if snapshot.first_cross_beat != beat:
                continue
            if not allocation.window.contains(beat):
                # Crossing happened outside the valid observation window, or the
                # first-cross event itself was outside it. It never gets a slot.
                continue
            eligible.append(snapshot)

        # Predetermined order: smaller registration number first. Trial id is a
        # stable tiebreaker only for impossible duplicate registration numbers.
        eligible.sort(
            key=lambda snap: (
                self.manifest.allocation(snap.trial_id).registration_no,
                snap.trial_id,
            )
        )

        assigned: list[ReviewCase] = []
        overflow: list[OverflowRecord] = []

        for snapshot in eligible:
            allocation = self.manifest.allocation(snapshot.trial_id)
            seat = self.manifest.seat_by_id[allocation.seat_id]
            existing = self.seat_case(seat.seat_id)
            if existing is not None or len([c for c in self.cases if c.seat_id == seat.seat_id]) >= seat.capacity:
                self._overflow_seq += 1
                record = OverflowRecord(
                    overflow_id=f"OVERFLOW-{self._overflow_seq:04d}",
                    session_id=self.manifest.session_id,
                    beat=beat,
                    trial_id=snapshot.trial_id,
                    registration_no=allocation.registration_no,
                    seat_id=seat.seat_id,
                    first_cross_beat=beat,
                    threshold=allocation.threshold,
                    capital_at_cross=snapshot.capital,
                    evidence_ref=snapshot.evidence_ref,
                    reason=(
                        f"Seat {seat.seat_id} already occupied by case {existing.case_id if existing else '?'} "
                        f"at beat {existing.assigned_beat if existing else '?'}"
                    ),
                    recorded_at=assigned_at,
                )
                self.overflow.append(record)
                overflow.append(record)
                continue

            case = ReviewCase(
                case_id=(
                    f"CASE-{self.manifest.session_id}-B{beat:02d}-"
                    f"R{allocation.registration_no:03d}"
                ),
                session_id=self.manifest.session_id,
                trial_id=snapshot.trial_id,
                registration_no=allocation.registration_no,
                seat_id=seat.seat_id,
                duty_officer=seat.duty_officer,
                alpha=allocation.alpha,
                window=allocation.window,
                assigned_beat=beat,
                threshold=allocation.threshold,
                capital_at_cross=snapshot.capital,
                evidence_route=route,
                evidence_ref=snapshot.evidence_ref,
                allocation_manifest_hash=self.manifest.manifest_hash,
                assigned_at=assigned_at,
            )
            self.cases.append(case)
            assigned.append(case)

        self.finalized_beats.add(beat)
        return BeatAllocationResult(beat=beat, assigned=tuple(assigned), overflow=tuple(overflow))

    def record_late_review(
        self,
        trial_id: str,
        *,
        requested_at: datetime,
        requested_beat: int | None = None,
        note: str = "",
    ) -> LateReviewAttempt:
        allocation = self.manifest.allocation(trial_id)
        existing = self.cases_by_trial.get(trial_id)
        self._attempt_seq += 1
        if existing is not None:
            decision = "EXISTING_CASE_PRESERVED"
            detail = (
                f"Late/post-review request cannot rewrite case {existing.case_id} "
                f"assigned at beat {existing.assigned_beat}. {note}".strip()
            )
            existing_case_id = existing.case_id
        else:
            overflow = next((o for o in self.overflow if o.trial_id == trial_id), None)
            if overflow is not None:
                decision = "REJECTED_SEAT_FULL"
                detail = (
                    f"Trial reached threshold at beat {overflow.first_cross_beat} but seat "
                    f"{allocation.seat_id} was already occupied; overflow evidence retained. {note}".strip()
                )
                existing_case_id = None
            else:
                decision = "REJECTED_NO_VALID_FIRST_CROSS"
                detail = (
                    "No eligible first crossing inside the original observation window; "
                    "later evidence or a later allocation cannot create a case. " + note
                ).strip()
                existing_case_id = None

        attempt = LateReviewAttempt(
            attempt_id=f"LATE-{self._attempt_seq:04d}",
            session_id=self.manifest.session_id,
            trial_id=trial_id,
            requested_at=requested_at,
            requested_beat=requested_beat,
            decision=decision,
            existing_case_id=existing_case_id,
            detail=detail,
        )
        self.late_attempts.append(attempt)
        return attempt

    def audit_occupancy(self, audit_date: date, key_ring: KeyRing | None = None) -> OccupancyAudit:
        signature_valid = True
        if key_ring is not None:
            try:
                self.verify_manifest(key_ring)
            except VerificationError:
                signature_valid = False
        seats = []
        for seat in self.manifest.seats:
            case = self.seat_case(seat.seat_id)
            seats.append(
                {
                    "seat_id": seat.seat_id,
                    "duty_officer": seat.duty_officer,
                    "capacity": seat.capacity,
                    "occupied_by_case": case.case_id if case else None,
                    "occupied_by_trial": case.trial_id if case else None,
                    "assigned_beat": case.assigned_beat if case else None,
                    "manifest_hash": self.manifest.manifest_hash,
                }
            )
        return OccupancyAudit(
            session_id=self.manifest.session_id,
            audit_date=audit_date,
            manifest_hash=self.manifest.manifest_hash,
            signature_valid=signature_valid,
            seats=tuple(seats),
            cases=tuple(self.cases),
            overflow=tuple(self.overflow),
            late_attempts=tuple(self.late_attempts),
        )


def assert_allocation_not_reopened(opened: bool) -> None:
    if opened:
        raise AllocationSealedError(
            "Allocations are sealed before opening; later alpha/window/officer changes cannot modify old cases"
        )
