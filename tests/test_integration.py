"""End-to-end scenarios mirroring the brief's clauses."""

import unittest

from showmarket.events import EventLog
from showmarket.ledger import Ledger, LedgerError
from showmarket.media import MediaLibrary, NotEntitled, PackageClosed, deliver, make_order
from showmarket.outcomes import UNIVERSE, project, right_id


def build_library():
    lib = MediaLibrary()
    lib.add_segment("title", role="opening")
    lib.add_clip("title", "title_any", "title/general")
    lib.add_segment("open", role="opening", depends_on="title")
    lib.add_clip("open", "open_A1", "opening/a1", project(UNIVERSE, "A", 1))
    lib.add_clip("open", "open_A0", "opening/a0", project(UNIVERSE, "A", 0))
    lib.add_segment("main", role="main", depends_on="open")
    for a, b in UNIVERSE:
        lib.add_clip("main", f"main_A{a}B{b}", f"feature/a{a}b{b}", frozenset({(a, b)}))
    lib.add_segment("finale", role="main", depends_on="open")
    lib.add_clip("finale", "finale_any", "finale/general")
    for a, b in UNIVERSE:
        lib.add_clip("finale", f"finale_A{a}B{b}", f"finale/a{a}b{b}", frozenset({(a, b)}))
    return lib


class TestBriefScenarios(unittest.TestCase):
    def test_split_orders_yield_same_rights(self):
        a = Ledger()
        a.mint("p", 1)
        for p in a.split("p", UNIVERSE, "A"):
            a.split("p", p, "B")
        b = Ledger()
        b.mint("p", 1)
        for p in b.split("p", UNIVERSE, "B"):
            b.split("p", p, "A")
        self.assertEqual(a.holdings("p"), b.holdings("p"))

    def test_seller_keeps_some_shots_buyer_gets_intersection(self):
        lib = build_library()
        L = Ledger()
        L.mint("producer", 1)
        L.split("producer", UNIVERSE, "A")
        L.split("producer", project(UNIVERSE, "A", 1), "B")
        L.transfer("producer", "buyer", frozenset({(1, 1)}), 1)

        seller_atoms = set()
        for right, qty in L.positions("producer").items():
            if qty:
                seller_atoms |= set(right)
        buyer_atoms = {(1, 1)}

        seller_shots = lib.claimable(seller_atoms)
        buyer_shots = lib.claimable(buyer_atoms)
        # seller keeps its own shots and does not get the sold intersection
        self.assertIn("main_A1B0", seller_shots)
        self.assertIn("main_A0B0", seller_shots)
        self.assertNotIn("main_A1B1", seller_shots)
        self.assertIn("main_A1B1", buyer_shots)

    def test_restore_position_then_single_missing_dependency(self):
        lib = build_library()
        L = Ledger()
        L.mint("producer", 1)
        L.split("producer", UNIVERSE, "A")
        L.split("producer", project(UNIVERSE, "A", 1), "B")
        leaf = frozenset({(1, 1)})
        L.transfer("producer", "buyer", leaf, 1)
        # restore by buying back and merging into the A=1 block
        L.transfer("buyer", "producer", leaf, 1)
        L.merge("producer", [frozenset({(1, 0)}), leaf], project(UNIVERSE, "A", 1))
        self.assertEqual(L.balance("producer", project(UNIVERSE, "A", 1)), 1)

        # With only the opening knockout, every dependent drops but the
        # fallback-carrying finale (general clip) is still not playable because
        # it depends on the missing opening.  Demonstrate one dependency missing
        # while a substitutable segment survives elsewhere.
        lib.set_stock("open_A1", False)
        ev = EventLog()
        ev.resolve((1, 1))
        pl = deliver(lib, make_order("o", "x", "finished", UNIVERSE), ev)
        # title still plays; open/main/finale all blocked by the dependency
        self.assertEqual(pl.clip_ids, ["title_any"])

        # Now restore the opening but knock out only the specific main clip:
        # it has no substitute so main is omitted, yet finale (with its general
        # safety clip) still plays once its own specific clip is also out --
        # an already-substitutable segment survives while main drops.
        lib.set_stock("open_A1", True)
        lib.set_stock("main_A1B1", False)
        lib.set_stock("finale_A1B1", False)
        pl2 = deliver(lib, make_order("o", "x", "finished", UNIVERSE), ev)
        self.assertIn("finale_any", pl2.clip_ids)
        self.assertNotIn("main_A1B1", pl2.clip_ids)
        self.assertNotIn("main", [e.segment_id for e in pl2.entries])

    def test_reservation_partial_then_both_modes_play(self):
        lib = build_library()
        ev = EventLog()
        res = make_order("r", "x", "reservation", UNIVERSE)
        fin = make_order("f", "x", "finished", UNIVERSE)
        ev.decide("A", 0)
        early = deliver(lib, res, ev)
        self.assertIn("open_A0", early.clip_ids)
        self.assertNotIn("main_A0B0", early.clip_ids)  # B still open
        with self.assertRaises(PackageClosed):
            deliver(lib, fin, ev)
        ev.resolve((0, 1))
        self.assertEqual(deliver(lib, res, ev).clip_ids, deliver(lib, fin, ev).clip_ids)

    def test_finished_order_must_hold_complete_rights_for_outcome(self):
        lib = build_library()
        ev = EventLog()
        ev.resolve((1, 0))
        # order holds only the A=1,B=1 leaf -> cannot play A1B0
        with self.assertRaises(NotEntitled):
            deliver(lib, make_order("o", "x", "finished", frozenset({(1, 1)})), ev)


if __name__ == "__main__":
    unittest.main()
