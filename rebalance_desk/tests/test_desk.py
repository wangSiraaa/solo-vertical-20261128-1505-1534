"""Behavioral tests for the local rebalancing desk."""

from __future__ import annotations

import unittest
from decimal import Decimal

from rebalance_desk.scenarios import (
    ALPHA_PORTFOLIO,
    BOUNDARY_PORTFOLIO,
    run_alpha_main,
    run_boundary_jitter,
    run_cashflow_separation_demo,
    run_target_depth_experiments,
)


class DeskScenarioTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.alpha, cls.alpha_ctx = run_alpha_main()
        cls.flow = run_cashflow_separation_demo()
        cls.experiments, _ = run_target_depth_experiments()
        cls.boundary, cls.boundary_ctx = run_boundary_jitter()

    def test_alpha_tiny_breach_is_not_automatically_traded(self) -> None:
        ticks = {tick["tick"]: tick for tick in self.alpha["ticks"]}
        t1 = ticks["T1"]
        self.assertTrue(
            any(d["line_id"] == "LINE_NT_LONG" and d["breached"] for d in t1["snapshot"]["deviations"])
        )
        self.assertEqual(t1["decision"]["action"], "NO_FEASIBLE_TRADE")
        self.assertEqual(t1["decision"]["execution"], None)
        self.assertEqual(self.alpha["fills"], self.alpha["fills"])  # sanity

    def test_alpha_t2_executes_sell_then_buy_two_real_fills(self) -> None:
        fills = self.alpha["fills"]
        self.assertEqual(len(fills), 2)
        self.assertEqual([f["side"] for f in fills], ["SELL", "BUY"])
        self.assertEqual([f["instrument_id"] for f in fills], ["NT_LONG", "NT_SHORT"])
        self.assertEqual([f["lots"] for f in fills], [1, 1])
        self.assertEqual(self.alpha["closing_positions_units"]["NT_LONG"], 1900)
        self.assertEqual(self.alpha["closing_positions_units"]["NT_SHORT"], 2100)
        self.assertEqual(self.alpha["closing_cash"], "100790.00")
        self.assertEqual(self.alpha["session_turnover_used"], "20000.00")
        alpha_timeline = self.alpha["breach_timeline"]
        self.assertEqual(
            alpha_timeline["outside_snapshot_ids"], ["S-ALPHA-T1", "S-ALPHA-T2"]
        )
        self.assertEqual(alpha_timeline["reentry_snapshot"], "S-ALPHA-T3")
        self.assertEqual(alpha_timeline["market_deviation_duration_minutes"], 10.0)
        self.assertEqual(alpha_timeline["duration_after_first_real_fill_minutes"], 5.0)
        t3 = {tick["tick"]: tick for tick in self.alpha["ticks"]}["T3"]
        nt_long = next(d for d in t3["snapshot"]["deviations"] if d["line_id"] == "LINE_NT_LONG")
        nt_short = next(d for d in t3["snapshot"]["deviations"] if d["line_id"] == "LINE_NT_SHORT")
        self.assertFalse(nt_long["breached"])
        self.assertFalse(nt_short["breached"])

    def test_old_snapshots_keep_exact_target_version_and_time(self) -> None:
        audit = self.alpha["target_version_audit"]
        self.assertEqual(audit["old_snapshot_t1"]["target_version_used"], "RT-ALPHA-V1")
        self.assertEqual(audit["old_snapshot_t2"]["target_version_used"], "RT-ALPHA-V1")
        self.assertEqual(audit["later_snapshot_t4"]["target_version_used"], "RT-ALPHA-V2-ONE-LINE-EDIT")
        self.assertEqual(audit["old_snapshot_t1"]["nt_long_target_weight"], "0.20")
        self.assertEqual(audit["later_snapshot_t4"]["nt_long_target_weight"], "0.25")
        old = self.alpha_ctx["store"].get("S-ALPHA-T1")
        self.assertEqual(old.target.version, "RT-ALPHA-V1")
        self.assertIsNotNone(old.taken_at)
        self.assertIsNotNone(old.data_as_of)

    def test_cash_flows_and_position_additions_are_not_pnl(self) -> None:
        flow = self.flow
        self.assertEqual(flow["external_cash_flow"], "80000.00")
        self.assertEqual(flow["external_position_value"], "99000.00")
        self.assertEqual(flow["market_price_pnl"], "10500.00")
        self.assertEqual(flow["reconciliation_residual"], "0.00")
        expected_change = (
            Decimal(flow["market_price_pnl"])
            + Decimal(flow["external_cash_flow"])
            + Decimal(flow["external_position_value"])
            - Decimal(flow["transaction_drag"])
        )
        self.assertEqual(Decimal(flow["nav_change"]), expected_change)

    def test_target_edit_flips_leg_and_depth_creates_residual(self) -> None:
        branches = self.experiments["branches"]
        base = branches["A_base_v1_full_depth"]
        changed = branches["B_target_v2_one_line_changed"]
        depth = branches["C_restore_v1_reduce_nt_long_bid_depth_to_zero"]

        base_legs = [(l["instrument_id"], l["side"]) for l in base["decision"]["plan"]["legs"]]
        changed_legs = [(l["instrument_id"], l["side"]) for l in changed["decision"]["plan"]["legs"]]
        self.assertIn(("NT_LONG", "SELL"), base_legs)
        self.assertIn(("NT_LONG", "BUY"), changed_legs)
        self.assertEqual(changed["target_version"], "RT-ALPHA-V2-ONE-LINE-EDIT")

        depth_fills = depth["fills"]
        self.assertEqual([f["instrument_id"] for f in depth_fills], ["NT_SHORT"])
        self.assertEqual(depth["closing_positions_units"]["NT_LONG"], 2000)
        residual_long = next(
            d for d in depth["closing_deviations"] if d["line_id"] == "LINE_NT_LONG"
        )
        self.assertTrue(residual_long["breached"])
        self.assertAlmostEqual(float(residual_long["deviation"]), 0.008, delta=0.0001)
        self.assertEqual(depth["turnover_used"], "9603.00")

    def test_boundary_trigger_state_machine_duration_and_quota(self) -> None:
        boundary = self.boundary
        self.assertEqual(len(boundary["real_fills"]), 1)
        fill = boundary["real_fills"][0]
        self.assertEqual((fill["instrument_id"], fill["side"], fill["lots"]), ("CI_BOUND", "BUY", 1))
        self.assertEqual(fill["gross"], "9704.00")
        self.assertEqual(boundary["session_turnover_used"], "9704.00")
        self.assertEqual(boundary["session_turnover_cap"], "10000.00")
        self.assertEqual(boundary["session_turnover_remaining"], "296.00")

        states = [(ep["line_id"], ep["first_direction"], ep["state"]) for ep in boundary["episodes"]]
        self.assertIn(("LINE_CI_BOUND", "SELL", "SUPERSEDED"), states)
        self.assertIn(("LINE_CI_BOUND", "BUY", "CLOSED_IN_BAND"), states)
        timeline = boundary["breach_timeline"]
        self.assertEqual(timeline["outside_snapshot_ids"], ["S-BOUND-T1", "S-BOUND-T2"])
        self.assertEqual(timeline["reentry_snapshot"], "S-BOUND-T3")
        self.assertEqual(timeline["market_deviation_duration_minutes"], 10.0)
        self.assertEqual(timeline["duration_after_real_fill_minutes"], 5.0)
        self.assertEqual(
            boundary["closing_positions_units"],
            {
                "CI_BOUND": 5100,
                "CI_ANCHOR": 1500,
                "NT_BOUND": 2500,
                "NT_ANCHOR": 500,
            },
        )
        self.assertEqual(boundary["closing_cash"], "40294.06")

    def test_portfolio_ids_are_distinct(self) -> None:
        self.assertEqual(self.alpha["portfolio_id"], ALPHA_PORTFOLIO)
        self.assertEqual(self.boundary["portfolio_id"], BOUNDARY_PORTFOLIO)


if __name__ == "__main__":
    unittest.main(verbosity=2)
