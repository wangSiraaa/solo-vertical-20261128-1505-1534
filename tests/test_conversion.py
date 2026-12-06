import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from meal_vouchers.conversion import ConversionWindow
from meal_vouchers.model import (
    ConfirmationError,
    ExchangeConfirmation,
    OldVoucherUsedError,
    UnknownDonationError,
)

CLOCK = "2026-12-02T12:00:00+08:00"


def make_window(**kw):
    return ConversionWindow(new_no_prefix="T", clock=CLOCK, **kw)


def register_basic(win, first_scope="ELDER", second_scope="ALL"):
    win.register_donation_dict({"donation_id": "D-ELDER", "name": "老人捐助", "scope": "ELDER"})
    win.register_donation_dict({"donation_id": "D-ALL", "name": "通用捐助", "scope": "ALL"})
    win.register_donation_dict({"donation_id": "D-CHILD", "name": "儿童捐助", "scope": "CHILDREN"})
    win.register_old_voucher_dict({"old_no": "OLD-1", "holder_id": "H1", "donation_id": "D-ELDER"})
    win.register_old_voucher_dict({"old_no": "OLD-2", "holder_id": "H1", "donation_id": "D-ALL"})
    win.register_old_voucher_dict({"old_no": "OLD-3", "holder_id": "H1", "donation_id": "D-CHILD"})
    return win


class TestConversion(unittest.TestCase):
    def test_two_old_vouchers_from_different_donors_become_two_portion_new_voucher(self):
        win = register_basic(make_window())
        nv = win.convert(ExchangeConfirmation("C1", ("OLD-1", "OLD-2"), "H1", CLOCK))
        self.assertEqual(nv.face_portions, 2)
        self.assertEqual(nv.new_no, "T-0001")
        self.assertEqual([lot.scope for lot in nv.lots], ["ELDER", "ALL"])
        self.assertEqual([lot.source_old_no for lot in nv.lots], ["OLD-1", "OLD-2"])
        self.assertEqual([lot.donation_id for lot in nv.lots], ["D-ELDER", "D-ALL"])
        self.assertEqual(nv.lots[0].lot_id, "T-0001#P1")
        self.assertIn("OLD-1", win.used_old_nos)
        self.assertEqual(len(win.conversions), 1)

    def test_same_holder_mixing_donors_is_allowed(self):
        win = register_basic(make_window())
        nv = win.convert(ExchangeConfirmation("C1", ("OLD-1", "OLD-3"), "H1", CLOCK))
        self.assertEqual({l.scope for l in nv.lots}, {"ELDER", "CHILDREN"})

    def test_cross_holder_pairing_rejected(self):
        win = register_basic(make_window())
        win.register_old_voucher_dict({"old_no": "OLD-9", "holder_id": "H2", "donation_id": "D-ALL"})
        with self.assertRaises(ConfirmationError):
            win.convert(ExchangeConfirmation("C1", ("OLD-1", "OLD-9"), "H1", CLOCK))
        # 失败不得标记旧号已用
        self.assertNotIn("OLD-1", win.used_old_nos)

    def test_used_old_number_cannot_be_reexchanged(self):
        win = register_basic(make_window())
        win.convert(ExchangeConfirmation("C1", ("OLD-1", "OLD-2"), "H1", CLOCK))
        with self.assertRaises(OldVoucherUsedError):
            win.convert(ExchangeConfirmation("C2", ("OLD-1", "OLD-2"), "H1", CLOCK))

    def test_duplicate_confirmation_record_rejected(self):
        win = register_basic(make_window())
        conf = ExchangeConfirmation("C1", ("OLD-1", "OLD-2"), "H1", CLOCK)
        win.convert(conf)
        with self.assertRaises(ConfirmationError):
            win.convert(conf)

    def test_unknown_donation_approval_rejected(self):
        win = make_window()
        win.register_old_voucher_dict({"old_no": "OLD-X", "holder_id": "H1", "donation_id": "D-GHOST"})
        win.register_old_voucher_dict({"old_no": "OLD-Y", "holder_id": "H1", "donation_id": "D-ALL"})
        win.register_donation_dict({"donation_id": "D-ALL", "scope": "ALL"})
        with self.assertRaises(UnknownDonationError):
            win.convert(ExchangeConfirmation("C1", ("OLD-X", "OLD-Y"), "H1", CLOCK))

    def test_pair_size_must_be_two_portions(self):
        win = register_basic(make_window())
        with self.assertRaises(ConfirmationError):
            win.convert(ExchangeConfirmation("C1", ("OLD-1",), "H1", CLOCK))
        win.register_old_voucher_dict({"old_no": "OLD-4", "holder_id": "H1", "donation_id": "D-ALL"})
        with self.assertRaises(ConfirmationError):
            win.convert(ExchangeConfirmation("C2", ("OLD-1", "OLD-2", "OLD-4"), "H1", CLOCK))

    def test_auto_pairing_groups_by_holder_and_leaves_odd_remainder(self):
        win = make_window()
        win.register_donation_dict({"donation_id": "D-ALL", "scope": "ALL"})
        for i in range(3):
            win.register_old_voucher_dict(
                {"old_no": f"O{i}", "holder_id": "H1", "donation_id": "D-ALL"})
        for i in range(2):
            win.register_old_voucher_dict(
                {"old_no": f"P{i}", "holder_id": "H2", "donation_id": "D-ALL"})
        confs = win.auto_pair_confirmations()
        self.assertEqual(len(confs), 2)  # H1 一对 + H2 一对；H1 剩一张
        issued = win.convert_confirmations(confs)
        self.assertEqual(len(issued), 2)
        unused = [v.old_no for v in win.unused_old_vouchers()]
        self.assertEqual(unused, ["O2"])

    def test_holder_view_hides_sources_but_clerk_view_traces(self):
        win = register_basic(make_window())
        nv = win.convert(ExchangeConfirmation("C1", ("OLD-1", "OLD-2"), "H1", CLOCK))
        holder = win.holder_receipt(nv.new_no, {"ELDER": "老人餐", "ALL": "所有会场"})
        blob = str(holder)
        for secret in ("OLD-1", "OLD-2", "D-ELDER", "D-ALL", "捐款编号"):
            self.assertNotIn(secret, blob)
        clerk = win.clerk_trace(nv.new_no)
        chain = clerk["来源链（店员可查）"]
        self.assertEqual([c["来源旧号"] for c in chain], ["OLD-1", "OLD-2"])
        self.assertEqual([c["捐款编号"] for c in chain], ["D-ELDER", "D-ALL"])

    def test_new_donation_id_and_custom_banquet_accepted_as_input(self):
        win = make_window()
        win.register_donation_dict(
            {"donation_id": "D-NEW-999", "name": "新增母婴餐捐助", "scope": "MATERNAL"})
        win.register_old_voucher_dict({"old_no": "N1", "holder_id": "H9", "donation_id": "D-NEW-999"})
        win.register_old_voucher_dict({"old_no": "N2", "holder_id": "H9", "donation_id": "D-NEW-999"})
        nv = win.convert(ExchangeConfirmation("C-NEW", ("N1", "N2"), "H9", CLOCK))
        self.assertTrue(all(lot.scope == "MATERNAL" for lot in nv.lots))

    def test_ledger_persistence_makes_old_numbers_non_reusable_across_runs(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "conv.json")
            win = register_basic(make_window(ledger_path=path))
            win.convert(ExchangeConfirmation("C1", ("OLD-1", "OLD-2"), "H1", CLOCK))
            self.assertTrue(os.path.exists(path))
            reloaded = ConversionWindow.load_ledger(path, clock=CLOCK)
            self.assertIn("OLD-1", reloaded.used_old_nos)
            with self.assertRaises(OldVoucherUsedError):
                reloaded.convert(ExchangeConfirmation("C2", ("OLD-1", "OLD-2"), "H1", CLOCK))
            self.assertEqual(len(reloaded.new_vouchers), 1)


if __name__ == "__main__":
    unittest.main()
