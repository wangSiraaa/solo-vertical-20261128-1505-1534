import sys
import unittest
from pathlib import Path

SRC = Path(__file__).resolve().parents[1] / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from exit_registry.exits import build_exit_plan  # noqa: E402
from exit_registry.optimize import optimize_recycling  # noqa: E402
from exit_registry.rack import RackLedger, RemovalRejected, evaluate_constraints  # noqa: E402
from exit_registry.scenarios import (  # noqa: E402
    B_CARD,
    DAY1,
    DAY2,
    FAULT_AT,
    H_CARD,
    NIGHT1,
    NIGHT2,
    build_basic_rack,
    build_classroom_chain,
    build_final_chain,
    build_final_record,
)


class BasicRackTests(unittest.TestCase):
    def test_healthy_shared_spare_allows_b_removal(self) -> None:
        plan = build_exit_plan(build_classroom_chain(5), DAY1, 5)
        record = build_basic_rack()
        opt = optimize_recycling(
            record, plan, NIGHT1, {"AST-B002": 88},
            mandatory_ids=["AST-B002"], candidate_ids=["AST-B002"],
        )
        self.assertEqual(opt.selected_ids, ["AST-B002"])
        report = evaluate_constraints(record, ["AST-B002"])
        self.assertTrue(report.feasible)
        group_g1 = next(c for c in report.checks if c.scope_id == "G1")
        self.assertEqual(group_g1.remaining_healthy, ["AST-H003"])
        branch_br1 = next(c for c in report.checks if c.scope_id == "BR-1")
        self.assertEqual(branch_br1.remaining_healthy, ["AST-H003"])

    def test_afternoon_fault_makes_b_batch_unrealizable(self) -> None:
        plan = build_exit_plan(build_classroom_chain(5), DAY1, 5)
        ledger = RackLedger(build_basic_rack())
        ledger.report_fault("AST-H003", FAULT_AT, "热备 H 故障")

        with self.assertRaises(RemovalRejected) as ctx:
            optimize_recycling(
                ledger.record, plan, NIGHT1, {"AST-B002": 88},
                mandatory_ids=["AST-B002"], candidate_ids=["AST-B002"],
            )
        self.assertIsNotNone(ctx.exception.report)
        self.assertFalse(ctx.exception.report.feasible)
        self.assertIn("G1", ctx.exception.report.violations[0])

    def test_card_query_after_registered_removal(self) -> None:
        plan = build_exit_plan(build_classroom_chain(5), DAY1, 5)
        ledger = RackLedger(build_basic_rack())
        opt = optimize_recycling(
            ledger.record, plan, NIGHT1, {"AST-B002": 88},
            mandatory_ids=["AST-B002"], candidate_ids=["AST-B002"],
        )
        ledger.commit_removal(
            "TEST-B", NIGHT1, "late-confirm", opt.selected_ids,
            f"{DAY1}T22:10:00+08:00", opt.total_price, opt.prices,
        )
        b = ledger.query_card(B_CARD)
        h = ledger.query_card(H_CARD)
        self.assertEqual(b["state"], "removed")
        self.assertEqual(b["duty_status"], "REMOVED")
        self.assertEqual(h["state"], "installed")
        self.assertEqual(h["duty_status"], "ON_DUTY_HEALTHY")


class FinalOptimizationTests(unittest.TestCase):
    def setUp(self) -> None:
        self.plan = build_exit_plan(build_final_chain(), DAY1, 5)
        self.record = build_final_record()
        self.prices = {
            "AST-A001": 120,
            "AST-B002": 120,
            "AST-H003": 200,
            "AST-C004": 150,
            "AST-D005": 0,
            "AST-F006": 0,
            "AST-E007": 500,
        }

    def test_optimal_batch_maximizes_price_and_keeps_shared_h_for_both_groups(self) -> None:
        opt = optimize_recycling(self.record, self.plan, NIGHT2, self.prices)
        self.assertEqual(opt.selected_ids, ["AST-A001", "AST-B002", "AST-C004"])
        self.assertEqual(opt.total_price, 390)
        self.assertEqual(
            [item["node_id"] for item in opt.recycling_order],
            ["AST-C004", "AST-A001", "AST-B002"],
        )

        g1 = next(c for c in opt.report.checks if c.scope_id == "G1")
        g2 = next(c for c in opt.report.checks if c.scope_id == "G2")
        self.assertEqual(g1.remaining_healthy, ["AST-H003"])
        self.assertEqual(g2.remaining_healthy, ["AST-H003"])
        self.assertTrue(opt.report.feasible)

    def test_high_price_sole_spare_e_cannot_be_selected(self) -> None:
        opt = optimize_recycling(self.record, self.plan, NIGHT2, self.prices)
        self.assertNotIn("AST-E007", opt.selected_ids)

        e_only = evaluate_constraints(self.record, ["AST-E007"])
        self.assertFalse(e_only.feasible)
        self.assertTrue(any("G3" in violation for violation in e_only.violations))

    def test_chain_gate_uses_last_effective_day(self) -> None:
        self.assertTrue(self.plan.is_complete_on(self.plan.cases["EXIT-C"], NIGHT2))
        self.assertFalse(self.plan.is_complete_on(self.plan.cases["EXIT-C"], NIGHT1))


if __name__ == "__main__":
    unittest.main()
