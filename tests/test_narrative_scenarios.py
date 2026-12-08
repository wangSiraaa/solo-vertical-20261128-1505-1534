import sys
import unittest
from pathlib import Path

SRC = Path(__file__).resolve().parents[1] / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from exit_registry.scenarios import (  # noqa: E402
    B_CARD,
    H_CARD,
    run_basic_success,
    run_fault_rejection,
    run_late_concurrency,
    run_protected_concurrency,
    run_quota_four_blocked,
)


class NarrativeScenarioTests(unittest.TestCase):
    def test_both_strategies_complete_b_with_real_healthy_spare(self) -> None:
        for strategy in ("protected", "late"):
            with self.subTest(strategy=strategy):
                result = run_basic_success(strategy)
                self.assertTrue(result["ok"])
                self.assertEqual(result["batch"]["selected_node_ids"], ["AST-B002"])
                cards = {card["card_no"]: card for card in result["cards_after"]}
                self.assertEqual(cards[B_CARD]["state"], "removed")
                self.assertEqual(cards[H_CARD]["duty_status"], "ON_DUTY_HEALTHY")
                checks = {check["scope_id"]: check for check in result["constraint_report"]["checks"]}
                self.assertIn("AST-H003", checks["G1"]["remaining_healthy"])
                self.assertIn("AST-H003", checks["G2"]["remaining_healthy"])
                self.assertTrue(checks["G1"]["ok"])
                self.assertTrue(checks["G2"]["ok"])

    def test_quota_four_blocks_first_night_removal(self) -> None:
        result = run_quota_four_blocked()
        self.assertFalse(result["ok"])
        self.assertEqual(result["b_remaining_after_day1"], 1)
        self.assertEqual(result["b_last_effective_day"], "2026-12-03")
        self.assertFalse(result["complete_on_first_night"])
        self.assertIsNotNone(result["optimization_rejection"])

    def test_actual_fault_causes_recompute_and_return_in_both_routes(self) -> None:
        for strategy in ("protected", "late"):
            with self.subTest(strategy=strategy):
                result = run_fault_rejection(strategy)
                self.assertFalse(result["ok"])
                self.assertFalse(result["outcome"]["ok"])
                cards = {card["card_no"]: card for card in result["cards_after"]}
                self.assertEqual(cards[H_CARD]["duty_status"], "ON_DUTY_FAULT")
                self.assertEqual(cards[B_CARD]["state"], "installed")

    def test_protected_second_batch_waits_then_suspends(self) -> None:
        result = run_protected_concurrency()
        self.assertTrue(result["threaded_wait_observed"])
        self.assertIsNone(result["thread_error"])
        self.assertTrue(result["first_batch"]["ok"])
        self.assertEqual(result["first_batch"]["batch"]["selected_node_ids"], ["AST-B002"])
        self.assertFalse(result["second_batch"]["ok"])
        self.assertIn("挂起", result["second_batch"]["rearrangement"])

        cards = {card["card_no"]: card for card in result["cards_after"]}
        self.assertEqual(cards[B_CARD]["state"], "removed")
        self.assertEqual(cards[H_CARD]["state"], "installed")
        self.assertEqual(cards[H_CARD]["duty_status"], "ON_DUTY_HEALTHY")

        stages = [event["stage"] for event in result["trace"]]
        self.assertIn("second_batch_blocked_by_protection", stages)
        self.assertLess(
            stages.index("second_batch_blocked_by_protection"),
            stages.index("first_batch_actual_commit"),
        )
        self.assertLess(
            stages.index("first_batch_actual_commit"),
            stages.index("second_batch_suspended_after_recompute"),
        )

    def test_late_confirm_allows_second_h_first_and_first_b_suspends(self) -> None:
        result = run_late_concurrency()
        self.assertTrue(result["second_batch"]["ok"])
        self.assertEqual(result["second_batch"]["batch"]["selected_node_ids"], ["AST-H003"])
        self.assertFalse(result["first_batch"]["ok"])
        self.assertIn("挂起", result["first_batch"]["rearrangement"])

        cards = {card["card_no"]: card for card in result["cards_after"]}
        self.assertEqual(cards[H_CARD]["state"], "removed")
        self.assertEqual(cards[B_CARD]["state"], "installed")
        self.assertEqual(cards[B_CARD]["duty_status"], "ON_DUTY_HEALTHY")

        stages = [event["stage"] for event in result["trace"]]
        self.assertLess(
            stages.index("second_batch_committed_first"),
            stages.index("first_batch_recomputed_and_suspended"),
        )


if __name__ == "__main__":
    unittest.main()
