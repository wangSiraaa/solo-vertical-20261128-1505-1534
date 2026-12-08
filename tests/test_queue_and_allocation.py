import sys
import unittest
from pathlib import Path

SRC = Path(__file__).resolve().parents[1] / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from exit_registry.chain import ChainCoord, ChainEvent, ConfirmationChain  # noqa: E402
from exit_registry.exits import (  # noqa: E402
    DuplicateOpenExit,
    InsufficientLockedWeight,
    build_exit_plan,
)
from exit_registry.scenarios import (  # noqa: E402
    DAY1,
    build_classroom_chain,
    build_history_replay_chain,
)


class ChainOrderTests(unittest.TestCase):
    def test_coordinate_tuple_is_the_only_queue_order(self) -> None:
        chain = ConfirmationChain()
        # Inserted in reverse coordinate order on purpose.
        chain.add(
            ChainEvent(
                ChainCoord(1, 103, 0),
                "exit_submitted",
                {"case_id": "B", "validator_id": "B", "node_id": "B", "units": 1},
            )
        )
        chain.add(
            ChainEvent(
                ChainCoord(1, 101, 0),
                "exit_submitted",
                {"case_id": "A", "validator_id": "A", "node_id": "A", "units": 1},
            )
        )

        replayed = chain.replay()
        self.assertEqual([event.payload["case_id"] for event in replayed.exits], ["A", "B"])
        self.assertEqual(
            [event.coord.tuple() for event in replayed.events],
            [(1, 101, 0), (1, 103, 0)],
        )

    def test_duplicate_coordinates_are_rejected(self) -> None:
        chain = ConfirmationChain()
        event = ChainEvent(ChainCoord(1, 1, 0), "quota_set", {"date": DAY1, "quota": 5})
        chain.add(event)
        with self.assertRaises(ValueError):
            chain.add(event)


class AllocationTests(unittest.TestCase):
    def test_quota_five_allocates_a_then_b_on_day_one(self) -> None:
        plan = build_exit_plan(build_classroom_chain(5), DAY1, 5)

        self.assertEqual([day.day for day in plan.days], [DAY1])
        day = plan.days[0]
        self.assertEqual(
            [(item.case_id, item.units) for item in day.allocations],
            [("EXIT-A", 2), ("EXIT-B", 3)],
        )
        self.assertEqual(day.quota_used, 5)
        self.assertEqual(day.quota_remaining, 0)
        self.assertIsNone(day.queue_head_case_id)
        self.assertEqual(day.end_effective_weights, {"A": 0, "B": 0})
        self.assertTrue(plan.is_complete_on(plan.cases["EXIT-B"], f"{DAY1}T22:00:00+08:00"))

    def test_quota_four_makes_b_partial_and_keeps_remainder_at_head(self) -> None:
        chain = build_classroom_chain(confirmed_day1_quota=4, adjust_from=5)
        plan = build_exit_plan(chain, DAY1, 5)

        self.assertEqual([day.day for day in plan.days], [DAY1, "2026-12-03"])
        day1 = plan.days[0]
        self.assertEqual(
            [(item.case_id, item.units) for item in day1.allocations],
            [("EXIT-A", 2), ("EXIT-B", 2)],
        )
        b_day1 = next(item for item in day1.allocations if item.case_id == "EXIT-B")
        self.assertEqual(b_day1.remaining_after, 1)
        self.assertEqual(day1.queue_head_case_id, "EXIT-B")
        self.assertFalse(
            plan.is_complete_on(plan.cases["EXIT-B"], f"{DAY1}T22:00:00+08:00")
        )

        day2 = plan.days[1]
        self.assertEqual(
            [(item.case_id, item.units, item.remaining_after) for item in day2.allocations],
            [("EXIT-B", 1, 0)],
        )
        self.assertTrue(
            plan.is_complete_on(plan.cases["EXIT-B"], "2026-12-03T22:00:00+08:00")
        )

    def test_sandwiched_weight_registration_is_replayed_not_final_snapshot(self) -> None:
        chain = build_history_replay_chain()
        plan = build_exit_plan(chain, DAY1, 5)
        b_case = plan.cases["EXIT-HB"]

        self.assertEqual(b_case.locked_weight, 3)
        self.assertEqual(b_case.requested_units, 3)
        self.assertEqual(plan.days[0].end_effective_weights["B"], 0)
        # The later registration says weight 9, but it must not rewrite the
        # acceptance lock or the first effective day's end weight.
        self.assertEqual(chain.replay().weights["B"], 9)

    def test_duplicate_open_exit_per_validator_is_rejected(self) -> None:
        chain = ConfirmationChain()
        chain.add(ChainEvent(ChainCoord(1, 1, 0), "weight_registered",
                             {"validator_id": "B", "weight": 5}))
        chain.add(ChainEvent(ChainCoord(1, 2, 0), "exit_submitted",
                             {"case_id": "EXIT-B-1", "validator_id": "B", "node_id": "B", "units": 2}))
        chain.add(ChainEvent(ChainCoord(1, 3, 0), "exit_submitted",
                             {"case_id": "EXIT-B-2", "validator_id": "B", "node_id": "B", "units": 1}))
        chain.add(ChainEvent(ChainCoord(1, 4, 0), "quota_set", {"date": DAY1, "quota": 5}))
        with self.assertRaises(DuplicateOpenExit):
            build_exit_plan(chain, DAY1, 5)

    def test_exit_cannot_exceed_locked_active_weight(self) -> None:
        chain = ConfirmationChain()
        chain.add(ChainEvent(ChainCoord(1, 1, 0), "weight_registered",
                             {"validator_id": "B", "weight": 2}))
        chain.add(ChainEvent(ChainCoord(1, 2, 0), "exit_submitted",
                             {"case_id": "EXIT-B", "validator_id": "B", "node_id": "B", "units": 3}))
        chain.add(ChainEvent(ChainCoord(1, 3, 0), "quota_set", {"date": DAY1, "quota": 5}))
        with self.assertRaises(InsufficientLockedWeight):
            build_exit_plan(chain, DAY1, 5)


if __name__ == "__main__":
    unittest.main()
