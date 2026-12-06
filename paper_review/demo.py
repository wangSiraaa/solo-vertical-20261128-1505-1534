"""Deterministic授课演练: textbook sequences and two same-beat answer sheets."""

from __future__ import annotations

import json
from datetime import date, datetime, timedelta, timezone
from fractions import Fraction
from typing import Any

from .capital import verify_signed_prefix
from .domain import Allocation, Direction, SeatSpec, Window
from .errors import AllocationSealedError
from .evidence import review_from_bare_closing_numbers
from .reconcile import case_dict, frac, overflow_dict, reconcile_runs
from .security import json_safe
from .system import PaperReviewSystem

UTC = timezone.utc
ALLOC_ISSUED = datetime(2026, 11, 29, 18, 0, 0, tzinfo=UTC)
BASE_PREDICTION = datetime(2026, 11, 30, 8, 50, 0, tzinfo=UTC)
AUDIT_DATE = date(2026, 12, 3)
AUDIT_TIME = datetime(2026, 12, 3, 9, 0, 0, tzinfo=UTC)
LATE_TIME = datetime(2026, 12, 3, 9, 5, 0, tzinfo=UTC)


def dt(value: str) -> datetime:
    return datetime.fromisoformat(value).replace(tzinfo=UTC)


def _beat_times(beat: int) -> tuple[datetime, datetime, date]:
    predicted_at = BASE_PREDICTION + timedelta(days=beat - 1)
    revealed_at = predicted_at + timedelta(hours=7, minutes=40)
    return predicted_at, revealed_at, predicted_at.date()


def _add_price_series(
    system: PaperReviewSystem,
    *,
    batch_id: str,
    prefix: str,
    prices: list[int],
    description: str,
) -> dict[int, str]:
    system.archive.add_batch(batch_id, description)
    series: dict[int, str] = {}
    baseline_date = date(2026, 11, 29)
    for beat, price in enumerate(prices):
        version_id = f"{prefix}-P{beat}"
        published_on = baseline_date if beat == 0 else (BASE_PREDICTION + timedelta(days=beat - 1)).date()
        content = (
            f"batch={batch_id}\nversion={version_id}\nbeat={beat}\n"
            f"settlement={price}\nedition=1\npublished_on={published_on.isoformat()}\n"
        ).encode("utf-8")
        system.archive.add_close(
            version_id=version_id,
            beat=beat,
            price=price,
            published_on=published_on,
            edition=1,
            batch_id=batch_id,
            file_content=content,
            signer=system.market_signer,
            file_name=f"{version_id}.close.json",
        )
        series[beat] = version_id
    return series


def run_text_case(
    name: str,
    prediction_directions: list[str],
    prices: list[int],
    window_bounds: tuple[int, int],
    *,
    registration_no: int = 1,
) -> dict[str, Any]:
    system = PaperReviewSystem(f"TEXT-{name}")
    trial_id = f"TRIAL-{name}"
    allocation = Allocation(
        trial_id=trial_id,
        registration_no=registration_no,
        alpha=Fraction(1, 2),
        window=Window(window_bounds[0], window_bounds[1]),
        duty_officer="教材值班人",
        seat_id="SEAT-TEXT",
        issued_before_open=ALLOC_ISSUED,
    )
    seat = SeatSpec("SEAT-TEXT", "教材值班人", capacity=1)
    system.open_session([allocation], [seat], ALLOC_ISSUED)
    series = _add_price_series(
        system,
        batch_id=f"BATCH-{name}",
        prefix=name,
        prices=prices,
        description=f"Textbook case {name}",
    )

    for beat, direction in enumerate(prediction_directions, start=1):
        predicted_at, revealed_at, _published = _beat_times(beat)
        system.ledger.submit(
            trial_id=trial_id,
            beat=beat,
            direction=Direction(direction),
            strength=Fraction(1, 2),
            sealed_at=predicted_at,
            arrived_at=predicted_at - timedelta(seconds=12),
            seal_id=f"{name}-PRED-B{beat}",
        )
        system.reveal_beat(beat, revealed_at=revealed_at, market_published_at=revealed_at)

    signed_run = system.run_signed_route(3, series)
    prefix = signed_run.signed_prefixes[trial_id]
    verification = signed_run.prefix_verifications[trial_id]
    case = signed_run.board.cases_by_trial.get(trial_id)
    audit = signed_run.board.audit_occupancy(AUDIT_DATE, system.key_ring)

    return {
        "name": name,
        "prediction_directions": prediction_directions,
        "market_prices": prices,
        "window": list(window_bounds),
        "capital_prefix": [frac(Fraction(1))] + [frac(receipt.capital_after) for receipt in prefix.receipts],
        "first_cross_beat": verification.first_cross_beat,
        "case": case_dict(case),
        "receipt_chain_valid": verification.ok,
        "verification_errors": list(verification.errors),
        "next_day_audit_signature_valid": audit.signature_valid,
        "seat_occupied_by": audit.seats[0]["occupied_by_trial"],
    }


def build_textbook_cases() -> list[dict[str, Any]]:
    return [
        run_text_case(
            "HHM",
            ["UP", "UP", "UP"],
            [100, 102, 105, 104],
            (1, 3),
        ),
        run_text_case(
            "HMH",
            ["UP", "UP", "UP"],
            [100, 102, 101, 103],
            (1, 3),
        ),
        run_text_case(
            "HHM-WINDOW-B3-ONLY",
            ["UP", "UP", "UP"],
            [100, 102, 105, 104],
            (3, 3),
        ),
    ]


def build_tie_drill() -> dict[str, Any]:
    """Two distinct answer sheets first cross threshold at beat 2."""

    system = PaperReviewSystem("DRILL-TIE-B2")
    winner_id = "SHEET-REG-001"
    loser_id = "SHEET-REG-002"

    # Deliberately give registration 2 first in the opening list; allocation
    # processing must still order by numeric registration number.
    allocations = [
        Allocation(
            trial_id=loser_id,
            registration_no=2,
            alpha=Fraction(1, 2),
            window=Window(1, 3),
            duty_officer="值班人·林审",
            seat_id="SEAT-ONE",
            issued_before_open=ALLOC_ISSUED,
        ),
        Allocation(
            trial_id=winner_id,
            registration_no=1,
            alpha=Fraction(1, 2),
            window=Window(1, 3),
            duty_officer="值班人·林审",
            seat_id="SEAT-ONE",
            issued_before_open=ALLOC_ISSUED,
        ),
    ]
    seat = SeatSpec("SEAT-ONE", "值班人·林审", capacity=1)
    manifest = system.open_session(allocations, [seat], ALLOC_ISSUED)

    series = _add_price_series(
        system,
        batch_id="BATCH-TIE-MARKET-001",
        prefix="TIE",
        prices=[100, 102, 105, 104],
        description="Two same-beat crossing answer sheets; common edition-1 closes",
    )

    predictions = {
        loser_id: ["UP", "UP", "UP"],       # H, H, M -> final 9/8
        winner_id: ["UP", "UP", "DOWN"],   # H, H, H -> final 27/8
    }
    for beat in range(1, 4):
        predicted_at, revealed_at, _published = _beat_times(beat)
        for trial_id in (loser_id, winner_id):
            system.ledger.submit(
                trial_id=trial_id,
                beat=beat,
                direction=Direction(predictions[trial_id][beat - 1]),
                strength=Fraction(1, 2),
                sealed_at=predicted_at,
                arrived_at=predicted_at - timedelta(seconds=12),
                seal_id=f"TIE-{trial_id}-PRED-B{beat}",
            )
        system.reveal_beat(beat, revealed_at=revealed_at, market_published_at=revealed_at)

    signed_run = system.run_signed_route(3, series)
    package_run = system.run_package_route(3, series)

    winner_prefix = signed_run.signed_prefixes[winner_id]
    winner_verification = signed_run.prefix_verifications[winner_id]
    loser_overflow_signed = next(o for o in signed_run.board.overflow if o.trial_id == loser_id)
    loser_overflow_package = next(o for o in package_run.board.overflow if o.trial_id == loser_id)

    # Researcher historical receipt query for the certified beat-2 prefix.
    historical_receipt = system.query_desk.issue_receipt(
        receipt_id="HIST-RECEIPT-REG001-B2",
        trial_id=winner_id,
        issued_at=AUDIT_TIME,
        through_beat=2,
        signer=system.proof_signer,
    )
    prefix_query = system.query_desk.query_prefix(historical_receipt, 2)
    timing_query = system.query_desk.query_beat_timing(historical_receipt, 2)
    crossing_query = system.query_desk.query_first_crossing(historical_receipt, Fraction(2))

    # Simulate moving the original market batch to cold storage after review.
    system.archive.move_batch_to_cold("BATCH-TIE-MARKET-001")
    signed_after_cold = verify_signed_prefix(
        winner_prefix, system.key_ring, threshold=Fraction(2)
    )
    cold_replay = system.proof.verify_bundle(
        package_run.bundles[winner_id], require_raw_market=True, role="review_seat"
    )
    bare_closing_error: str | None = None
    try:
        review_from_bare_closing_numbers()
    except Exception as exc:  # expected guard
        bare_closing_error = str(exc)

    # Late and post-hoc review attempts must not rewrite beat-2 occupancy.
    late_loser_signed = signed_run.board.record_late_review(
        loser_id, requested_at=LATE_TIME, requested_beat=3, note="掉线后晚到复核"
    )
    late_winner_signed = signed_run.board.record_late_review(
        winner_id, requested_at=LATE_TIME, requested_beat=3, note="请求补充期末说明"
    )
    late_loser_package = package_run.board.record_late_review(
        loser_id, requested_at=LATE_TIME, requested_beat=3, note="package route late request"
    )

    reallocation_error: str | None = None
    try:
        system.attempt_reallocate(
            trial_id=loser_id,
            alpha=Fraction(1, 3),
            window=Window(2, 3),
            duty_officer="后分配值班人",
            seat_id="SEAT-OTHER",
        )
    except AllocationSealedError as exc:
        reallocation_error = str(exc)

    audit_signed = signed_run.board.audit_occupancy(AUDIT_DATE, system.key_ring)
    audit_package = package_run.board.audit_occupancy(AUDIT_DATE, system.key_ring)

    # Retrieve the cold batch; complete-package replay then reconciles.
    system.archive.retrieve_batch("BATCH-TIE-MARKET-001")
    recovered_replay = system.proof.verify_bundle(
        package_run.bundles[winner_id], require_raw_market=True, role="review_seat"
    )

    reconciliation = reconcile_runs(
        session_id=system.session_id,
        manifest=manifest,
        signed_run=signed_run,
        package_run=package_run,
        audit_date=AUDIT_DATE,
        key_ring=system.key_ring,
    )

    capital_prefixes = {
        trial_id: [Fraction(1)] + [r.capital_after for r in signed_run.signed_prefixes[trial_id].receipts]
        for trial_id in (winner_id, loser_id)
    }

    summary = {
        "session_id": system.session_id,
        "registration_order_opening_list": [a.registration_no for a in allocations],
        "two_sheets": {
            winner_id: {
                "registration_no": 1,
                "prediction_sequence": predictions[winner_id],
                "capital_prefix": [frac(v) for v in capital_prefixes[winner_id]],
                "first_cross_beat": winner_verification.first_cross_beat,
                "signed_route_case": case_dict(signed_run.board.cases_by_trial[winner_id]),
                "package_route_case": case_dict(package_run.board.cases_by_trial[winner_id]),
                "signed_chain_valid": winner_verification.ok,
                "package_replay_valid_before_cold": package_run.bundle_replays[winner_id].ok,
            },
            loser_id: {
                "registration_no": 2,
                "prediction_sequence": predictions[loser_id],
                "capital_prefix": [frac(v) for v in capital_prefixes[loser_id]],
                "first_cross_beat": signed_run.prefix_verifications[loser_id].first_cross_beat,
                "signed_overflow": overflow_dict(loser_overflow_signed),
                "package_overflow": overflow_dict(loser_overflow_package),
                "package_replay_valid_before_cold": package_run.bundle_replays[loser_id].ok,
            },
        },
        "beat_allocation": [
            {
                "beat": result.beat,
                "assigned": [case_dict(c) for c in result.assigned],
                "overflow": [overflow_dict(o) for o in result.overflow],
            }
            for result in signed_run.beat_results
        ],
        "historical_query": {
            "receipt_id": historical_receipt.receipt_id,
            "prefix_through_beat": 2,
            "prefix_capital_at_beat2": frac(prefix_query["capital"]),
            "beat2_timing": timing_query,
            "first_crossing_threshold_2": crossing_query,
        },
        "cold_storage_drill": {
            "batch_id": "BATCH-TIE-MARKET-001",
            "signed_prefix_still_verifies_after_cold": signed_after_cold.ok,
            "signed_prefix_errors_after_cold": list(signed_after_cold.errors),
            "package_replay_while_cold_ok": cold_replay.ok,
            "package_replay_cold_errors": list(cold_replay.errors),
            "bare_closing_numbers_blocked": bare_closing_error,
            "package_replay_after_retrieval_ok": recovered_replay.ok,
            "package_replay_after_retrieval_errors": list(recovered_replay.errors),
            "recovered_final_capital": frac(recovered_replay.final_capital),
        },
        "late_and_reallocation": {
            "loser_late_signed": {
                "decision": late_loser_signed.decision,
                "existing_case_id": late_loser_signed.existing_case_id,
                "detail": late_loser_signed.detail,
            },
            "winner_late_signed": {
                "decision": late_winner_signed.decision,
                "existing_case_id": late_winner_signed.existing_case_id,
                "detail": late_winner_signed.detail,
            },
            "loser_late_package": {
                "decision": late_loser_package.decision,
                "detail": late_loser_package.detail,
            },
            "post_open_reallocation_blocked": reallocation_error,
        },
        "next_day_audit": {
            "audit_date": AUDIT_DATE.isoformat(),
            "signed_manifest_signature_valid": audit_signed.signature_valid,
            "package_manifest_signature_valid": audit_package.signature_valid,
            "seats": audit_signed.seats,
        },
        "reconciliation": reconciliation,
    }

    return {
        "summary": summary,
        "system": system,
        "manifest": manifest,
        "signed_run": signed_run,
        "package_run": package_run,
        "historical_receipt": historical_receipt,
    }


def build_edge_drill() -> dict[str, Any]:
    """Exercise late, ambiguous-duplicate and missing-middle-beat handling."""

    system = PaperReviewSystem("DRILL-ANOMALIES")
    trial_id = "TRIAL-EDGE"
    allocation = Allocation(
        trial_id=trial_id,
        registration_no=1,
        alpha=Fraction(1, 2),
        window=Window(1, 4),
        duty_officer="异常值班人",
        seat_id="SEAT-EDGE",
        issued_before_open=ALLOC_ISSUED,
    )
    system.open_session([allocation], [SeatSpec("SEAT-EDGE", "异常值班人")], ALLOC_ISSUED)
    series = _add_price_series(
        system,
        batch_id="BATCH-EDGE",
        prefix="EDGE",
        prices=[100, 102, 101, 103, 104],
        description="Anomaly timeline",
    )

    # Beat 1: valid hit.
    p1, r1, _ = _beat_times(1)
    system.ledger.submit(
        trial_id=trial_id, beat=1, direction=Direction.UP, strength=Fraction(1, 2),
        sealed_at=p1, seal_id="EDGE-PRED-B1",
    )
    system.reveal_beat(1, revealed_at=r1)

    # Beat 2: two conflicting duplicate seals with the same version ordering.
    p2, r2, _ = _beat_times(2)
    system.ledger.submit(
        trial_id=trial_id, beat=2, direction=Direction.UP, strength=Fraction(1, 2),
        sealed_at=p2, version=1, seal_id="EDGE-DUP-B2-A",
    )
    system.ledger.submit(
        trial_id=trial_id, beat=2, direction=Direction.DOWN, strength=Fraction(1, 2),
        sealed_at=p2, version=1, seal_id="EDGE-DUP-B2-B",
    )
    system.reveal_beat(2, revealed_at=r2)

    # Beat 3: no prediction (missing middle beat in the readable sequence).
    p3, r3, _ = _beat_times(3)
    system.reveal_beat(3, revealed_at=r3)

    # Beat 4: a late seal after reveal, plus a valid? Here only late.
    p4, r4, _ = _beat_times(4)
    system.ledger.submit(
        trial_id=trial_id, beat=4, direction=Direction.UP, strength=Fraction(1, 2),
        sealed_at=r4 + timedelta(minutes=10), arrived_at=r4 + timedelta(minutes=10),
        seal_id="EDGE-LATE-B4",
    )
    system.reveal_beat(4, revealed_at=r4)

    run = system.run_signed_route(4, series)
    prefix = run.signed_prefixes[trial_id]
    classifications = {
        beat: system.ledger.get_classification(trial_id, beat).status.value for beat in range(1, 5)
    }
    return {
        "classifications": classifications,
        "capital_prefix": [frac(Fraction(1))] + [frac(r.capital_after) for r in prefix.receipts],
        "receipt_statuses": [r.score_status.value for r in prefix.receipts],
        "chain_valid": run.prefix_verifications[trial_id].ok,
        "anomalies": [
            {
                "anomaly_id": a.anomaly_id,
                "beat": a.beat,
                "kind": a.kind.value,
                "seal_ids": list(a.seal_ids),
                "message": a.message,
            }
            for a in system.ledger.anomalies
        ],
        "receipt_beats": [r.beat for r in prefix.receipts],
    }


def run_demo() -> dict[str, Any]:
    textbook = build_textbook_cases()
    tie = build_tie_drill()["summary"]
    edge = build_edge_drill()
    report = {
        "title": "纸面策略盘后评议软件 · 授课演练",
        "rule_answer": (
            "不会。第二次押中形成的首过领案凭据按当时封存版本和资本前缀固定；"
            "之后失手只改变期末资本，不能抹掉观察窗口内第二拍的首次越线与占席。"
        ),
        "textbook_cases": textbook,
        "same_beat_tie_drill": tie,
        "anomaly_drill": edge,
    }
    # Return a plain JSON-safe report (datetimes/dates/rational values become
    # ISO strings or canonical rational strings).
    return json.loads(json.dumps(report, ensure_ascii=False, default=json_safe))
