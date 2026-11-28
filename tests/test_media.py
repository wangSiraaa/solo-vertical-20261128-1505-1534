import unittest

from showmarket.events import EventLog
from showmarket.media import (
    MediaError,
    MediaLibrary,
    NotEntitled,
    PackageClosed,
    deliver,
    make_order,
)
from showmarket.outcomes import ATOMS, UNIVERSE, project


def simple_library():
    """title (always common) -> open (A-variants) -> main (per-atom; credits)."""
    lib = MediaLibrary()
    lib.add_segment("title", role="opening", applies_to=UNIVERSE)
    lib.add_clip("title", "title_any", "title/general")
    lib.add_segment("open", role="opening", applies_to=UNIVERSE, depends_on="title")
    lib.add_clip("open", "open_A1", "opening/a1", project(UNIVERSE, "A", 1))
    lib.add_clip("open", "open_A0", "opening/a0", project(UNIVERSE, "A", 0))
    lib.add_segment("main", role="main", depends_on="open")
    for a, b in ATOMS:
        lib.add_clip("main", f"main_A{a}B{b}", f"feature/a{a}b{b}", frozenset({(a, b)}))
    lib.add_segment("credits", role="credits", depends_on="open")
    lib.add_clip("credits", "credits_any", "credits/general")
    return lib


class TestFinishedPackage(unittest.TestCase):
    def test_closed_before_settlement(self):
        lib = simple_library()
        ev = EventLog()
        ev.decide("A", 1)
        order = make_order("o", "x", "finished", UNIVERSE)
        with self.assertRaises(PackageClosed):
            deliver(lib, order, ev)

    def test_closed_with_no_events(self):
        lib = simple_library()
        order = make_order("o", "x", "finished", UNIVERSE)
        with self.assertRaises(PackageClosed):
            deliver(lib, order, EventLog())

    def test_opens_at_settlement_with_full_rights(self):
        lib = simple_library()
        ev = EventLog()
        ev.resolve((1, 0))
        order = make_order("o", "x", "finished", UNIVERSE)
        pl = deliver(lib, order, ev)
        self.assertTrue(pl.playable)
        self.assertEqual(pl.clip_ids, ["title_any", "open_A1", "main_A1B0", "credits_any"])

    def test_single_atom_order_that_holds_realized_outcome_plays(self):
        lib = simple_library()
        ev = EventLog()
        ev.resolve((1, 1))
        order = make_order("o", "x", "finished", frozenset({(1, 1)}))
        pl = deliver(lib, order, ev)
        self.assertEqual(pl.clip_ids, ["title_any", "open_A1", "main_A1B1", "credits_any"])

    def test_order_not_holding_realized_outcome_refused(self):
        lib = simple_library()
        ev = EventLog()
        ev.resolve((1, 1))
        order = make_order("o", "x", "finished", frozenset({(0, 0)}))
        with self.assertRaises(NotEntitled):
            deliver(lib, order, ev)

    def test_partial_rights_still_play_their_held_outcome(self):
        # An order holding A=1 row can play once A=1,B=1 resolves.
        lib = simple_library()
        ev = EventLog()
        ev.resolve((1, 1))
        order = make_order("o", "x", "finished", project(UNIVERSE, "A", 1))
        pl = deliver(lib, order, ev)
        self.assertEqual(pl.clip_ids, ["title_any", "open_A1", "main_A1B1", "credits_any"])


class TestReservationPackage(unittest.TestCase):
    def test_ships_common_material_before_b(self):
        lib = simple_library()
        ev = EventLog()
        ev.decide("A", 1)
        order = make_order("o", "x", "reservation", UNIVERSE)
        pl = deliver(lib, order, ev)
        # title is common; open_A1 covers A=1; main has no clip covering both
        # B branches; credits general is common.
        self.assertEqual(pl.clip_ids, ["title_any", "open_A1", "credits_any"])
        main_omit = next(o for o in pl.omissions if o.segment_id == "main")
        self.assertIn("no clip", main_omit.reason)

    def test_uncovered_variants_not_shipped(self):
        # Reservation holder owns only A=1,B=1.  Early feed A=1 leaves B open,
        # but the order's remaining coverage is just {(1,1)}, so only the
        # A1B1 variant ships; every other variant stays in the library.
        lib = simple_library()
        ev = EventLog()
        ev.decide("A", 1)
        order = make_order("o", "x", "reservation", frozenset({(1, 1)}))
        pl = deliver(lib, order, ev)
        self.assertEqual(pl.clip_ids, ["title_any", "open_A1", "main_A1B1", "credits_any"])
        for other in ("main_A1B0", "main_A0B0", "main_A0B1", "open_A0"):
            self.assertNotIn(other, pl.clip_ids)

    def test_progressive_then_final(self):
        lib = simple_library()
        ev = EventLog()
        order = make_order("o", "x", "reservation", UNIVERSE)
        # no events: opening (and its dependents) can't be common to all four
        # outcomes, so only the dependency-free title ships.
        pl0 = deliver(lib, order, ev)
        self.assertEqual(pl0.clip_ids, ["title_any"])
        # decide A
        ev.decide("A", 0)
        pl1 = deliver(lib, order, ev)
        self.assertEqual(pl1.clip_ids, ["title_any", "open_A0", "credits_any"])
        # settle
        ev.resolve((0, 1))
        pl2 = deliver(lib, order, ev)
        self.assertEqual(pl2.clip_ids, ["title_any", "open_A0", "main_A0B1", "credits_any"])

    def test_reservation_and_finished_agree_at_settlement(self):
        lib = simple_library()
        ev = EventLog()
        ev.resolve((1, 1))
        fin = deliver(lib, make_order("f", "x", "finished", UNIVERSE), ev)
        res = deliver(lib, make_order("r", "x", "reservation", UNIVERSE), ev)
        self.assertEqual(fin.clip_ids, res.clip_ids)

    def test_reservation_no_remaining_outcome_refused(self):
        lib = simple_library()
        ev = EventLog()
        ev.resolve((1, 1))
        order = make_order("o", "x", "reservation", frozenset({(0, 0)}))
        with self.assertRaises(NotEntitled):
            deliver(lib, order, ev)


class TestMediaFeatures(unittest.TestCase):
    def test_substitution_when_specific_out_of_stock(self):
        lib = MediaLibrary()
        lib.add_segment("open", role="opening")
        lib.add_clip("open", "open_specific", "opening/specific", frozenset({(1, 1)}))
        lib.add_clip("open", "open_general", "opening/general", UNIVERSE)
        lib.set_stock("open_specific", False)
        pl = lib.plan({(1, 1)}, mode="finished")
        entry = pl.entries[0]
        self.assertEqual(entry.clip_id, "open_general")
        self.assertTrue(entry.substituted)

    def test_substitution_prefers_specific_when_stocked(self):
        lib = MediaLibrary()
        lib.add_segment("open", role="opening")
        lib.add_clip("open", "open_general", "opening/general", UNIVERSE)
        lib.add_clip("open", "open_specific", "opening/specific", frozenset({(1, 1)}))
        pl = lib.plan({(1, 1)}, mode="finished")
        entry = pl.entries[0]
        self.assertEqual(entry.clip_id, "open_specific")
        self.assertFalse(entry.substituted)

    def test_dependency_cascade(self):
        lib = simple_library()
        lib.set_stock("open_A1", False)
        pl = lib.plan({(1, 1)}, mode="finished")
        # open itself may substitute? no general clip -> omitted, and main too
        self.assertNotIn("main", [e.segment_id for e in pl.entries])
        self.assertNotIn("open", [e.segment_id for e in pl.entries])
        main_omit = next(o for o in pl.omissions if o.segment_id == "main")
        self.assertIn("dependency", main_omit.reason)

    def test_live_stock_only_present_for_stock_atoms(self):
        lib = MediaLibrary()
        lib.add_segment("open", role="opening")
        lib.add_clip(
            "open",
            "open_live",
            "opening/live",
            UNIVERSE,
            stock_atoms=project(UNIVERSE, "A", 1),
        )
        # A=1: playable
        pl1 = lib.plan({(1, 0)}, mode="finished")
        self.assertEqual(pl1.clip_ids, ["open_live"])
        # A=0: not stocked, nothing else -> omitted
        pl0 = lib.plan({(0, 0)}, mode="finished")
        self.assertEqual(pl0.clip_ids, [])
        self.assertFalse(pl0.playable)

    def test_unknown_segment_or_clip(self):
        with self.assertRaises(MediaError):
            MediaLibrary().add_clip("nope", "c", "x")
        lib = simple_library()
        with self.assertRaises(MediaError):
            lib.set_stock("nope", False)
        with self.assertRaises(MediaError):
            lib.add_segment("dup", role="main")
            lib.add_segment("dup", role="main")

    def test_dependency_unknown(self):
        lib = MediaLibrary()
        with self.assertRaises(MediaError):
            lib.add_segment("m", role="main", depends_on="missing")

    def test_segment_not_applicable_omitted(self):
        lib = MediaLibrary()
        lib.add_segment("only_a0", role="main", applies_to=project(UNIVERSE, "A", 0))
        lib.add_clip("only_a0", "c", "x", project(UNIVERSE, "A", 0))
        pl = lib.plan({(0, 1)}, mode="finished")
        self.assertEqual(pl.clip_ids, ["c"])
        pl2 = lib.plan({(1, 1)}, mode="finished")
        self.assertEqual(pl2.clip_ids, [])
        omit = pl2.omissions[0]
        self.assertIn("not part of the show", omit.reason)

    def test_claimable_union(self):
        lib = simple_library()
        # holder of A=0 row can claim title, open_A0, both B mains and credits
        claims = lib.claimable(project(UNIVERSE, "A", 0))
        self.assertEqual(
            claims,
            {"title_any", "open_A0", "main_A0B0", "main_A0B1", "credits_any"},
        )

    def test_plan_empty_coverage_rejected(self):
        with self.assertRaises(MediaError):
            simple_library().plan(set(), mode="finished")

    def test_bad_order_mode(self):
        with self.assertRaises(Exception):
            make_order("o", "x", "bogus", UNIVERSE)

    def test_order_empty_position_rejected(self):
        with self.assertRaises(Exception):
            make_order("o", "x", "finished", set())


if __name__ == "__main__":
    unittest.main()
