"""单元测试（标准库 unittest，零第三方依赖）：

运行：python -m unittest discover -s tests -v
覆盖两条审批路线、政策切换、供应方门户与独立复演的硬规则。
"""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from multisig_wallet.canonical import canonical, digest
from multisig_wallet.ledger import Ledger, LedgerError
from multisig_wallet.models import AllowOp, PayOp, RevokeOp
from multisig_wallet.policy import PolicyBook
from multisig_wallet.replay import (
    final_verdict,
    replay_member_balances,
    verify_confirmation_chain,
)
from multisig_wallet.sealed import RetryableError
from multisig_wallet.signing import KeyStore
from multisig_wallet.supplier import SupplierPortal
from multisig_wallet.workstation import Workstation

FX = Path(__file__).resolve().parent.parent / "fixtures"


def make_ws(member, book, ledger, keys):
    return Workstation(
        f"ws-{member}", member, book, ledger,
        KeyStore.for_member(member), verify_book=keys,
    )


class BaseCase(unittest.TestCase):
    def setUp(self):
        self.book = PolicyBook.from_fixture(FX / "wallet" / "policy.json")
        self.keys = KeyStore.teaching_keystore(["A", "B", "C", "D"])
        self.ledger = Ledger(dict(self.book.funds))

    def ws(self, member, ledger=None):
        return make_ws(member, self.book, ledger or self.ledger, self.keys)


class TestCanonicalAndPolicy(BaseCase):
    def test_canonical_encoding_is_order_independent(self):
        self.assertEqual(
            canonical({"x": 1, "y": [1, 2]}), canonical({"y": [1, 2], "x": 1})
        )
        self.assertEqual(digest({"x": 1}), digest({"x": 1}))

    def test_policy_switches_at_height(self):
        self.assertEqual(self.book.at(0).version, "v1")
        self.assertEqual(self.book.at(4).version, "v1")
        self.assertEqual(self.book.at(5).version, "v2")
        self.assertEqual(self.book.at(4).weight_of("D"), 0)
        self.assertEqual(self.book.at(6).weight_of("D"), 2)
        self.assertFalse(self.book.at(6).is_member("C"))


class TestLedger(BaseCase):
    def test_batch_id_is_idempotent(self):
        ops = [PayOp("ship", "USDx", 2)]
        r1 = self.ledger.apply_batch("B1", ops, "v1", "sealed")
        r2 = self.ledger.apply_batch("B1", ops, "v1", "sealed")
        self.assertIs(r1, r2)
        self.assertEqual(self.ledger.balances["USDx"], 18)

    def test_failed_batch_rolls_back_and_is_retryable(self):
        bad = [PayOp("ship", "USDx", 2), PayOp("ship", "USDx", 1_000)]
        with self.assertRaises(LedgerError):
            self.ledger.apply_batch("B2", bad, "v1", "sealed")
        self.assertEqual(self.ledger.balances, {"USDx": 20, "EURx": 20})
        self.assertNotIn("B2", self.ledger.receipts)


class TestSealedRoute(BaseCase):
    def _po8(self, ws):
        return ws.draft_proposal("PO8", [
            ["allow", "repair", "USDx", 12], ["pay", "ship", "USDx", 2],
        ], 2)

    def test_locks_policy_and_freezes_budget(self):
        ws_a, ws_b = self.ws("A"), self.ws("B")
        prop = self._po8(ws_a)
        ws_a.sign_sealed(prop, 2)
        self.assertEqual(self.ledger.frozen, {"USDx": 2})
        self.assertEqual(ws_a.sealed.batches["PO8"].locked_policy, "v1")

        with tempfile.TemporaryDirectory() as d:
            draft = ws_a.export_draft("PO8", Path(d) / "draft.json")
            ws_b.receive_draft(draft)
        ws_b.sign_sealed(prop, 3)
        receipt = ws_b.sealed.execute_local("PO8", 4)
        self.assertEqual(receipt.ops, [
            ["allow", "repair", "USDx", 12], ["pay", "ship", "USDx", 2],
        ])
        self.assertEqual(receipt.policy, "v1")
        self.assertEqual(self.ledger.frozen, {})
        self.assertEqual(self.ledger.balances["USDx"], 18)

    def test_rejects_tampered_operations(self):
        import copy
        ws_a = self.ws("A")
        prop = self._po8(ws_a)
        ws_a.sign_sealed(prop, 2)
        tampered = copy.deepcopy(prop)
        object.__setattr__(tampered, "ops", [AllowOp("repair", "USDx", 11)])
        with self.assertRaises(ValueError) as ctx:
            ws_a.sealed.confirm(tampered, "A", 3)
        self.assertIn("封存哈希", str(ctx.exception))

    def test_quorum_uses_locked_policy_after_v2_switch(self):
        ws_a, ws_d = self.ws("A"), self.ws("D")
        prop = ws_a.draft_proposal("P", [["pay", "x", "EURx", 1]], 2)
        ws_a.sign_sealed(prop, 2)
        while self.ledger.height < 6:
            self.ledger.tick()
        # D 站没有该批次；无草稿直接确认被挡（必须先接力）
        with self.assertRaises(PermissionError):
            ws_d.sealed.confirm(prop, "D", 6)
        # D 站可以接收 A 的合法草稿（A 在锁定的 v1 名册内），
        # 但 D 自己不在 v1 名册，追加确认时被锁政策挡住
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            from pathlib import Path
            draft = ws_a.export_draft("P", Path(d) / "draft.json")
            ws_d.receive_draft(draft)
            with self.assertRaises(PermissionError) as ctx:
                ws_d.sign_sealed(prop, 6)
        self.assertIn("名册", str(ctx.exception))

    def test_precondition_drift_is_retryable(self):
        ws_a = self.ws("A")
        prop = ws_a.draft_proposal("P", [["pay", "x", "USDx", 1]], 2)
        self.ledger.apply_batch(
            "OTHER", [PayOp("x", "USDx", 5)], "v1", "sealed"
        )
        with self.assertRaises(RetryableError):
            ws_a.sign_sealed(prop, 3)
        self.assertNotIn("P", ws_a.sealed.batches)

    def test_confirmation_chain_detection(self):
        ws_a, ws_b = self.ws("A"), self.ws("B")
        prop = ws_a.draft_proposal("P", [["pay", "x", "USDx", 1]], 2)
        ws_a.sign_sealed(prop, 2)
        with tempfile.TemporaryDirectory() as d:
            draft = ws_a.export_draft("P", Path(d) / "draft.json")
            ws_b.receive_draft(draft)
        ws_b.sign_sealed(prop, 3)
        with tempfile.TemporaryDirectory() as d:
            path = ws_b.handoff("P", Path(d) / "b.json")
            bundle = json.loads(Path(path).read_text("utf-8"))
        self.assertTrue(
            verify_confirmation_chain(
                bundle["confirmations"], self.book, self.keys
            )["all_intact"]
        )
        bundle["confirmations"][0]["tag"] = "0" * 64
        self.assertFalse(
            verify_confirmation_chain(
                bundle["confirmations"], self.book, self.keys
            )["all_intact"]
        )


class TestScopedRoute(BaseCase):
    def _pair(self, bands):
        ws_a, ws_b = self.ws("A"), self.ws("B")
        ws_a.scoped.add_consent(
            "PO8", "A", "repair", "USDx", bands[0], 2,
            also_pay=PayOp("ship", "USDx", 2),
        )
        # A 的同意离线交给 B 站验签接力，B 再签
        ws_b.scoped.import_consent(ws_a.scoped.consents["PO8"][0].record())
        ws_b.scoped.add_consent(
            "PO8", "B", "repair", "USDx", bands[1], 2,
            also_pay=PayOp("ship", "USDx", 2),
        )
        return ws_a, ws_b

    def test_common_band_accepts_11_rejects_14_and_foreign_currency(self):
        ws_a, ws_b = self._pair(((9, 12), (11, 12)))
        prop = ws_a.draft_proposal("PO8", [
            ["allow", "repair", "USDx", 12], ["pay", "ship", "USDx", 2],
        ], 2)
        plan = ws_b.scoped.evaluate(
            prop,
            [
                ("S11", AllowOp("repair", "USDx", 11)),
                ("S14", AllowOp("repair", "USDx", 14)),
                ("EUR", AllowOp("repair", "EURx", 12)),
                ("pay", PayOp("ship", "USDx", 2)),
            ],
            4,
        )
        self.assertEqual(
            [op.to_tuple() for op in plan.executable],
            [["allow", "repair", "USDx", 11], ["pay", "ship", "USDx", 2]],
        )
        self.assertEqual({r.ref for r in plan.returned}, {"S14", "EUR"})
        receipt = ws_b.scoped.execute(prop, plan)
        self.assertEqual(receipt.source, "scoped")
        self.assertTrue(
            all("14" not in str(r.ops) for r in self.ledger.receipts.values())
        )

    def test_balance_band_enforced(self):
        ws_a, ws_b = self.ws("A"), self.ws("B")
        ws_a.scoped.add_consent(
            "QX", "A", "shop", "USDx", (1, 2), 2, balance_band=(0, 5),
        )
        ws_b.scoped.add_consent(
            "QX", "B", "shop", "USDx", (1, 2), 2, balance_band=(0, 5),
        )
        prop = ws_a.draft_proposal("QX", [["allow", "shop", "USDx", 1]], 2)
        plan = ws_b.scoped.evaluate(
            prop, [("q", AllowOp("shop", "USDx", 1))], 3
        )
        self.assertTrue(
            any(not c.ok and "余额" in c.detail for c in plan.consent_checks)
        )
        self.assertFalse(plan.approved)

    def test_bounded_alternative_payee_within_band(self):
        ws_a, ws_b = self.ws("A"), self.ws("B")
        for ws, m in ((ws_a, "A"), (ws_b, "B")):
            ws.scoped.add_consent(
                "ALT", m, "repair", "USDx", (5, 10), 2,
                alternatives=(("backup", "USDx"),),
            )
        ws_a.scoped.import_consent(ws_b.scoped.consents["ALT"][0].record())
        prop = ws_a.draft_proposal("ALT", [["allow", "repair", "USDx", 8]], 2)
        ok_plan = ws_a.scoped.evaluate(
            prop, [("a1", AllowOp("backup", "USDx", 7))], 3
        )
        self.assertTrue(ok_plan.approved)
        over_plan = ws_a.scoped.evaluate(
            prop, [("a2", AllowOp("backup", "USDx", 11))], 3
        )
        self.assertTrue(over_plan.returned)
        self.assertFalse(over_plan.executable)

    def test_membership_rechecked_under_current_policy(self):
        ws_c, ws_a = self.ws("C"), self.ws("A")
        ws_c.scoped.add_consent("V", "C", "p", "USDx", (1, 2), 2)
        ws_a.scoped.add_consent("V", "A", "p", "USDx", (1, 2), 2)
        ws_a.scoped.import_consent(ws_c.scoped.consents["V"][0].record())
        while self.ledger.height < 6:
            self.ledger.tick()
        prop = ws_a.draft_proposal("V", [["allow", "p", "USDx", 1]], 2)
        plan = ws_a.scoped.evaluate(
            prop, [("x", AllowOp("p", "USDx", 1))], 6
        )
        c_check = next(c for c in plan.consent_checks if c.member == "C")
        self.assertFalse(c_check.ok)
        self.assertIn("隔离", c_check.detail)


class TestSupplier(BaseCase):
    def _portal(self, cap):
        self.ledger.apply_batch(
            "AUTH", [AllowOp("repair", "USDx", cap)], "v1", "sealed"
        )
        portal = SupplierPortal("repair", self.ledger)
        portal.load_invoices(FX / "supplier" / "invoices.csv")
        portal.load_credit(FX / "supplier" / "credit.json")
        return portal

    def test_requires_onchain_authorization(self):
        portal = SupplierPortal("repair", self.ledger)
        portal.load_invoices(FX / "supplier" / "invoices.csv")
        # 链上还没授权：draw 不抛账，只产生一条被拒记录（链上无事件）
        attempt = portal.draw("I1", 1, "X")
        self.assertFalse(attempt.ok)
        self.assertIn("授权", attempt.note)
        self.assertEqual(self.ledger.log, [])

    def test_draw_gates_and_reconciliation(self):
        portal = self._portal(12)
        self.assertEqual(portal.net_payable("I1"), 4)
        self.assertEqual(portal.net_payable("I2"), 3)
        self.assertEqual(portal.total_net_payable("USDx"), 7)
        self.assertFalse(portal.draw("I1", 5, "big").ok)
        self.assertTrue(portal.draw("I1", 3, "p1").ok)
        self.assertTrue(portal.draw("I1", 1, "p2").ok)
        self.assertTrue(portal.draw("I2", 3, "p3").ok)
        self.assertFalse(portal.draw("I2", 3, "p4").ok)
        rec = portal.reconciliation("USDx")
        self.assertEqual(rec["total_cash_received"], 7)
        self.assertEqual(rec["outstanding"], 0)

    def test_chain_cap_blocks_overdraw(self):
        portal = self._portal(5)
        portal.draw("I1", 3, "p1")
        portal.draw("I1", 1, "p2")
        denied = portal.draw("I2", 3, "p3")
        self.assertFalse(denied.ok)
        self.assertIn("剩余授权", denied.note)

    def test_currency_change_rejected_quantity_shrink_accepted(self):
        portal = self._portal(12)
        portal.draw("I1", 3, "p1")
        portal.draw("I1", 1, "p2")
        portal.draw("I2", 3, "p3")
        self.assertFalse(
            portal.review_replacement("I1", "EURx", same_total=4)["accepted"]
        )
        shrink = portal.reduce_received("I2", 1)
        self.assertTrue(shrink["accepted"])
        self.assertEqual(portal.net_payable("I2"), 0)
        self.assertEqual(
            portal.reconciliation("USDx")["total_cash_received"], 7
        )
        self.assertEqual(self.ledger.allowance("repair", "USDx"), 12)

    def test_revoke_sets_cap_to_drawn(self):
        portal = self._portal(12)
        portal.draw("I1", 3, "p1")
        self.ledger.apply_batch(
            "REV", [RevokeOp("repair", "USDx")], "v1", "sealed"
        )
        self.assertEqual(self.ledger.allowance("repair", "USDx"), 3)
        self.assertEqual(self.ledger.remaining_allowance("repair", "USDx"), 0)


class TestReplay(BaseCase):
    def test_balance_replay_matches_live_ledger(self):
        self.ledger.apply_batch(
            "B1", [PayOp("ship", "USDx", 2)], "v1", "sealed"
        )
        self.ledger.apply_batch(
            "AUTH", [AllowOp("repair", "USDx", 5)], "v1", "sealed"
        )
        self.ledger.supplier_pull("repair", "USDx", 3, "pull-1")
        timeline = replay_member_balances(self.book.funds, self.ledger.log)
        self.assertEqual(
            timeline[-1]["state_hash"], self.ledger.state_hash()
        )
        self.assertEqual(timeline[-1]["balances"]["USDx"], 15)

    def test_final_verdict_distinguishes_two_op_sets(self):
        other = Ledger(dict(self.book.funds))
        self.ledger.apply_batch(
            "S", [AllowOp("repair", "USDx", 12), PayOp("ship", "USDx", 2)],
            "v1", "sealed",
        )
        other.apply_batch(
            "R", [AllowOp("repair", "USDx", 11), PayOp("ship", "USDx", 2)],
            "v1", "scoped",
        )
        verdict = final_verdict(
            {"sealed": self.ledger, "scoped": other},
            {"sealed": None, "scoped": None}, {},
        )
        sealed_ops = verdict["batches"]["sealed"]["executed_receipts"][0]["ops"]
        scoped_ops = verdict["batches"]["scoped"]["executed_receipts"][0]["ops"]
        self.assertEqual(sealed_ops[0][3], 12)
        self.assertEqual(scoped_ops[0][3], 11)


if __name__ == "__main__":
    unittest.main()
