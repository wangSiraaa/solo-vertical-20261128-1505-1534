import unittest

from showmarket.events import EventConflict, EventLog
from showmarket.outcomes import ATOMS, UNIVERSE, project


class TestEventLog(unittest.TestCase):
    def test_initial_state(self):
        e = EventLog()
        self.assertEqual(e.possible(), UNIVERSE)
        self.assertFalse(e.settled)
        self.assertIsNone(e.final)

    def test_decide_one_condition(self):
        e = EventLog()
        e.decide("A", 1)
        self.assertEqual(e.decided, {"A": 1})
        self.assertEqual(e.possible(), project(UNIVERSE, "A", 1))

    def test_decide_both_conditions(self):
        e = EventLog()
        e.decide("A", 1)
        e.decide("B", 0)
        self.assertEqual(e.possible(), {(1, 0)})

    def test_conflicting_decide_rejected(self):
        e = EventLog()
        e.decide("A", 1)
        with self.assertRaises(EventConflict):
            e.decide("A", 0)

    def test_resolve_terminal_sets_both(self):
        e = EventLog()
        e.resolve((1, 0))
        self.assertTrue(e.settled)
        self.assertEqual(e.final, (1, 0))
        self.assertEqual(e.decided, {"A": 1, "B": 0})
        self.assertEqual(e.possible(), {(1, 0)})

    def test_resolve_conflicts_with_prior_decision(self):
        e = EventLog()
        e.decide("A", 0)
        with self.assertRaises(EventConflict):
            e.resolve((1, 1))

    def test_resolve_twice_conflicting(self):
        e = EventLog()
        e.resolve((0, 0))
        with self.assertRaises(EventConflict):
            e.resolve((0, 1))

    def test_resolve_same_twice_ok(self):
        e = EventLog()
        e.resolve((0, 0))
        e.resolve((0, 0))  # idempotent
        self.assertEqual(e.final, (0, 0))

    def test_invalid_inputs(self):
        e = EventLog()
        with self.assertRaises(ValueError):
            e.decide("C", 1)
        with self.assertRaises(ValueError):
            e.decide("A", 2)
        with self.assertRaises(ValueError):
            e.resolve((2, 0))

    def test_final_then_bad_decide(self):
        e = EventLog()
        e.resolve((1, 1))
        with self.assertRaises(EventConflict):
            e.decide("A", 0)


if __name__ == "__main__":
    unittest.main()
