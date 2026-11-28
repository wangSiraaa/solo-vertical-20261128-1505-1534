import unittest

from showmarket.outcomes import (
    ATOMS,
    UNIVERSE,
    as_atoms,
    is_complete_partition,
    partitions_by_condition,
    project,
    right_id,
)


class TestOutcomeAlgebra(unittest.TestCase):
    def test_universe_is_the_four_atoms(self):
        self.assertEqual(set(ATOMS), {(0, 0), (0, 1), (1, 0), (1, 1)})
        self.assertEqual(UNIVERSE, frozenset(ATOMS))

    def test_project_partitions_universe(self):
        for cond in ("A", "B"):
            halves = partitions_by_condition(UNIVERSE, cond)
            self.assertEqual(len(halves), 2)
            self.assertTrue(is_complete_partition(halves, UNIVERSE))

    def test_projection_commutes(self):
        # A then B and B then A must yield the same singletons.
        a_then_b = set()
        for p in partitions_by_condition(UNIVERSE, "A"):
            a_then_b |= set(partitions_by_condition(p, "B"))
        b_then_a = set()
        for p in partitions_by_condition(UNIVERSE, "B"):
            b_then_a |= set(partitions_by_condition(p, "A"))
        self.assertEqual(a_then_b, b_then_a)
        self.assertEqual(a_then_b, {frozenset({a}) for a in ATOMS})

    def test_right_id_order_independent(self):
        self.assertEqual(
            right_id([(1, 1), (1, 0)]),
            right_id([(1, 0), (1, 1)]),
        )
        self.assertEqual(right_id({(1, 0), (1, 1)}), "A1B0|A1B1")

    def test_right_id_distinguishes_different_sets(self):
        self.assertNotEqual(right_id([(0, 0), (0, 1)]), right_id([(0, 0), (1, 1)]))

    def test_as_atoms_rejects_empty_and_outside(self):
        with self.assertRaises(ValueError):
            as_atoms([])
        with self.assertRaises(ValueError):
            as_atoms([(2, 0)])

    def test_complete_partition_rejects_overlap(self):
        self.assertFalse(
            is_complete_partition(
                [{1, 2}, {2, 3}], {1, 2, 3}
            )
        )

    def test_complete_partition_rejects_undercov_and_overcov(self):
        self.assertFalse(is_complete_partition([{1}], {1, 2}))
        self.assertFalse(is_complete_partition([{1, 2, 3}], {1, 2}))

    def test_complete_partition_accepts_true_split(self):
        self.assertTrue(is_complete_partition([{1, 2}, {3, 4}], {1, 2, 3, 4}))


if __name__ == "__main__":
    unittest.main()
