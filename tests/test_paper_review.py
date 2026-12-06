"""Acceptance tests for the paper-review specification."""

from __future__ import annotations

import json
import tempfile
import unittest
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from fractions import Fraction
from pathlib import Path

from paper_review.capital import first_crossing, verify_signed_prefix
from paper_review.cli import main as cli_main
from paper_review.demo import (
    ALLOC_ISSUED,
    AUDIT_DATE,
    BASE_PREDICTION,
    _add_price_series,
    build_edge_drill,
    build_tie_drill,
    build_textbook_cases,
    run_demo,
)
from paper_review.domain import Allocation, Direction, SeatSpec, Window
from paper_review.errors import AllocationSealedError
from paper_review.evidence import review_from_bare_closing_numbers
from paper_review.security import Signature
from paper_review.system import PaperReviewSystem

UTC = timezone.utc


def beat_time(beat: int) -> tuple[datetime, datetime]:
    predicted = BASE_PREDICTION + timedelta(days=beat - 1)
    revealed = predicted + timedelta(hours=7, minutes=40)
    return predicted, revealed


class TextbookRuleTests(unittest.TestCase):
    def test_exact_three_beat_examples(self) -> None:
        cases = {case["name"]: case for case in build_textbook_cases()}

        hhm = cases["HHM"]
        self.assertEqual(hhm["capital_prefix"], ["1", "3/2", "9/4", "9/8"])
        self.assertEqual(hhm["first_cross_beat"], 2)
        self.assertIsNotNone(hhm["case"])
        self.assertEqual(hhm["case"]["assigned_beat"], 2)
        self.assertEqual(hhm["case"]["threshold"], "2")
        self.assertEqual(hhm["case"]["capital_at_cross"], "9/4")
        self.assertTrue(hhm["receipt_chain_valid"])
        self.assertTrue(hhm["next_day_audit_signature_valid"])
        self.assertEqual(hhm["seat_occupied_by"], "TRIAL-HHM")

        hmh = cases["HMH"]
        self.assertEqual(hmh["capital_prefix"], ["1", "3/2", "3/4", "9/8"])
        self.assertIsNone(hmh["first_cross_beat"])
        self.assertIsNone(hmh["case"])
        self.assertTrue(hmh["receipt_chain_valid"])

        window_only_beat3 = cases["HHM-WINDOW-B3-ONLY"]
        self.assertEqual(window_only_beat3["capital_prefix"], ["1", "3/2", "9/4", "9/8"])
        self.assertEqual(window_only_beat3["first_cross_beat"], 2)
        self.assertIsNone(window_only_beat3["case"])

    def test_later_miss_does_not_revoke_beat_two_case(self) -> None:
        case = next(c for c in build_textbook_cases() if c["name"] == "HHM")["case"]
        # Final capital is 9/8, below threshold 2 after the beat-3 miss.
        self.assertEqual(case["status"], "ACTIVE")
        self.assertEqual(case["assigned_beat"], 2)
        self.assertEqual(case["allocation_manifest_hash"], case["allocation_manifest_hash"])

    def test_earlier_cross_outside_window_is_not_retroactive(self) -> None:
        system = PaperReviewSystem("WINDOW-EDGE")
        trial_id = "TRIAL-WINDOW"
        allocation = Allocation(
            trial_id=trial_id,
            registration_no=1,
            alpha=Fraction(1, 2),
            window=Window(3, 3),
            duty_officer="窗口值班人",
            seat_id="SEAT-W",
            issued_before_open=ALLOC_ISSUED,
        )
        system.open_session([allocation], [SeatSpec("SEAT-W", "窗口值班人")], ALLOC_ISSUED)
        series = _add_price_series(
            system,
            batch_id="BATCH-WINDOW",
            prefix="WIN",
            prices=[100, 101, 102, 103],
            description="All three directions up; first cross is beat 2",
        )
        for beat in range(1, 4):
            predicted, revealed = beat_time(beat)
            system.ledger.submit(
                trial_id=trial_id,
                beat=beat,
                direction=Direction.UP,
                strength=Fraction(1, 2),
                sealed_at=predicted,
                seal_id=f"WIN-PRED-B{beat}",
            )
            system.reveal_beat(beat, revealed_at=revealed)
        run = system.run_signed_route(3, series)
        self.assertEqual(
            [r.capital_after for r in run.signed_prefixes[trial_id].receipts],
            [Fraction(3, 2), Fraction(9, 4), Fraction(27, 8)],
        )
        self.assertEqual(run.signed_prefixes[trial_id].receipts[1].beat, 2)
        self.assertEqual(run.board.cases, [])
        self.assertEqual(run.board.overflow, [])  # Not a seat-full case; simply ineligible.


class SameBeatTieAndSeatTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.drill = build_tie_drill()
        cls.summary = cls.drill["summary"]
        cls.system = cls.drill["system"]
        cls.signed_run = cls.drill["signed_run"]
        cls.package_run = cls.drill["package_run"]

    def test_two_sheets_cross_beat_two_and_lower_registration_wins(self) -> None:
        sheets = self.summary["two_sheets"]
        winner = sheets["SHEET-REG-001"]
        loser = sheets["SHEET-REG-002"]

        self.assertEqual(winner["capital_prefix"], ["1", "3/2", "9/4", "27/8"])
        self.assertEqual(loser["capital_prefix"], ["1", "3/2", "9/4", "9/8"])
        self.assertEqual(winner["first_cross_beat"], 2)
        self.assertEqual(loser["first_cross_beat"], 2)

        signed_case = winner["signed_route_case"]
        package_case = winner["package_route_case"]
        self.assertIsNotNone(signed_case)
        self.assertIsNotNone(package_case)
        self.assertEqual(signed_case["trial_id"], "SHEET-REG-001")
        self.assertEqual(signed_case["registration_no"], 1)
        self.assertEqual(signed_case["assigned_beat"], 2)
        self.assertEqual(signed_case["seat_id"], "SEAT-ONE")
        self.assertEqual(signed_case["duty_officer"], "值班人·林审")
        self.assertEqual(signed_case["case_id"], package_case["case_id"])

        self.assertEqual(loser["signed_overflow"]["registration_no"], 2)
        self.assertEqual(loser["signed_overflow"]["seat_id"], "SEAT-ONE")
        self.assertIn("already occupied", loser["signed_overflow"]["reason"])
        self.assertEqual(loser["package_overflow"]["overflow_id"] != "", True)

        self.assertEqual(len(self.signed_run.board.cases), 1)
        self.assertEqual(len(self.package_run.board.cases), 1)
        self.assertEqual(
            self.signed_run.board.cases[0].case_id,
            self.package_run.board.cases[0].case_id,
        )

    def test_both_routes_reconcile_to_same_occupancy(self) -> None:
        report = self.summary["reconciliation"]
        self.assertTrue(report["reconciled"], msg=json.dumps(report, ensure_ascii=False, indent=2))
        self.assertEqual(report["awarded_case_count_signed_route"], 1)
        self.assertEqual(report["awarded_case_count_package_route"], 1)
        self.assertTrue(report["manifest_signature_valid"])
        self.assertTrue(report["seat_decision_signatures_valid"])
        self.assertEqual(len(self.signed_run.decision_receipts), 3)
        self.assertEqual(len(self.package_run.decision_receipts), 3)
        seat = report["seats"][0]
        self.assertEqual(seat["seat_id"], "SEAT-ONE")
        self.assertEqual(seat["duty_officer"], "值班人·林审")
        self.assertTrue(seat["reconciled"])
        self.assertEqual(seat["signed_route_case"]["trial_id"], "SHEET-REG-001")
        self.assertEqual(seat["package_route_case"]["trial_id"], "SHEET-REG-001")

    def test_late_review_and_later_allocation_cannot_rewrite_beat_two(self) -> None:
        late = self.summary["late_and_reallocation"]
        self.assertEqual(
            late["loser_late_signed"]["decision"], "REJECTED_SEAT_FULL"
        )
        self.assertIsNone(late["loser_late_signed"]["existing_case_id"])
        self.assertEqual(
            late["winner_late_signed"]["decision"], "EXISTING_CASE_PRESERVED"
        )
        self.assertEqual(
            late["winner_late_signed"]["existing_case_id"],
            "CASE-DRILL-TIE-B2-B02-R001",
        )
        self.assertIn("cannot modify", late["post_open_reallocation_blocked"])

        with self.assertRaises(AllocationSealedError):
            self.system.attempt_reallocate()

        audit = self.signed_run.board.audit_occupancy(AUDIT_DATE, self.system.key_ring)
        self.assertTrue(audit.signature_valid)
        self.assertEqual(audit.seats[0]["occupied_by_trial"], "SHEET-REG-001")
        self.assertEqual(audit.cases[0].assigned_beat, 2)

    def test_historical_receipt_queries_prefix_timing_and_first_cross(self) -> None:
        query = self.summary["historical_query"]
        self.assertEqual(query["prefix_capital_at_beat2"], "9/4")
        self.assertEqual(query["first_crossing_threshold_2"]["first_cross_beat"], 2)
        self.assertEqual(
            query["first_crossing_threshold_2"]["crossing_receipt_id"],
            "RCPT-SHEET-REG-001-B02",
        )
        timing = query["beat2_timing"]
        self.assertLess(timing["prediction_arrived_at"], timing["result_revealed_at"])
        self.assertEqual(timing["classification"], "EFFECTIVE")

        receipt = self.drill["historical_receipt"]
        with self.assertRaises(ValueError):
            self.system.query_desk.query_prefix(receipt, 3)

    def test_cold_storage_blocks_package_replay_but_signed_prefix_remains(self) -> None:
        winner = "SHEET-REG-001"
        prefix = self.signed_run.signed_prefixes[winner]
        bundle = self.package_run.bundles[winner]

        # The demo retrieved the batch at the end; put it back into cold storage.
        self.system.archive.move_batch_to_cold("BATCH-TIE-MARKET-001")
        try:
            signed_check = verify_signed_prefix(prefix, self.system.key_ring, Fraction(2))
            self.assertTrue(signed_check.ok, msg=str(signed_check.errors))

            cold_replay = self.system.proof.verify_bundle(
                bundle, require_raw_market=True, role="review_seat"
            )
            self.assertFalse(cold_replay.ok)
            self.assertIn("cold storage", cold_replay.errors[0])

            with self.assertRaises(Exception):
                review_from_bare_closing_numbers()
        finally:
            self.system.archive.retrieve_batch("BATCH-TIE-MARKET-001")

        recovered = self.system.proof.verify_bundle(
            bundle, require_raw_market=True, role="review_seat"
        )
        self.assertTrue(recovered.ok, msg=str(recovered.errors))
        self.assertEqual(recovered.final_capital, Fraction(27, 8))


class SignatureAndTamperTests(unittest.TestCase):
    def test_tampered_receipt_and_signature_are_detected(self) -> None:
        drill = build_tie_drill()
        system = drill["system"]
        prefix = drill["signed_run"].signed_prefixes["SHEET-REG-001"]
        receipt = prefix.receipts[1]

        tampered_capital_receipt = replace(receipt, capital_after=Fraction(2, 1))
        tampered_prefix = replace(
            prefix,
            receipts=(prefix.receipts[0], tampered_capital_receipt, prefix.receipts[2]),
        )
        result = verify_signed_prefix(tampered_prefix, system.key_ring, Fraction(2))
        self.assertFalse(result.ok)
        self.assertTrue(any("hash mismatch" in error or "signature" in error for error in result.errors))

        bad_signature_receipt = replace(
            receipt,
            signature=Signature("HMAC-SHA256", "proof-desk", "0" * 64),
        )
        bad_signature_prefix = replace(
            prefix,
            receipts=(prefix.receipts[0], bad_signature_receipt, prefix.receipts[2]),
        )
        result = verify_signed_prefix(bad_signature_prefix, system.key_ring, Fraction(2))
        self.assertFalse(result.ok)
        self.assertTrue(any("Signature verification failed" in error for error in result.errors))

    def test_tampered_market_version_in_package_is_detected(self) -> None:
        drill = build_tie_drill()
        system = drill["system"]
        winner = "SHEET-REG-001"
        bundle = drill["package_run"].bundles[winner]
        package = bundle.packages[1]
        tampered_market = replace(package.market_version, price=Fraction(999))
        tampered_package = replace(package, market_version=tampered_market)
        tampered_bundle = replace(bundle, packages=(bundle.packages[0], tampered_package, bundle.packages[2]))

        replay = system.proof.verify_bundle(
            tampered_bundle, require_raw_market=False, role="review_seat"
        )
        self.assertFalse(replay.ok)
        self.assertTrue(any("hash mismatch" in error or "signature" in error for error in replay.errors))

    def test_adjacent_equal_prices_are_rejected(self) -> None:
        with self.assertRaises(ValueError):
            Direction.from_prices(Fraction(100), Fraction(100))

    def test_first_crossing_uses_inclusive_threshold(self) -> None:
        receipts = [
            replace(
                # Use a lightweight fake receipt object via actual demo prefix.
                build_tie_drill()["signed_run"].signed_prefixes["SHEET-REG-001"].receipts[0]
            )
        ]
        beat, receipt = first_crossing(receipts, Fraction(3, 2))
        self.assertEqual(beat, 1)
        self.assertEqual(receipt.capital_after, Fraction(3, 2))


class AnomalyAndCliTests(unittest.TestCase):
    def test_late_duplicate_and_missing_beat_are_separated_and_chain_continues(self) -> None:
        edge = build_edge_drill()
        self.assertEqual(
            edge["classifications"],
            {
                1: "EFFECTIVE",
                2: "DUPLICATE_AMBIGUOUS",
                3: "MISSING",
                4: "LATE",
            },
        )
        self.assertEqual(edge["receipt_beats"], [1, 2, 3, 4])
        self.assertEqual(edge["capital_prefix"], ["1", "3/2", "3/2", "3/2", "3/2"])
        self.assertEqual(
            edge["receipt_statuses"],
            ["HIT", "DUPLICATE_AMBIGUOUS", "MISSING_PREDICTION", "LATE_PREDICTION"],
        )
        self.assertTrue(edge["chain_valid"])
        kinds = {anomaly["kind"] for anomaly in edge["anomalies"]}
        self.assertIn("LATE", kinds)
        self.assertIn("DUPLICATE_AMBIGUOUS", kinds)

    def test_full_demo_report_is_json_serializable_and_reconciled(self) -> None:
        report = run_demo()
        encoded = json.dumps(report, ensure_ascii=False)
        self.assertIn("9/4", encoded)
        self.assertTrue(report["same_beat_tie_drill"]["reconciliation"]["reconciled"])

    def test_cli_writes_report_file(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            output = Path(tmp) / "report.json"
            rc = cli_main(["demo", "--output", str(output)])
            self.assertEqual(rc, 0)
            data = json.loads(output.read_text(encoding="utf-8"))
            self.assertTrue(data["same_beat_tie_drill"]["reconciliation"]["reconciled"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
