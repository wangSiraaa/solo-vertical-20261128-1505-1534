"""Tests for the rollover replay engine.

Run with:  python3 -m unittest discover -s tests -v
"""

from __future__ import annotations

import unittest
from datetime import date
from decimal import Decimal

from replay import mtm, scenario as S, session
from replay.dual import run_dual_roll
from replay.execution import ExecutionConstraints, execute, walk_book
from replay.model import BookLevel, OrderBook, Side
from replay.published import PublishedData
from replay.series import Researcher, continuous_series

D = Decimal


class TestPublishedPointInTime(unittest.TestCase):
    def setUp(self):
        self.data = S.build_data(include_correction=True)

    def test_far_settlement_absent_on_roll_start(self):
        # 11-23: the far month has no settlement published -> no common quote.
        self.assertIsNone(self.data.value_on(S.FAR, "settlement", S.ROLL_START, S.ROLL_START))
        self.assertFalse(self.data.have_common_quote(S.NEAR, S.FAR, "settlement", S.ROLL_START, S.ROLL_START))

    def test_correction_invisible_before_publication(self):
        # Correction to 11-26 (419.0) is published 11-27.
        as_of_26 = S.EXEC_DAY
        as_of_27 = S.NEXT_DAY
        self.assertEqual(
            self.data.value_on(S.FAR, "settlement", S.CORRECTION_EFFECTIVE, as_of_26),
            D("425.0"),
        )
        self.assertEqual(
            self.data.value_on(S.FAR, "settlement", S.CORRECTION_EFFECTIVE, as_of_27),
            D("419.0"),
        )

    def test_no_correction_store_freezes_first_print(self):
        data = S.build_data(include_correction=False)
        self.assertEqual(
            data.value_on(S.FAR, "settlement", S.CORRECTION_EFFECTIVE, S.NEXT_DAY),
            D("425.0"),
        )

    def test_versions_present(self):
        versions = self.data.all_versions(S.FAR, "settlement", S.CORRECTION_EFFECTIVE)
        self.assertEqual(len(versions), 2)
        self.assertEqual({v.version for v in versions}, {1, 2})


class TestContinuousSeriesPathA(unittest.TestCase):
    def setUp(self):
        self.data = S.build_data(include_correction=True)
        self.researcher = Researcher(
            S.NEAR, S.FAR, roll_start=S.ROLL_START, threshold=S.THRESHOLD,
            window_start=S.WINDOW_START, requested_contracts=S.REQUESTED_CONTRACTS,
        )

    def test_delayed_relabel_when_no_common_quote(self):
        pts, delayed, roll_date = continuous_series(
            self.data, S.NEAR, S.FAR, S.SPLICE_DAY, S.ROLL_START, S.WINDOW_START
        )
        # The relabel was delayed on 11-23 (no common quote) and completed on
        # the first day both months quote, 11-24.
        self.assertEqual(roll_date, S.SPLICE_DAY)
        self.assertIn(S.ROLL_START, delayed)
        d23 = [p for p in pts if p.effective_date == S.ROLL_START][0]
        self.assertEqual(d23.primary, S.NEAR)
        self.assertFalse(d23.rolled)
        self.assertIn("delayed", d23.note)

    def test_splice_does_not_jump_level(self):
        pts, _, roll_date = continuous_series(
            self.data, S.NEAR, S.FAR, S.TRIGGER_DAY, S.ROLL_START, S.WINDOW_START
        )
        self.assertEqual(roll_date, S.SPLICE_DAY)
        d23 = [p for p in pts if p.effective_date == S.ROLL_START][0]
        d24 = [p for p in pts if p.effective_date == S.SPLICE_DAY][0]
        self.assertEqual(d24.primary, S.FAR)
        self.assertTrue(d24.rolled)
        # No level jump across the splice.
        self.assertEqual(d23.value, d24.value)

    def test_overnight_jump_is_twelve_points(self):
        pts, _, _ = continuous_series(
            self.data, S.NEAR, S.FAR, S.TRIGGER_DAY, S.ROLL_START, S.WINDOW_START
        )
        d24 = [p for p in pts if p.effective_date == S.SPLICE_DAY][0]
        d25 = [p for p in pts if p.effective_date == S.TRIGGER_DAY][0]
        self.assertEqual(d25.value - d24.value, D("12"))

    def test_decision_hits_and_names_far_month(self):
        dec = self.researcher.decide(self.data, S.TRIGGER_DAY)
        self.assertTrue(dec.hit)
        self.assertTrue(dec.rolled)
        self.assertEqual(dec.month, S.FAR)              # far month, not near
        self.assertEqual(dec.change_points, S.THRESHOLD)  # exactly 12
        # The pinned observation is the far month's 11-25 settlement, version 1.
        self.assertEqual(dec.observation.contract, S.FAR)
        self.assertEqual(dec.observation.effective_date, S.TRIGGER_DAY)
        self.assertEqual(dec.observation.version, 1)

    def test_no_hit_before_jump(self):
        dec = self.researcher.decide(self.data, S.SPLICE_DAY)
        self.assertFalse(dec.hit)

    def test_order_pins_month_and_version(self):
        dec = self.researcher.decide(self.data, S.TRIGGER_DAY)
        order = self.researcher.make_order(dec, order_id="X")
        self.assertEqual(order.month, S.FAR)
        self.assertEqual(order.observation_version, 1)
        self.assertEqual(order.leg.observation.value, D("423.0"))
        self.assertEqual(order.side, Side.BUY)


class TestExecution(unittest.TestCase):
    def setUp(self):
        self.data = S.build_data()
        self.books = S.build_books()
        self.cons = ExecutionConstraints(S.CONTRACT_SIZE, S.MIN_LOT, S.LOT_STEP)
        r = Researcher(S.NEAR, S.FAR, roll_start=S.ROLL_START, threshold=S.THRESHOLD,
                       window_start=S.WINDOW_START, requested_contracts=S.REQUESTED_CONTRACTS)
        self.order = r.make_order(r.decide(self.data, S.TRIGGER_DAY), order_id="ORD")

    def test_whole_lot_clamp(self):
        tradable, dropped = self.cons.clamp_to_lots(27)
        self.assertEqual((tradable, dropped), (25, 2))

    def test_below_min_lot_trades_zero(self):
        self.assertEqual(self.cons.clamp_to_lots(3), (0, 3))

    def test_full_book_fills_25_and_flags_lot_residual(self):
        rep = execute(self.order, self.cons, self.books[(S.FAR, S.EXEC_DAY)],
                      self.data.expiry(S.FAR), S.EXEC_DAY,
                      opening=True, limit_price=S.PRICE_LIMIT)
        self.assertEqual(rep.filled_contracts, 25)
        self.assertEqual(rep.vwap, D("425.0"))
        self.assertEqual(rep.lot_residual, 2)
        self.assertEqual(rep.liquidity_residual, 0)
        self.assertEqual(rep.residual_contracts, 2)
        self.assertEqual(rep.residual_notional, D("425.0") * 2 * S.CONTRACT_SIZE)

    def test_reduced_book_creates_liquidity_residual(self):
        rep = execute(self.order, self.cons, S.reduced_far_book(1),
                      self.data.expiry(S.FAR), S.EXEC_DAY,
                      opening=True, limit_price=S.PRICE_LIMIT)
        self.assertEqual(rep.filled_contracts, 24)
        self.assertEqual(rep.lot_residual, 2)
        self.assertEqual(rep.liquidity_residual, 1)
        self.assertEqual(rep.residual_contracts, 3)
        # Deeper 426.0 level is unreachable within the 425.0 limit.
        self.assertEqual(rep.vwap, D("425.0"))

    def test_price_limit_blocks_deeper_level(self):
        # Order for 30 would need the 426.0 level; limit 425 stops at 425.
        details, filled, vwap = walk_book(
            OrderBook(S.FAR, S.EXEC_DAY,
                      asks=[BookLevel(D("425.0"), 25), BookLevel(D("426.0"), 10)]),
            Side.BUY, 30, limit_price=D("425.0"),
        )
        self.assertEqual(filled, 25)
        self.assertEqual(vwap, D("425.0"))

    def test_expiry_rejects_opening_on_cutoff(self):
        r = Researcher(S.NEAR, S.FAR, roll_start=S.ROLL_START, threshold=S.THRESHOLD,
                       window_start=S.WINDOW_START, requested_contracts=S.REQUESTED_CONTRACTS)
        dec = r.decide(self.data, S.TRIGGER_DAY)
        # Force an order on the near month and try to open on the cutoff day.
        order = r.make_order(dec, order_id="Y", side=Side.BUY)
        near_book = OrderBook(S.NEAR, S.NEXT_DAY, asks=[BookLevel(D("418.0"), 50)])
        rep = execute(
            type(order)(**{**order.__dict__, "leg": type(order.leg)(month=S.NEAR, observation=order.leg.observation)}),
            self.cons, near_book, self.data.expiry(S.NEAR), S.NEXT_DAY, opening=True,
        )
        self.assertEqual(rep.status.value, "REJECTED")
        self.assertIn("close cutoff", rep.reason)

    def test_book_contract_mismatch_rejected(self):
        rep = execute(self.order, self.cons, self.books[(S.NEAR, S.EXEC_DAY)],
                      None, S.EXEC_DAY)
        self.assertEqual(rep.status.value, "REJECTED")

    def test_closing_allowed_past_cutoff(self):
        # Opening the near on/after its cutoff is blocked, but closing is not.
        near_book = OrderBook(S.NEAR, S.NEXT_DAY,
                              bids=[BookLevel(D("417.5"), 50)],
                              asks=[BookLevel(D("418.0"), 50)])
        r = Researcher(S.NEAR, S.FAR, roll_start=S.ROLL_START, threshold=S.THRESHOLD,
                       window_start=S.WINDOW_START, requested_contracts=20)
        dec = r.decide(self.data, S.TRIGGER_DAY)
        from replay.model import ConditionalOrder, OrderLeg
        sell = ConditionalOrder(
            order_id="CLOSE", side=Side.SELL,
            leg=OrderLeg(month=S.NEAR, observation=dec.observation),
            requested_contracts=20, created_as_of=S.NEXT_DAY,
            threshold=dec.threshold, change_points=dec.change_points,
            reference_value=dec.reference.value, continuous_value=dec.latest.value,
        )
        rep = execute(sell, self.cons, near_book, self.data.expiry(S.NEAR),
                      S.NEXT_DAY, opening=False)
        self.assertEqual(rep.status.value, "FILLED")
        self.assertEqual(rep.filled_contracts, 20)

    def test_unfilled_when_book_empty(self):
        empty = OrderBook(S.FAR, S.EXEC_DAY)
        rep = execute(self.order, self.cons, empty, self.data.expiry(S.FAR),
                      S.EXEC_DAY, opening=True, limit_price=S.PRICE_LIMIT)
        self.assertEqual(rep.status.value, "UNFILLED")
        self.assertEqual(rep.filled_contracts, 0)
        self.assertEqual(rep.liquidity_residual, 25)
        self.assertEqual(rep.residual_contracts, 27)
        self.assertIsNone(rep.fill)


class TestMTMAndCorrection(unittest.TestCase):
    def setUp(self):
        self.data_c = S.build_data(include_correction=True)
        self.data_s = S.build_data(include_correction=False)
        self.books = S.build_books()
        self.pos = mtm.Position(S.FAR, 25, D("425.0"))

    def test_stale_next_day_vm(self):
        prior = mtm.mark_for(self.data_s, S.FAR, S.EXEC_DAY, S.NEXT_DAY)
        rep = mtm.mark_to_market(self.data_s, [self.pos], S.NEXT_DAY, S.CONTRACT_SIZE,
                                 prior_marks={S.FAR: prior})
        self.assertEqual(prior, D("425.0"))
        self.assertEqual(rep.by_contract()[S.FAR].mark, D("423.0"))
        self.assertEqual(rep.total_points, D("-50"))
        self.assertEqual(rep.total_cash, D("-2500"))

    def test_corrected_next_day_vm(self):
        prior = mtm.mark_for(self.data_c, S.FAR, S.EXEC_DAY, S.NEXT_DAY)
        rep = mtm.mark_to_market(self.data_c, [self.pos], S.NEXT_DAY, S.CONTRACT_SIZE,
                                 prior_marks={S.FAR: prior})
        self.assertEqual(prior, D("419.0"))
        self.assertEqual(rep.total_points, D("100"))
        self.assertEqual(rep.total_cash, D("5000"))

    def test_restatement_and_conservation(self):
        rest = mtm.restatement(self.data_c, self.pos, S.EXEC_DAY, S.NEXT_DAY,
                               old_value=D("425.0"), contract_size=S.CONTRACT_SIZE)
        self.assertEqual(rest.price_points, D("-150"))
        self.assertEqual(rest.cash, D("-7500"))
        # Correction only shifts P&L between days: restatement + corrected VM
        # equals the stale VM.
        self.assertEqual(rest.price_points + D("100"), D("-50"))

    def test_replay_order_identical(self):
        cr = session.replay_and_correct(S.SCENARIO, self.data_c, self.data_s, self.books)
        self.assertTrue(cr.replay_identical)
        self.assertEqual(cr.original_order, cr.replayed_order)
        self.assertEqual(cr.replayed_order.month, S.FAR)
        self.assertEqual(cr.replayed_order.observation_version, 1)

    def test_next_day_differs_and_shift(self):
        cr = session.replay_and_correct(S.SCENARIO, self.data_c, self.data_s, self.books)
        self.assertTrue(cr.next_day_differs)
        self.assertEqual(cr.stale_next.vm.total_points, D("-50"))
        self.assertEqual(cr.corrected_next.vm.total_points, D("100"))
        self.assertEqual(cr.vm_shift_points, D("150"))
        self.assertEqual(cr.vm_shift_cash, D("7500"))


class TestReducedBookImpact(unittest.TestCase):
    def setUp(self):
        self.data = S.build_data(include_correction=False)
        self.books = S.build_books()

    def test_full_vs_reduced(self):
        full = session.full_path_a(self.data, S.SCENARIO, self.books,
                                   book_override=self.books[(S.FAR, S.EXEC_DAY)])
        red = session.full_path_a(self.data, S.SCENARIO, self.books,
                                  book_override=S.reduced_far_book(1))
        # Fill report change.
        self.assertEqual(full.report.filled_contracts, 25)
        self.assertEqual(red.report.filled_contracts, 24)
        self.assertEqual(red.report.liquidity_residual, 1)
        # Next-day MTM change: one fewer contract at -2 points = +2 points.
        self.assertEqual(full.next.vm.total_points, D("-50"))
        self.assertEqual(red.next.vm.total_points, D("-48"))
        self.assertEqual(red.next.vm.total_cash - full.next.vm.total_cash, D("100"))

    def test_original_book_not_mutated(self):
        original = self.books[(S.FAR, S.EXEC_DAY)]
        before = [(l.price, l.qty) for l in original.asks]
        # Exercise the reduced path, then rebuild the canonical books.
        _ = S.reduced_far_book(1)
        after = [(l.price, l.qty) for l in self.books[(S.FAR, S.EXEC_DAY)].asks]
        self.assertEqual(before, after)
        self.assertEqual(before, [(D("425.0"), 25), (D("426.0"), 10)])
        # A freshly built book is identical too.
        self.assertEqual(
            [(l.price, l.qty) for l in S.build_books()[(S.FAR, S.EXEC_DAY)].asks],
            before,
        )


class TestPathBDualRoll(unittest.TestCase):
    def setUp(self):
        self.data = S.build_data()
        self.books = S.build_books()
        self.cons = ExecutionConstraints(S.CONTRACT_SIZE, S.MIN_LOT, S.LOT_STEP)
        self.exp = {S.NEAR: self.data.expiry(S.NEAR), S.FAR: self.data.expiry(S.FAR)}

    def test_both_legs_traded_and_fully_rolled(self):
        res = run_dual_roll(self.data, S.dual_schedule(), self.books, self.cons, self.exp,
                            base_date=S.ROLL_START, as_of=S.EXEC_DAY,
                            threshold=S.THRESHOLD, price_limit=S.PRICE_LIMIT)
        self.assertTrue(res.both_legs_traded())
        self.assertEqual(res.final_near, 0)
        self.assertEqual(res.final_far, 50)
        # Every leg trade on a scheduled day with a book should fill.
        for t in res.leg_trades:
            self.assertEqual(t.report.filled_contracts, t.lots, msg=f"{t.trade_date} {t.contract}")

    def test_points_accumulate(self):
        res = run_dual_roll(self.data, S.dual_schedule(), self.books, self.cons, self.exp,
                            base_date=S.ROLL_START, as_of=S.EXEC_DAY,
                            threshold=S.THRESHOLD, price_limit=S.PRICE_LIMIT)
        self.assertEqual(res.total_points, D("360"))
        self.assertEqual(res.total_cash, D("18000"))
        self.assertTrue(res.hit)
        # Cumulative is monotone in the points each day.
        last = D("0")
        for d in res.daily:
            self.assertEqual(d.cum_points, last + d.day_points)
            last = d.cum_points


class TestEdgeCases(unittest.TestCase):
    def test_walk_book_partial_when_thin(self):
        book = OrderBook("X", date(2026, 1, 2), asks=[BookLevel(D("10"), 2)])
        details, filled, vwap = walk_book(book, Side.BUY, 5)
        self.assertEqual(filled, 2)
        self.assertEqual(vwap, D("10"))

    def test_walk_book_empty(self):
        book = OrderBook("X", date(2026, 1, 2))
        details, filled, vwap = walk_book(book, Side.BUY, 5)
        self.assertEqual((details, filled, vwap), ([], 0, None))

    def test_sell_walks_bids(self):
        book = OrderBook("X", date(2026, 1, 2),
                         bids=[BookLevel(D("9"), 3), BookLevel(D("8"), 4)])
        details, filled, vwap = walk_book(book, Side.SELL, 5)
        self.assertEqual(filled, 5)
        self.assertEqual(vwap, (D("9") * 3 + D("8") * 2) / 5)

    def test_threshold_must_be_positive(self):
        with self.assertRaises(ValueError):
            Researcher(S.NEAR, S.FAR, roll_start=S.ROLL_START, threshold=D("0"))

    def test_no_hit_means_no_order(self):
        data = S.build_data()
        res = session.issue(data, S.SCENARIO, S.SPLICE_DAY)
        self.assertFalse(res.hit)
        self.assertIsNone(res.order)


if __name__ == "__main__":
    unittest.main()
