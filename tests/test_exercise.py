"""Acceptance tests for exercise 2184.

Run from repository root:
    python3 -m unittest discover -s tests -v
"""
from __future__ import annotations

import copy
import json
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from renovote.cabinet import build_voucher, evaluate_request, verify_voucher  # noqa: E402
from renovote.engine import (  # noqa: E402
    authorization_for_proposal,
    consent_matches_package,
    evaluate_round,
    majority_threshold,
)
from renovote.late import load_imported_ballot, load_imported_work_record, run_late_branch  # noqa: E402
from renovote.repository import DEFAULT_DATA_DIR, DataBundle  # noqa: E402
from renovote.store import Store  # noqa: E402


class FixtureTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.bundle = DataBundle(DEFAULT_DATA_DIR)
        cls.evaluation = evaluate_round(
            cls.bundle.ballots, cls.bundle.proposals, cls.bundle.round,
            ballot_key=cls.bundle.ballot_key, verify_sigs=True,
        )
        cls.auth = cls.evaluation["authorizations"][0]

    def test_six_items_and_twenty_ballots(self) -> None:
        self.assertEqual(6, len(self.bundle.items))
        self.assertEqual(
            ["DRN", "NLT", "WAL", "PAV", "CAM", "GRN"],
            [it["item_code"] for it in self.bundle.items],
        )
        self.assertEqual(20, len(self.bundle.ballots))
        self.assertEqual([], self.evaluation["withdrawn_or_invalid"])

    def test_majority_threshold(self) -> None:
        self.assertEqual(11, majority_threshold(20))
        self.assertEqual(11, majority_threshold(21))
        self.assertEqual(10, majority_threshold(19))  # raw rule; round mutations pin 11

    def test_baseline_tally_and_single_winner(self) -> None:
        counts = {t["proposal_id"]: t["count"] for t in self.evaluation["tallies"]}
        self.assertEqual({"P-LNW": 11, "P-R": 5, "P-PAV": 2, "P-CAM": 1, "P-GRN": 1}, counts)
        self.assertEqual(["P-LNW@rev-1"], self.evaluation["authorized_proposal_keys"])
        self.assertEqual([f"V{i:02d}" for i in range(1, 12)],
                         self.auth["consent_basis"]["support_ballot_ids"])
        self.assertIn("V11", self.auth["consent_basis"]["pivotal_ballot_ids"])

    def test_approved_quota_lands_per_item_and_headroom_is_locked(self) -> None:
        quota = {l["item_code"]: l["approved_quota"] for l in self.auth["approved_lines"]}
        self.assertEqual({"DRN": 4200, "NLT": 1500, "WAL": 1800}, quota)
        self.assertEqual(7500, self.auth["approved_total"])
        self.assertEqual(10000, self.auth["round_budget_cap"])
        self.assertEqual(2500, self.auth["cap_headroom_not_assigned"])
        self.assertTrue(all(c["ok"] == "true" for c in self.auth["prerequisite_checks"]))

    def test_coalitions_are_disjoint_no_stitching(self) -> None:
        r_ids = {b for t in self.evaluation["tallies"] if t["proposal_id"] == "P-R"
                 for b in t["ballot_ids"]}
        ln_ids = set(self.auth["consent_basis"]["support_ballot_ids"])
        self.assertTrue(r_ids.isdisjoint(ln_ids))
        # No authorized package may pair the R detail with night lights.
        for a in self.evaluation["authorizations"]:
            details = {l.get("detail_id") for l in a["approved_lines"]}
            items = {l["item_code"] for l in a["approved_lines"]}
            self.assertFalse("DRN-R" in details and "NLT" in items)

    def test_matching_is_generic_and_not_hardcoded_to_plan_ids(self) -> None:
        # The V08 conditional boundary must recognize a brand-new drainage detail
        # id that appears nowhere in the engine or fixtures' candidate set.
        boundary = self.bundle.ballots[7]["consent"]  # V08
        self.assertEqual("scope", boundary["mode"])
        future_pkg = {
            "proposal_id": "P-LNW", "revision": "rev-future",
            "total_quota": 7400,
            "lines": [
                {"item_code": "DRN", "role": "drainage", "detail_id": "DRN-FUTURE-XYZ-9",
                 "amount_quota": 4100, "condition_tags": ["PUB-DRN-SPEC-A"]},
                {"item_code": "NLT", "role": "night_light", "detail_id": "NLT-STD",
                 "amount_quota": 1500, "condition_tags": []},
                {"item_code": "WAL", "role": "wall_repair", "detail_id": "WAL-STD",
                 "amount_quota": 1800, "condition_tags": []},
            ],
        }
        ok, reasons = consent_matches_package(boundary, future_pkg)
        self.assertTrue(ok, reasons)
        # Cap breach and missing public tag must fail generically.
        bad_cap = copy.deepcopy(future_pkg)
        bad_cap["lines"][0]["amount_quota"] = 4300
        bad_cap["total_quota"] = 7600
        ok2, _ = consent_matches_package(boundary, bad_cap)
        self.assertFalse(ok2)
        missing_tag = copy.deepcopy(future_pkg)
        missing_tag["lines"][0]["condition_tags"] = []
        ok3, reasons3 = consent_matches_package(boundary, missing_tag)
        self.assertFalse(ok3)
        self.assertTrue(any("PUB-DRN-SPEC-A" in r for r in reasons3))
        # Engine source must not identify consent by the two published plan ids.
        engine_src = (ROOT / "renovote" / "engine.py").read_text(encoding="utf-8")
        self.assertNotIn("DRN-L", engine_src)
        self.assertNotIn("DRN-R", engine_src)


class PaymentCabinetTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.bundle = DataBundle(DEFAULT_DATA_DIR)
        ev = evaluate_round(cls.bundle.ballots, cls.bundle.proposals, cls.bundle.round,
                            ballot_key=cls.bundle.ballot_key)
        cls.auth = ev["authorizations"][0]
        cls.tmp = Path(tempfile.mkdtemp(prefix="renovote_test_"))
        cls.store = Store(cls.tmp / "store").attach_keys(cls.bundle.cabinet_key)
        cls.store.seed_from_bundle(cls.bundle)
        cls.store.save_authorization(cls.auth)

    @classmethod
    def tearDownClass(cls) -> None:
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def _pay(self, request_id: str, record_id: str, voucher_no: str):
        req = self.bundle.request(request_id)
        rec = self.bundle.work_record(record_id)
        payee = self.bundle.payee(rec["payee_no"])
        decision = evaluate_request(req, authorization=self.auth, work_record=rec,
                                    payee=payee, consumptions=self.store.consumptions)
        if decision["decision"] == "PAYABLE":
            voucher = build_voucher(voucher_no=voucher_no, request=req, authorization=self.auth,
                                    work_record=rec, payee=payee, decision=decision,
                                    cabinet_key=self.bundle.cabinet_key)
            seal_ok, problems = verify_voucher(voucher, self.bundle.cabinet_key)
            self.assertTrue(seal_ok, problems)
            self.store.add_voucher(voucher, voucher["budget_consumption"])
            return decision, voucher
        return decision, None

    def test_normal_drn_payment_consumes_budget_line(self) -> None:
        decision, voucher = self._pay("PR-001", "WR-DRN-L-01", "RCPT-T-0001")
        self.assertEqual("PAYABLE", decision["decision"], decision["reasons"])
        self.assertEqual(4200, voucher["amount"])
        cons = voucher["budget_consumption"]
        self.assertEqual("DRN", cons["item_code"])
        self.assertEqual(0, cons["remaining_after"])

    def test_independent_wal_payment(self) -> None:
        decision, voucher = self._pay("PR-002", "WR-WAL-01", "RCPT-T-0002")
        self.assertEqual("PAYABLE", decision["decision"], decision["reasons"])
        self.assertEqual(1800, voucher["amount"])
        self.assertEqual("WAL", voucher["budget_consumption"]["item_code"])

    def test_pav_accepted_but_no_authorization(self) -> None:
        rec = self.bundle.work_record("WR-PAV-01")
        decision = evaluate_request(self.bundle.request("PR-003"),
                                    authorization=authorization_for_proposal(
                                        evaluate_round(self.bundle.ballots, self.bundle.proposals,
                                                       self.bundle.round, ballot_key=self.bundle.ballot_key),
                                        "P-PAV"),
                                    work_record=rec, payee=self.bundle.payee(rec["payee_no"]),
                                    consumptions=[])
        self.assertEqual("REJECTED", decision["decision"])
        self.assertIn("NO_AUTHORIZATION", decision["reason_codes"])

    def test_nlt_pending_acceptance_blocked(self) -> None:
        rec = self.bundle.work_record("WR-NLT-01")
        decision = evaluate_request(self.bundle.request("PR-004"), authorization=self.auth,
                                    work_record=rec, payee=self.bundle.payee(rec["payee_no"]),
                                    consumptions=[])
        self.assertEqual("REJECTED", decision["decision"])
        self.assertIn("ACCEPTANCE_NOT_QUALIFIED", decision["reason_codes"])

    def test_cross_item_and_over_quota_blocked(self) -> None:
        pav = self.bundle.work_record("WR-PAV-01")
        d_cross = evaluate_request({"request_id": "X1", "proposal_id": "P-LNW"},
                                   authorization=self.auth, work_record=pav,
                                   payee=self.bundle.payee("PAYEE-003"), consumptions=[])
        self.assertIn("ITEM_NOT_AUTHORIZED", d_cross["reason_codes"])

        over = copy.deepcopy(self.bundle.work_record("WR-DRN-L-01"))
        over["received_qty"] = 200
        over["amount"] = 6000
        d_over = evaluate_request({"request_id": "X2", "proposal_id": "P-LNW"},
                                   authorization=self.auth, work_record=over,
                                   payee=self.bundle.payee("PAYEE-001"), consumptions=[])
        self.assertIn("QUOTA_EXCEEDED", d_over["reason_codes"])

    def test_voucher_tamper_evident(self) -> None:
        # Build a fresh voucher without persisting to avoid duplicate numbers.
        rec = self.bundle.work_record("WR-DRN-L-01")
        decision = evaluate_request(self.bundle.request("PR-001"), authorization=self.auth,
                                     work_record=rec, payee=self.bundle.payee("PAYEE-001"),
                                     consumptions=[])
        voucher = build_voucher(voucher_no="RCPT-T-TAMPER", request=self.bundle.request("PR-001"),
                                authorization=self.auth, work_record=rec,
                                payee=self.bundle.payee("PAYEE-001"), decision=decision,
                                cabinet_key=self.bundle.cabinet_key)
        ok, _ = verify_voucher(voucher, self.bundle.cabinet_key)
        self.assertTrue(ok)
        tampered = copy.deepcopy(voucher)
        tampered["amount"] = 1
        ok2, problems = verify_voucher(tampered, self.bundle.cabinet_key)
        self.assertFalse(ok2)
        self.assertTrue(problems)


class MutationTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.bundle = DataBundle(DEFAULT_DATA_DIR)
        cls.threshold = 11

    def test_withdraw_pivotal_V11_returns_no_authorization(self) -> None:
        variant = [b for b in self.bundle.ballots if b["ballot_id"] != "V11"]
        ev = evaluate_round(variant, self.bundle.proposals, self.bundle.round,
                            ballot_key=self.bundle.ballot_key,
                            threshold_override=self.threshold)
        ln = next(t for t in ev["tallies"] if t["proposal_id"] == "P-LNW")
        self.assertEqual(10, ln["count"])
        self.assertEqual([], ev["authorizations"])
        auth = authorization_for_proposal(ev, "P-LNW")
        rec = self.bundle.work_record("WR-DRN-L-01")
        decision = evaluate_request(self.bundle.request("PR-001"), authorization=auth,
                                    work_record=rec, payee=self.bundle.payee("PAYEE-001"),
                                    consumptions=[])
        self.assertEqual("REJECTED", decision["decision"])
        self.assertEqual(["NO_AUTHORIZATION"], decision["reason_codes"])

    def test_every_coalition_vote_is_pivotal(self) -> None:
        for bid in [f"V{i:02d}" for i in range(1, 12)]:
            variant = [b for b in self.bundle.ballots if b["ballot_id"] != bid]
            ev = evaluate_round(variant, self.bundle.proposals, self.bundle.round,
                                verify_sigs=False, threshold_override=11)
            self.assertEqual([], ev["authorizations"], f"removing {bid} must collapse the package")

    def test_withdraw_drn_acceptance_blocks_drn_but_wal_pays(self) -> None:
        ev = evaluate_round(self.bundle.ballots, self.bundle.proposals, self.bundle.round,
                            ballot_key=self.bundle.ballot_key)
        auth = ev["authorizations"][0]
        records = copy.deepcopy(self.bundle.work_records)
        drn = next(w for w in records if w["work_record_id"] == "WR-DRN-L-01")
        drn["acceptance"]["status"] = "withdrawn"
        d_drn = evaluate_request(self.bundle.request("PR-001"), authorization=auth,
                                 work_record=drn, payee=self.bundle.payee("PAYEE-001"),
                                 consumptions=[])
        self.assertIn("ACCEPTANCE_NOT_QUALIFIED", d_drn["reason_codes"])
        wal = self.bundle.work_record("WR-WAL-01")
        d_wal = evaluate_request(self.bundle.request("PR-002"), authorization=auth,
                                 work_record=wal, payee=self.bundle.payee("PAYEE-002"),
                                 consumptions=[])
        self.assertEqual("PAYABLE", d_wal["decision"], d_wal["reasons"])


class PersistenceQueryTest(unittest.TestCase):
    def test_reopen_store_queries_and_chain(self) -> None:
        bundle = DataBundle(DEFAULT_DATA_DIR)
        tmp = Path(tempfile.mkdtemp(prefix="renovote_persist_"))
        try:
            store = Store(tmp / "store").attach_keys(bundle.cabinet_key)
            store.seed_from_bundle(bundle)
            ev = evaluate_round(bundle.ballots, bundle.proposals, bundle.round,
                                ballot_key=bundle.ballot_key)
            store.save_authorization(ev["authorizations"][0])
            rec = bundle.work_record("WR-DRN-L-01")
            decision = evaluate_request(bundle.request("PR-001"), authorization=ev["authorizations"][0],
                                        work_record=rec, payee=bundle.payee("PAYEE-001"),
                                        consumptions=[])
            voucher = build_voucher(voucher_no="RCPT-PERSIST-1", request=bundle.request("PR-001"),
                                    authorization=ev["authorizations"][0], work_record=rec,
                                    payee=bundle.payee("PAYEE-001"), decision=decision,
                                    cabinet_key=bundle.cabinet_key)
            store.add_voucher(voucher, voucher["budget_consumption"])

            # Simulate reopening in a brand-new object/process.
            reopened = Store(tmp / "store").attach_keys(bundle.cabinet_key)
            qp = reopened.query_by_proposal("P-LNW")
            self.assertEqual(1, len(qp["vouchers"]))
            self.assertEqual(4200, qp["total_paid"])
            qr = reopened.query_by_receipt("RCPT-PERSIST-1")
            self.assertTrue(qr["found"])
            self.assertTrue(qr["seal_verification"]["ok"])
            ok, msg = reopened.verify_chain()
            self.assertTrue(ok, msg)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


class LateBranchTest(unittest.TestCase):
    def test_import_files_are_valid_and_branch_closes(self) -> None:
        bundle = DataBundle(DEFAULT_DATA_DIR)
        vote = load_imported_ballot(ROOT / "data" / "import" / "new_vote.json", bundle.ballot_key)
        self.assertEqual("V21", vote["ballot_id"])
        rec = load_imported_work_record(ROOT / "data" / "import" / "new_acceptance.json")
        self.assertEqual("WR-DRN-ALT-01", rec["work_record_id"])
        self.assertEqual(4050, rec["amount"])

        tmp = Path(tempfile.mkdtemp(prefix="renovote_late_"))
        try:
            report = run_late_branch(DEFAULT_DATA_DIR, tmp)
            before = report["before_import"]
            self.assertEqual(["V08", "V09", "V10", "V11"],
                             before["generic_tally"]["matched_ballot_ids"])
            self.assertEqual([f"V{i:02d}" for i in range(1, 8)],
                             before["opinion_consumption"][
                                 "direct_pinned_to_original_revision_not_transferable"])
            self.assertEqual(["V08", "V09", "V10", "V11", "V21"],
                             report["after_import"]["generic_tally"]["matched_ballot_ids"])
            self.assertEqual(4050, report["final_voucher"]["amount"])
            self.assertTrue(report["final_voucher"]["seal_ok"])
            self.assertTrue(report["chain"]["ok"])
            self.assertTrue(report["query_by_receipt"]["found"])
            # Artifacts are on disk and parseable.
            for name in ("late_branch_report.json", "late_substitution_before_import.json",
                         "late_substitution_after_import.json", "late_payment_decision.json"):
                self.assertTrue((tmp / name).exists(), name)
                json.loads((tmp / name).read_text(encoding="utf-8"))
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    unittest.main(verbosity=2)
