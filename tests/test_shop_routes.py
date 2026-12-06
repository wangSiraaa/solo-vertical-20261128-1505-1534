import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from meal_vouchers.conversion import ConversionWindow
from meal_vouchers.model import (
    AlreadyClaimedError,
    ExchangeConfirmation,
    NewVoucher,
    PortionLot,
    SeatShortageError,
    VoucherError,
)
from meal_vouchers.shop import CharityShop, SplitDevice

CLOCK = "2026-12-02T12:00:00+08:00"


def make_mixed_voucher(scopes=("ELDER", "ALL"), no="NV-T-0001", holder="H1"):
    lots = [
        PortionLot(lot_id=f"{no}#P{i+1}", seq=i + 1,
                   source_old_no=f"OLD-{i+1}", donation_id=f"D-{sc}", scope=sc)
        for i, sc in enumerate(scopes)
    ]
    return NewVoucher(new_no=no, holder_id=holder, lots=lots,
                      conversion_id="CV-1", issued_at=CLOCK)


def make_shop(banquets=(("ELDER", "老人餐", 2), ("CHILDREN", "儿童餐", 4)),
              devices=None):
    shop = CharityShop(clock=CLOCK)
    for code, name, seats in banquets:
        shop.register_banquet(code, name, seats, custom=(code != "ELDER"))
    for d in devices or []:
        shop.register_device(d)
    return shop


class TestWholeRoute(unittest.TestCase):
    def test_baseline_elder_plus_general_serves_two_at_elder_table(self):
        shop = make_shop(banquets=(("ELDER", "老人餐", 2),))
        nv = make_mixed_voucher(("ELDER", "ALL"))
        shop.register_credential(nv)
        claims = shop.settle_whole(nv.new_no, "ELDER", "T1")
        self.assertEqual(len(claims), 2)
        self.assertEqual(shop.remaining_seats("ELDER"), 0)
        self.assertEqual(nv.state, "consumed")
        self.assertEqual(len(shop.claims), 2)
        # 来源链进入已领取簿
        self.assertEqual({c.source_old_no for c in claims}, {"OLD-1", "OLD-2"})

    def test_whole_settlement_rejects_purpose_mismatch_without_consuming_seats(self):
        shop = make_shop(banquets=(("ELDER", "老人餐", 2), ("CHILDREN", "儿童餐", 4)))
        nv = make_mixed_voucher(("CHILDREN", "ALL"))
        shop.register_credential(nv)
        with self.assertRaises(VoucherError):
            shop.settle_whole(nv.new_no, "ELDER", "T2")
        self.assertEqual(shop.remaining_seats("ELDER"), 2)
        self.assertEqual(len(shop.claims), 0)
        self.assertFalse(any(lot.consumed for lot in nv.lots))

    def test_whole_settlement_rejects_when_seats_short(self):
        shop = make_shop(banquets=(("ELDER", "老人餐", 1),))
        nv = make_mixed_voucher(("ELDER", "ALL"))
        shop.register_credential(nv)
        with self.assertRaises(SeatShortageError):
            shop.settle_whole(nv.new_no, "ELDER", "T3")
        self.assertEqual(shop.remaining_seats("ELDER"), 1)
        self.assertEqual(len(shop.claims), 0)

    def test_same_credential_cannot_be_claimed_twice(self):
        shop = make_shop(banquets=(("ELDER", "老人餐", 5),))
        nv = make_mixed_voucher(("ELDER", "ALL"))
        shop.register_credential(nv)
        shop.settle_whole(nv.new_no, "ELDER", "T4")
        with self.assertRaises(AlreadyClaimedError):
            shop.settle_whole(nv.new_no, "ELDER", "T4-DUP")

    def test_seats_issued_are_not_reusable_by_later_orders(self):
        shop = make_shop(banquets=(("ELDER", "老人餐", 1),))
        nv1 = make_mixed_voucher(("ELDER",), no="NV-ONE")
        # 单份券
        nv1.lots = [PortionLot("NV-ONE#P1", 1, "OLD-1", "D-ELDER", "ELDER")]
        shop.register_credential(nv1)
        shop.settle_whole(nv1.new_no, "ELDER", "T5A")
        self.assertEqual(shop.remaining_seats("ELDER"), 0)
        nv2 = make_mixed_voucher(("ELDER",), no="NV-ONE2")
        nv2.lots = [PortionLot("NV-ONE2#P1", 1, "OLD-3", "D-ELDER", "ELDER")]
        shop.register_credential(nv2)
        with self.assertRaises(SeatShortageError):
            shop.settle_whole(nv2.new_no, "ELDER", "T5B")


class TestSplitRoute(unittest.TestCase):
    def test_split_lots_can_go_to_two_banquets(self):
        shop = make_shop()
        device = SplitDevice("SPLIT-1", "拆券台", 1)
        shop.register_device(device)
        nv = make_mixed_voucher(("CHILDREN", "ELDER"))
        shop.register_credential(nv)
        children = shop.reissue_split(nv.new_no, "SPLIT-1")
        self.assertEqual([c.new_no for c in children],
                         ["NV-T-0001-S1", "NV-T-0001-S2"])
        self.assertEqual(nv.state, "reissued")
        # 换发子券与母券共享 lot_id，来源不变
        c_child = next(c for c in children if c.lots[0].scope == "CHILDREN")
        c_elder = next(c for c in children if c.lots[0].scope == "ELDER")
        shop.settle_whole(c_child.new_no, "CHILDREN", "T-C")
        shop.settle_whole(c_elder.new_no, "ELDER", "T-E")
        self.assertEqual(shop.claimed_summary(), {"CHILDREN": 1, "ELDER": 1})
        self.assertEqual(device.jobs_used, 1)
        # 母券不能再整刷
        with self.assertRaises(VoucherError):
            shop.settle_whole(nv.new_no, "ELDER", "T-PARENT")
        # 已交子券不能重复交
        with self.assertRaises(AlreadyClaimedError):
            shop.settle_whole(c_child.new_no, "CHILDREN", "T-C-DUP")

    def test_restricted_lot_cannot_be_routed_to_other_banquet(self):
        shop = make_shop()
        nv = make_mixed_voucher(("CHILDREN", "ALL"))
        shop.register_credential(nv)
        # P1 儿童受限份试图交到老人宴 -> 拒绝且不扣位
        with self.assertRaises(VoucherError):
            shop.settle_lot(nv.new_no, "NV-T-0001#P1", "ELDER", "T-BAD")
        self.assertEqual(shop.remaining_seats("ELDER"), 2)
        self.assertEqual(len(shop.claims), 0)
        # 通用份可以去儿童宴
        claim = shop.settle_lot(nv.new_no, "NV-T-0001#P2", "CHILDREN", "T-OK")
        self.assertEqual(claim.scope, "ALL")
        self.assertEqual(shop.remaining_seats("CHILDREN"), 3)

    def test_single_split_device_capacity_blocks_second_reissue(self):
        shop = make_shop()
        shop.register_device(SplitDevice("SPLIT-1", "唯一拆券设备", 1))
        nv1 = make_mixed_voucher(("ELDER", "CHILDREN"), no="NV-A")
        nv2 = make_mixed_voucher(("ELDER", "CHILDREN"), no="NV-B")
        shop.register_credential(nv1)
        shop.register_credential(nv2)
        shop.reissue_split(nv1.new_no, "SPLIT-1")
        with self.assertRaises(VoucherError):
            shop.reissue_split(nv2.new_no, "SPLIT-1")
        self.assertEqual(len(shop.reissues), 1)
        self.assertEqual(nv2.state, "issued")

    def test_device_capacity_two_allows_both(self):
        shop = make_shop()
        shop.register_device(SplitDevice("SPLIT-1", "拆券设备", 2))
        nv1 = make_mixed_voucher(("ELDER", "CHILDREN"), no="NV-A")
        nv2 = make_mixed_voucher(("ELDER", "CHILDREN"), no="NV-B")
        shop.register_credential(nv1)
        shop.register_credential(nv2)
        shop.reissue_split(nv1.new_no, "SPLIT-1")
        shop.reissue_split(nv2.new_no, "SPLIT-1")
        self.assertEqual(shop.devices["SPLIT-1"].jobs_used, 2)

    def test_reissue_then_reissue_parent_rejected(self):
        shop = make_shop()
        shop.register_device(SplitDevice("D", "拆券设备", 3))
        nv = make_mixed_voucher()
        shop.register_credential(nv)
        shop.reissue_split(nv.new_no, "D")
        with self.assertRaises(VoucherError):
            shop.reissue_split(nv.new_no, "D")


if __name__ == "__main__":
    unittest.main()
