import unittest

from showmarket.ledger import Ledger, LedgerError
from showmarket.outcomes import UNIVERSE, project


def atoms_of(ledger, account):
    out = set()
    for right, qty in ledger.positions(account).items():
        if qty > 0:
            out |= set(right)
    return out


class TestSplit(unittest.TestCase):
    def test_mint_then_split_order_then_merge(self):
        L = Ledger()
        L.mint("p", 1)
        self.assertEqual(L.balance("p", UNIVERSE), 1)
        L.split("p", UNIVERSE, "A")
        L.split("p", project(UNIVERSE, "A", 0), "B")
        L.split("p", project(UNIVERSE, "A", 1), "B")
        self.assertEqual(
            L.holdings("p"),
            {"A0B0": 1, "A0B1": 1, "A1B0": 1, "A1B1": 1},
        )

    def test_split_a_then_b_equals_b_then_a(self):
        L1 = Ledger()
        L1.mint("p", 1)
        for p in L1.split("p", UNIVERSE, "A"):
            L1.split("p", p, "B")

        L2 = Ledger()
        L2.mint("p", 1)
        for p in L2.split("p", UNIVERSE, "B"):
            L2.split("p", p, "A")

        self.assertEqual(L1.holdings("p"), L2.holdings("p"))

    def test_split_rejects_condition_already_fixed(self):
        L = Ledger()
        L.mint("p", 1)
        for p in L.split("p", UNIVERSE, "A"):
            L.split("p", p, "B")
        leaf = frozenset({(1, 0)})
        with self.assertRaises(LedgerError):
            L.split("p", leaf, "B")

    def test_split_requires_balance(self):
        L = Ledger()
        L.mint("p", 1)
        with self.assertRaises(LedgerError):
            L.split("p", frozenset({(1, 0)}), "B")

    def test_split_quantity(self):
        L = Ledger()
        L.mint("p", 3)
        L.split("p", UNIVERSE, "A", qty=2)
        self.assertEqual(L.balance("p", UNIVERSE), 1)
        self.assertEqual(L.balance("p", project(UNIVERSE, "A", 0)), 2)


class TestMerge(unittest.TestCase):
    def test_merge_true_partition_restores_parent(self):
        L = Ledger()
        L.mint("p", 1)
        L.split("p", UNIVERSE, "A")
        L.split("p", project(UNIVERSE, "A", 1), "B")
        L.merge(
            "p",
            [frozenset({(1, 0)}), frozenset({(1, 1)})],
            project(UNIVERSE, "A", 1),
        )
        self.assertEqual(L.balance("p", project(UNIVERSE, "A", 1)), 1)
        self.assertEqual(L.balance("p", frozenset({(1, 0)})), 0)

    def test_merge_rejects_overlapping_parts(self):
        L = Ledger()
        L.mint("p", 1)
        L.split("p", UNIVERSE, "B")
        L.split("p", project(UNIVERSE, "B", 1), "A")
        with self.assertRaises(LedgerError):
            L.merge(
                "p",
                [frozenset({(0, 1), (1, 1)}), frozenset({(1, 1)})],
                project(UNIVERSE, "B", 1),
            )

    def test_merge_rejects_undercov(self):
        L = Ledger()
        L.mint("p", 1)
        L.split("p", UNIVERSE, "B")
        L.split("p", project(UNIVERSE, "B", 1), "A")
        with self.assertRaises(LedgerError):
            L.merge("p", [frozenset({(0, 1)})], project(UNIVERSE, "B", 1))

    def test_merge_rejects_overcov(self):
        L = Ledger()
        L.mint("p", 1)
        L.split("p", UNIVERSE, "A")
        with self.assertRaises(LedgerError):
            L.merge(
                "p",
                [frozenset({(0, 0)}), frozenset({(0, 1)}), frozenset({(1, 0)})],
                project(UNIVERSE, "A", 0),
            )

    def test_merge_requires_balance_of_all_parts(self):
        L = Ledger()
        L.mint("p", 1)
        L.split("p", UNIVERSE, "A")
        L.split("p", project(UNIVERSE, "A", 0), "B")
        # transfer away one part, so the merge can no longer be funded
        L.transfer("p", "e", frozenset({(0, 0)}), 1)
        with self.assertRaises(LedgerError):
            L.merge(
                "p",
                [frozenset({(0, 0)}), frozenset({(0, 1)})],
                project(UNIVERSE, "A", 0),
            )


class TestTransfer(unittest.TestCase):
    def test_partial_transfer_of_one_leaf(self):
        L = Ledger()
        L.mint("p", 2)
        L.split("p", UNIVERSE, "A", qty=1)
        L.split("p", project(UNIVERSE, "A", 1), "B", qty=1)
        intersection = frozenset({(1, 1)})
        self.assertEqual(L.balance("p", intersection), 1)
        L.transfer("p", "e", intersection, 1)
        self.assertEqual(L.balance("p", intersection), 0)
        self.assertEqual(L.balance("e", intersection), 1)

    def test_transfer_unknown_right_fails(self):
        L = Ledger()
        L.mint("p", 1)
        with self.assertRaises(LedgerError):
            L.transfer("p", "e", frozenset({(0, 0)}), 1)

    def test_output_after_transfer_is_subset(self):
        L = Ledger()
        L.mint("p", 1)
        L.split("p", UNIVERSE, "A")
        L.split("p", project(UNIVERSE, "A", 1), "B")
        L.transfer("p", "e", frozenset({(1, 1)}), 1)
        self.assertEqual(atoms_of(L, "p"), {(0, 0), (0, 1), (1, 0)})
        self.assertEqual(atoms_of(L, "e"), {(1, 1)})

    def test_supply_conserved(self):
        L = Ledger()
        L.mint("p", 1)
        L.split("p", UNIVERSE, "A")
        L.transfer("p", "e", project(UNIVERSE, "A", 1), 1)
        # total collateral value is preserved as atom coverage
        self.assertEqual(atoms_of(L, "p") | atoms_of(L, "e"), set(UNIVERSE))


class TestZeroBalances(unittest.TestCase):
    def test_zero_positions_pruned(self):
        L = Ledger()
        L.mint("p", 1)
        L.split("p", UNIVERSE, "A")
        self.assertEqual(L.balance("p", UNIVERSE), 0)
        self.assertNotIn(UNIVERSE, L.positions("p"))

    def test_negative_mint_rejected(self):
        with self.assertRaises(LedgerError):
            Ledger().mint("p", 0)


if __name__ == "__main__":
    unittest.main()
