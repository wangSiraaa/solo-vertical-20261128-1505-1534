import unittest

from fund_drill.allocation import allocate_calls, waterfall
from fund_drill.rational import Q


class AllocationTests(unittest.TestCase):
    def test_canonical_cap_redistribution(self):
        wf = waterfall(14, 0, 0, [
            {"member_id": "A", "balance": 4},
            {"member_id": "B", "balance": 2},
        ])
        self.assertEqual(wf["prepay_layer"]["consumed_total"], 6)
        self.assertEqual(wf["assessment_gap"], 8)
        result = allocate_calls(8, [
            {"member_id": "A", "weight": 1, "cap_remaining": 3},
            {"member_id": "B", "weight": 1, "cap_remaining": 9},
        ])
        orders = {o["member_id"]: o["allocated_amount"] for o in result["orders"]}
        self.assertEqual(orders, {"A": Q(3), "B": Q(5)})
        self.assertEqual(result["unissued_shortfall"], 0)
        self.assertTrue(result["orders"][0]["cap_binding"])
        self.assertFalse(result["orders"][1]["cap_binding"])

    def test_loss_two_less_gives_equal_three(self):
        wf = waterfall(12, 0, 0, [
            {"member_id": "A", "balance": 4},
            {"member_id": "B", "balance": 2},
        ])
        self.assertEqual(wf["assessment_gap"], 6)
        result = allocate_calls(6, [
            {"member_id": "A", "weight": 1, "cap_remaining": 3},
            {"member_id": "B", "weight": 1, "cap_remaining": 9},
        ])
        orders = {o["member_id"]: o["allocated_amount"] for o in result["orders"]}
        self.assertEqual(orders, {"A": Q(3), "B": Q(3)})

    def test_all_caps_hit_leaves_unissued_shortfall_without_next_cycle(self):
        result = allocate_calls(10, [
            {"member_id": "A", "weight": 1, "cap_remaining": 2},
            {"member_id": "B", "weight": 1, "cap_remaining": 2},
        ])
        orders = {o["member_id"]: o["allocated_amount"] for o in result["orders"]}
        self.assertEqual(orders, {"A": Q(2), "B": Q(2)})
        self.assertEqual(result["unissued_shortfall"], 6)

    def test_exact_rational_weight_shares(self):
        result = allocate_calls(1, [
            {"member_id": "A", "weight": 1, "cap_remaining": 100},
            {"member_id": "B", "weight": 2, "cap_remaining": 100},
        ])
        orders = {o["member_id"]: o["allocated_amount"] for o in result["orders"]}
        self.assertEqual(orders["A"], Q("1/3"))
        self.assertEqual(orders["B"], Q("2/3"))

    def test_fractional_cap_uses_exact_redistribution(self):
        result = allocate_calls("10", [
            {"member_id": "A", "weight": 1, "cap_remaining": "1/2"},
            {"member_id": "B", "weight": 1, "cap_remaining": 10},
        ])
        orders = {o["member_id"]: o["allocated_amount"] for o in result["orders"]}
        self.assertEqual(orders["A"], Q("1/2"))
        self.assertEqual(orders["B"], Q("19/2"))
        self.assertEqual(sum(orders.values()), Q(10))

    def test_prepay_consumption_is_proportional_and_deducts_balance(self):
        wf = waterfall(
            "20", 2, 3,
            [{"member_id": "A", "balance": "8"}, {"member_id": "B", "balance": "4"}],
        )
        # Remaining after margin/house = 15; prepaid layer has 12, so all is used.
        self.assertEqual(wf["defaulter_margin"]["applied"], Q(2))
        self.assertEqual(wf["clearing_house_special_fund"]["applied"], Q(3))
        shares = {s["member_id"]: s for s in wf["prepay_layer"]["shares"]}
        self.assertEqual(shares["A"]["consumed"], Q(8))
        self.assertEqual(shares["B"]["consumed"], Q(4))
        self.assertEqual(wf["assessment_gap"], Q(3))


if __name__ == "__main__":
    unittest.main()
