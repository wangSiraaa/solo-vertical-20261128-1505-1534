"""Two lawful voucher portions can both be served, regardless of intake order."""

from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from meal_vouchers import CharityShop, ConversionWindow, ExchangeConfirmation
from meal_vouchers.engine import run_split_batch


CLOCK = "2026-12-02T20:00:00+08:00"
ELDER = "ELDER"
COMMUNITY = "NEIGHBORHOOD_NEW"


class TableOrderRegression(unittest.TestCase):
    def assert_real_serving(self, order):
        window = ConversionWindow(clock=CLOCK)
        shop = CharityShop(clock=CLOCK)
        for donation, scope, old_no in (
            ("OLDER-DONATION", ELDER, "OLDER-MEAL"),
            ("OPEN-DONATION", "ALL", "OPEN-MEAL"),
        ):
            window.register_donation_dict({"donation_id": donation, "scope": scope})
            window.register_old_voucher_dict(
                {"old_no": old_no, "holder_id": "HOLDER", "donation_id": donation}
            )
        shop.register_banquet(ELDER, "Older guests", 1)
        shop.register_banquet(COMMUNITY, "Neighborhood guests", 1)
        issued = window.convert(ExchangeConfirmation("CONFIRM", order, "HOLDER"))
        result, = run_split_batch(shop, [issued])
        self.assertEqual(
            {(claim.source_old_no, claim.banquet_code) for claim in result.claims},
            {("OLDER-MEAL", ELDER), ("OPEN-MEAL", COMMUNITY)},
            "D2: intake order must not prevent two lawful portions from being served",
        )
        self.assertEqual(shop.seats_remaining, {ELDER: 0, COMMUNITY: 0})

    def test_restricted_then_general_is_an_ordinary_serving(self):
        self.assert_real_serving(("OLDER-MEAL", "OPEN-MEAL"))

    def test_general_then_restricted_serves_the_same_two_portions(self):
        self.assert_real_serving(("OPEN-MEAL", "OLDER-MEAL"))


if __name__ == "__main__":
    unittest.main(verbosity=2)
