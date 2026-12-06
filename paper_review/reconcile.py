"""End-of-period reconciliation across the two evidence handoff routes."""

from __future__ import annotations

from datetime import date
from fractions import Fraction

from .domain import ReviewCase
from .security import KeyRing, verify_hash_field
from .system import RouteRun


def frac(value: Fraction | None) -> str | None:
    if value is None:
        return None
    return f"{value.numerator}/{value.denominator}" if value.denominator != 1 else str(value.numerator)


def case_dict(case: ReviewCase | None) -> dict | None:
    if case is None:
        return None
    return {
        "case_id": case.case_id,
        "trial_id": case.trial_id,
        "registration_no": case.registration_no,
        "seat_id": case.seat_id,
        "duty_officer": case.duty_officer,
        "assigned_beat": case.assigned_beat,
        "alpha": frac(case.alpha),
        "threshold": frac(case.threshold),
        "capital_at_cross": frac(case.capital_at_cross),
        "evidence_route": case.evidence_route.value,
        "evidence_ref": case.evidence_ref,
        "allocation_manifest_hash": case.allocation_manifest_hash,
        "assigned_at": case.assigned_at.isoformat(),
        "status": case.status,
    }


def overflow_dict(record) -> dict:
    return {
        "overflow_id": record.overflow_id,
        "trial_id": record.trial_id,
        "registration_no": record.registration_no,
        "seat_id": record.seat_id,
        "beat": record.beat,
        "first_cross_beat": record.first_cross_beat,
        "threshold": frac(record.threshold),
        "capital_at_cross": frac(record.capital_at_cross),
        "reason": record.reason,
        "recorded_at": record.recorded_at.isoformat(),
    }


def reconcile_runs(
    *,
    session_id: str,
    manifest,
    signed_run: RouteRun,
    package_run: RouteRun,
    audit_date: date,
    key_ring: KeyRing | None = None,
) -> dict:
    rows: list[dict] = []
    all_checks_ok = True

    for allocation in manifest.allocations:
        trial_id = allocation.trial_id
        signed_case = signed_run.board.cases_by_trial.get(trial_id)
        package_case = package_run.board.cases_by_trial.get(trial_id)
        prefix_verification = signed_run.prefix_verifications[trial_id]
        replay = package_run.bundle_replays[trial_id]

        signed_final = prefix_verification.final_capital
        package_final = replay.final_capital if replay.ok else None
        capital_match = package_final is not None and signed_final == package_final

        same_assignment = (
            (signed_case is None and package_case is None)
            or (
                signed_case is not None
                and package_case is not None
                and signed_case.case_id == package_case.case_id
                and signed_case.seat_id == package_case.seat_id
                and signed_case.assigned_beat == package_case.assigned_beat
                and signed_case.registration_no == package_case.registration_no
            )
        )

        checks = {
            "signed_prefix_signature_chain": prefix_verification.ok,
            "complete_package_signature_replay": replay.ok,
            "final_capital_matches_both_routes": capital_match,
            "seat_assignment_matches_both_routes": same_assignment,
            "original_allocation_hash_preserved": (
                signed_case is None
                or signed_case.allocation_manifest_hash == manifest.manifest_hash
            ),
        }
        row_ok = all(checks.values())
        all_checks_ok = all_checks_ok and row_ok

        rows.append(
            {
                "trial_id": trial_id,
                "registration_no": allocation.registration_no,
                "alpha": frac(allocation.alpha),
                "threshold": frac(allocation.threshold),
                "observation_window": [allocation.window.start, allocation.window.end],
                "duty_officer": allocation.duty_officer,
                "seat_id": allocation.seat_id,
                "first_cross_beat_signed_route": prefix_verification.first_cross_beat,
                "final_capital_signed_route": frac(signed_final),
                "final_capital_package_route": frac(package_final),
                "signed_route_case": case_dict(signed_case),
                "package_route_case": case_dict(package_case),
                "verification_errors_signed": list(prefix_verification.errors),
                "verification_errors_package": list(replay.errors),
                "checks": checks,
                "ok": row_ok,
            }
        )

    seats = []
    for seat in manifest.seats:
        signed_cases = [c for c in signed_run.board.cases if c.seat_id == seat.seat_id]
        package_cases = [c for c in package_run.board.cases if c.seat_id == seat.seat_id]
        seat_ok = (
            len(signed_cases) <= seat.capacity
            and len(package_cases) <= seat.capacity
            and (
                (not signed_cases and not package_cases)
                or (
                    signed_cases[0].case_id == package_cases[0].case_id
                    and signed_cases[0].trial_id == package_cases[0].trial_id
                )
            )
        )
        all_checks_ok = all_checks_ok and seat_ok
        seats.append(
            {
                "seat_id": seat.seat_id,
                "duty_officer": seat.duty_officer,
                "capacity": seat.capacity,
                "signed_route_case": case_dict(signed_cases[0]) if signed_cases else None,
                "package_route_case": case_dict(package_cases[0]) if package_cases else None,
                "reconciled": seat_ok,
            }
        )

    signed_audit = signed_run.board.audit_occupancy(audit_date)
    package_audit = package_run.board.audit_occupancy(audit_date)
    manifest_signature_ok = signed_audit.signature_valid and package_audit.signature_valid
    all_checks_ok = all_checks_ok and manifest_signature_ok

    decision_signature_ok = True
    decision_errors: list[str] = []
    if key_ring is not None:
        for run_name, run in (("signed", signed_run), ("package", package_run)):
            for beat, decision in sorted(run.decision_receipts.items()):
                try:
                    verify_hash_field(decision, "decision_hash", key_ring)
                    if decision.manifest_hash != manifest.manifest_hash:
                        raise ValueError(f"decision B{beat} references another allocation manifest")
                except Exception as exc:
                    decision_signature_ok = False
                    decision_errors.append(f"{run_name} B{beat}: {exc}")
    all_checks_ok = all_checks_ok and decision_signature_ok

    return {
        "session_id": session_id,
        "audit_date": audit_date.isoformat(),
        "manifest_hash": manifest.manifest_hash,
        "manifest_signature_valid": manifest_signature_ok,
        "seat_decision_signatures_valid": decision_signature_ok,
        "seat_decision_errors": decision_errors,
        "reconciled": all_checks_ok,
        "trial_count": len(manifest.allocations),
        "awarded_case_count_signed_route": len(signed_run.board.cases),
        "awarded_case_count_package_route": len(package_run.board.cases),
        "overflow_count_signed_route": len(signed_run.board.overflow),
        "overflow_count_package_route": len(package_run.board.overflow),
        "late_review_attempts_signed": [
            {
                "attempt_id": a.attempt_id,
                "trial_id": a.trial_id,
                "decision": a.decision,
                "existing_case_id": a.existing_case_id,
                "detail": a.detail,
                "requested_at": a.requested_at.isoformat(),
            }
            for a in signed_run.board.late_attempts
        ],
        "late_review_attempts_package": [
            {
                "attempt_id": a.attempt_id,
                "trial_id": a.trial_id,
                "decision": a.decision,
                "existing_case_id": a.existing_case_id,
                "detail": a.detail,
                "requested_at": a.requested_at.isoformat(),
            }
            for a in package_run.board.late_attempts
        ],
        "seats": seats,
        "trials": rows,
        "signed_overflow": [overflow_dict(o) for o in signed_run.board.overflow],
        "package_overflow": [overflow_dict(o) for o in package_run.board.overflow],
    }
