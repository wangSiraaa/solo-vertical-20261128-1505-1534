import tempfile
import unittest
from pathlib import Path

from fund_drill.demo import run_demo
from fund_drill.manifests import ManifestError, import_manifest
from fund_drill.rational import Q, load_json
from fund_drill.signing import sign_document, verify_signature
from fund_drill.treasury import TreasuryCabinet
from fund_drill.world import World


class ManifestLifecycleTests(unittest.TestCase):
    def setUp(self):
        self.world = World("TEST-CYCLE", b"clearing-key")
        self.world.add_member("A", "甲", 1, 10, 0)
        self.event = self.world.register_event({
            "event_id": "EVT-T",
            "name": "lifecycle",
            "occurred_at": "2026-12-02T09:00:00+08:00",
            "due_at": "2026-12-02T17:00:00+08:00",
            "defaulter_id": "D",
            "confirmed_loss": 10,
            "defaulter_margin_amount": 0,
            "house_fund_amount": 0,
            "survivor_ids": ["A"],
        })
        self.call = self.world.calls["CALL-001-A"]
        self.cab = TreasuryCabinet("TREASURY-A", "A", "甲金库", b"cab-key", 10)

    def test_transit_arrival_dedup_and_tamper(self):
        aprs = self.cab.pay_due_calls(
            [self.call], "2026-12-02", "2026-12-02T10:00:00+08:00",
            confirm_same_day=False,
        )
        self.assertEqual(len(aprs), 1)
        apr_id = aprs[0]["appropriation_id"]

        mf1 = self.cab.build_manifest(
            "TEST-CYCLE", "2026-12-02", "2026-12-02T17:00:00+08:00", "MF-1"
        )
        batch1 = import_manifest(self.world, mf1, b"cab-key")
        self.assertEqual(batch1["in_transit_records"], 1)
        self.assertEqual(self.call["paid_confirmed"], 0)
        self.assertEqual(self.call["in_transit"], Q(10))
        self.assertEqual(self.call["status"], "partial")

        arrival = self.cab.confirm_arrival(
            apr_id, "2026-12-03T09:00:00+08:00", "2026-12-03"
        )
        mf2 = self.cab.build_manifest(
            "TEST-CYCLE", "2026-12-03", "2026-12-03T17:00:00+08:00", "MF-2"
        )
        batch2 = import_manifest(self.world, mf2, b"cab-key")
        self.assertEqual(batch2["arrivals_posted"], 1)
        self.assertEqual(self.call["paid_confirmed"], Q(10))
        self.assertEqual(self.call["in_transit"], 0)
        self.assertEqual(self.call["status"], "paid")
        self.assertEqual(len(self.world.arrival_events), 1)

        # Exact re-delivery of MF-2 is ignored by receipt id.
        dup = import_manifest(self.world, mf2, b"cab-key")
        self.assertEqual(dup["duplicate_receipts"], 1)
        self.assertEqual(len(self.world.arrival_events), 1)

        # A new receipt id for the same already-arrived appropriation is also
        # recognized as duplicate appropriation delivery.
        duplicate_receipt = dict(arrival)
        duplicate_receipt["receipt_id"] = "RCP-DUPLICATE-NEW-ID"
        mf_dup = sign_document({
            "document_type": "treasury_daily_signed_manifest",
            "manifest_id": "MF-DUP",
            "cycle_id": "TEST-CYCLE",
            "cabinet_id": self.cab.cabinet_id,
            "member_id": "A",
            "report_date": "2026-12-03",
            "receipt_cutoff": "2026-12-03T17:00:00+08:00",
            "signer_software": "test-signer",
            "receipts": [duplicate_receipt],
        }, b"cab-key", "test-signer")
        batch_dup = import_manifest(self.world, mf_dup, b"cab-key")
        self.assertEqual(batch_dup["duplicate_appropriation_deliveries"], 1)
        self.assertEqual(self.call["paid_confirmed"], Q(10))
        self.assertEqual(len(self.world.arrival_events), 1)

        tampered = dict(mf2)
        tampered_receipts = [dict(r) for r in mf2["receipts"]]
        tampered_receipts[0]["amount"] = "9"
        tampered["receipts"] = tampered_receipts
        with self.assertRaises(ManifestError):
            import_manifest(self.world, tampered, b"cab-key")

    def test_return_after_arrival_then_makeup_is_traceable(self):
        first = self.cab.pay_due_calls(
            [self.call], "2026-12-02", "2026-12-02T10:00:00+08:00"
        )[0]
        mf_day1 = self.cab.build_manifest(
            "TEST-CYCLE", "2026-12-02", "2026-12-02T17:00:00+08:00", "MF-RET-1"
        )
        import_manifest(self.world, mf_day1, b"cab-key")
        self.assertEqual(self.call["paid_confirmed"], Q(10))
        self.assertEqual(self.call["status"], "paid")

        return_receipt = self.cab.return_appropriation(
            first["appropriation_id"], "2026-12-03T09:00:00+08:00", "2026-12-03",
            reason="bank_returned",
        )
        mf_return = self.cab.build_manifest(
            "TEST-CYCLE", "2026-12-03", "2026-12-03T17:00:00+08:00", "MF-RET-2"
        )
        return_batch = import_manifest(self.world, mf_return, b"cab-key")
        self.assertEqual(return_batch["returns_posted"], 1)
        self.assertEqual(self.call["paid_confirmed"], 0)
        self.assertEqual(self.call["status"], "issued")
        self.assertEqual(len(self.world.return_events), 1)
        self.assertEqual(self.cab.cash_on_hand, Q(10))

        # Before making up, the audit view still links the original appropriation,
        # its arrival event, and the later return event.
        audit_trail = {
            "call": self.call["call_id"],
            "appropriation": first["appropriation_id"],
            "prior_status": return_receipt["previous_status"],
            "arrival_events": [e["receipt_id"] for e in self.world.arrival_events],
            "return_events": [e["receipt_id"] for e in self.world.return_events],
        }
        self.assertEqual(audit_trail["prior_status"], "arrived")
        self.assertEqual(audit_trail["arrival_events"], ["RCP-APR-20261202-A-001"])
        self.assertEqual(audit_trail["return_events"], ["RCP-APR-20261202-A-001-RT"])

        makeup = self.cab.pay_due_calls(
            [self.call], "2026-12-03", "2026-12-03T10:00:00+08:00"
        )[0]
        self.assertEqual(makeup["amount"], Q(10))
        mf_makeup = self.cab.build_manifest(
            "TEST-CYCLE", "2026-12-03", "2026-12-03T17:00:00+08:00", "MF-RET-3"
        )
        makeup_batch = import_manifest(self.world, mf_makeup, b"cab-key")
        self.assertEqual(makeup_batch["new_receipts"], 1)
        self.assertEqual(makeup_batch["duplicate_receipts"], 1)  # return receipt re-sent
        self.assertEqual(self.call["paid_confirmed"], Q(10))
        self.assertEqual(self.call["status"], "paid")

        repeated_return = import_manifest(self.world, mf_return, b"cab-key")
        self.assertEqual(repeated_return["duplicate_receipts"], 1)
        self.assertEqual(len(self.world.return_events), 1)

    def test_other_case_lock_causes_partial_payment(self):
        self.cab.add_other_case_lock(
            2, "OTHER-CASE", "2026-12-02T08:00:00+08:00", "LOCK-X"
        )
        aprs = self.cab.pay_due_calls(
            [self.call], "2026-12-02", "2026-12-02T10:00:00+08:00"
        )
        self.assertEqual(aprs[0]["amount"], Q(8))
        self.assertEqual(self.cab.cash_on_hand, Q(2))
        self.assertEqual(self.cab.active_lock_total(), Q(2))
        self.assertEqual(self.cab.available_cash(), Q(0))


class EndToEndDemoTests(unittest.TestCase):
    def test_demo_bundle_and_signatures(self):
        with tempfile.TemporaryDirectory() as td:
            out = Path(td) / "bundle"
            summary = run_demo(out)
            self.assertEqual(summary["assertions_passed"][0],
                             "canonical base allocates A=3 B=5")
            self.assertEqual(summary["final_call_status"]["CALL-002-B"]["paid_confirmed"], Q(5))
            self.assertEqual(summary["final_call_status"]["CALL-002-B"]["status"], "paid")

            answer = (out / "ANSWER.md").read_text(encoding="utf-8")
            self.assertIn("甲签 3，乙签 5", answer)

            for manifest_path in (out / "manifests").glob("*.json"):
                doc = load_json(str(manifest_path))
                member = doc["member_id"]
                key = b"course-treasury-a-hmac-key" if member == "A" else b"course-treasury-b-hmac-key"
                self.assertTrue(verify_signature(doc, key), manifest_path.name)

            for stmt_path in (out / "statements").glob("*.json"):
                doc = load_json(str(stmt_path))
                self.assertTrue(verify_signature(doc, b"course-clearing-house-hmac-key"),
                                stmt_path.name)

            for recompute_path in (out / "member-recompute").glob("*.json"):
                doc = load_json(str(recompute_path))
                self.assertTrue(verify_signature(doc, b"course-clearing-house-hmac-key"),
                                recompute_path.name)
                self.assertTrue(doc["prepay_recomputation"]["matches_ledger"])

            b_treasury = load_json(str(out / "treasury" / "TREASURY-B.local-record.json"))
            self.assertIn("APR-20261202-B-001", b_treasury["appropriations"])
            self.assertIn("APR-20261203-B-001", b_treasury["appropriations"])

            blocked = load_json(str(out / "audit" / "live-receipt-request-blocked.json"))
            self.assertEqual(blocked["cabinet_id"], "TREASURY-A")
            self.assertEqual(blocked["same_day_reconciliation"], "use_imported_signed_manifest")

            stmt2 = load_json(str(out / "statements" / "DAY-STMT-20261202.signed.json"))
            b_row = next(r for r in stmt2["members"] if r["member_id"] == "B")
            self.assertEqual(b_row["day_confirmed_collected"], "3")
            self.assertEqual(b_row["issued_but_unpaid"], "2")
            self.assertEqual(stmt2["totals"]["cycle_cap_shortfall_unissued"], "0")

            worked = load_json(str(out / "worked-examples.json"))
            base_orders = worked["base_full_payment"]["allocation"]["assessment"]["orders"]
            self.assertEqual([(o["member_id"], o["allocated_amount"]) for o in base_orders],
                             [("A", "3"), ("B", "5")])
            boundary = worked["all_caps_boundary"]["allocation"]["assessment"]
            self.assertEqual(boundary["unissued_shortfall"], "6")
            self.assertEqual(
                [(o["member_id"], o["allocated_amount"]) for o in boundary["orders"]],
                [("A", "2"), ("B", "2")],
            )


if __name__ == "__main__":
    unittest.main()
