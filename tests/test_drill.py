"""演练全流程的可复算测试（仅用标准库 unittest，离线可跑）。

运行：
  python -m unittest discover -s tests -v
  python tests/test_drill.py

覆盖题面每一条要求：
  * QF 需求、配捐比例、尾差落到最小货币单位且池子恰好分完；
  * 拆捐不变性；
  * 截止前撤去末笔的时点语义与可负担场次下降；
  * 两项目争同一桶钱（此消彼长）；
  * 金库两路线：截止后足额 / 早签订场 + 有限准备金的缺口与沉没；
  * 早订只在有依据时兑现；
  * 车队只认已签出经费、场租时限、片盘流转；
  * 恢复拨款只延长一段车程，且不在同夜连放两场。
"""

from __future__ import annotations

import os
import sys
import unittest
from math import isqrt

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from qfdrill.fleet import Venue, schedule
from qfdrill.qf import allocate, compute_budgets, project_demand
from qfdrill.scenario import (
    CUTOFF,
    POOL,
    RESERVE_CAP,
    T_EARLY,
    build_ledger,
    build_ledger_unsplit,
    build_venues,
    run,
)
from qfdrill.treasury import Treasury
from qfdrill.units import UM, fmt


class TestUnits(unittest.TestCase):
    def test_roundtrip(self):
        self.assertEqual(UM, 1_000_000)
        self.assertEqual(fmt(4 * UM), "4.000000")
        self.assertEqual(fmt(352_664), "0.352664")
        self.assertEqual(fmt(1), "0.000001")


class TestQF(unittest.TestCase):
    def test_demand_formula(self):
        self.assertEqual(project_demand([4 * UM]), 0)
        d = (isqrt(4 * UM) + isqrt(3 * UM)) ** 2 - 7 * UM
        self.assertEqual(project_demand([4 * UM, 3 * UM]), d)

    def test_allocate_exact_and_remainder(self):
        demands = {"S": 17_481_316, "W": 11_189_316, "O": 2_827_396}
        a = allocate(POOL, demands)
        self.assertEqual(sum(a.awards.values()), POOL)
        self.assertEqual(a.undistributed, 0)
        for ln in a.lines:
            self.assertIn(ln.awarded, (ln.quotient, ln.quotient + 1))
        self.assertLessEqual(
            sum(1 for ln in a.lines if ln.awarded == ln.quotient + 1),
            len(demands),
        )

    def test_allocate_tiebreak_deterministic(self):
        a = allocate(1, {"b": 1, "a": 1, "c": 1})
        self.assertEqual(sum(a.awards.values()), 1)
        self.assertEqual(a.awards["a"], 1)

    def test_allocate_empty_pool(self):
        a = allocate(0, {"S": 100, "W": 50})
        self.assertEqual(sum(a.awards.values()), 0)

    def test_allocate_no_demand(self):
        a = allocate(POOL, {"S": 0, "W": 0})
        self.assertTrue(all(v == 0 for v in a.awards.values()))
        self.assertEqual(a.undistributed, POOL)


class TestLedger(unittest.TestCase):
    def test_split_invariance(self):
        split, _ = compute_budgets(build_ledger(False), POOL, as_of=CUTOFF)
        single, _ = compute_budgets(build_ledger_unsplit(), POOL, as_of=CUTOFF)
        for p in split:
            self.assertEqual(split[p].net, single[p].net)
            self.assertEqual(split[p].match, single[p].match)
            self.assertEqual(split[p].total, single[p].total)

    def test_revoke_only_last_and_in_window(self):
        ledger = build_ledger(False)
        ledger.now = 6
        self.assertEqual(ledger.revoke_last("d", "W").micro, 400_000)
        self.assertEqual(ledger.revoke_last("d", "W").micro, 600_000)
        with self.assertRaises(ValueError):
            ledger.revoke_last("d", "W")

    def test_revoke_after_cutoff_rejected(self):
        ledger = build_ledger(False)
        ledger.now = CUTOFF + 1
        with self.assertRaises(ValueError):
            ledger.revoke_last("d", "W")

    def test_snapshot_not_polluted(self):
        prov, _ = compute_budgets(build_ledger(True), POOL, as_of=T_EARLY)
        self.assertEqual(prov["W"].net, 6 * UM)
        final, _ = compute_budgets(build_ledger(True), POOL, as_of=CUTOFF)
        self.assertEqual(final["W"].net, 5_600_000)

    def test_netted_merges(self):
        nets = build_ledger(False).netted()
        self.assertEqual(nets["W"]["d"], UM)
        self.assertEqual(list(nets["W"].values()).count(UM), 1)


class TestContention(unittest.TestCase):
    def test_pool_contention(self):
        _, ak = compute_budgets(build_ledger(False), POOL, as_of=CUTOFF)
        _, ar = compute_budgets(build_ledger(True), POOL, as_of=CUTOFF)
        self.assertEqual(sum(ak.awards.values()), POOL)
        self.assertEqual(sum(ar.awards.values()), POOL)
        self.assertLess(ar.awards["W"], ak.awards["W"])
        self.assertGreater(ar.awards["S"], ak.awards["S"])
        self.assertGreater(ar.awards["O"], ak.awards["O"])


class TestRevocationEffect(unittest.TestCase):
    def test_revocation_drops_affordable_stop(self):
        kept = run(revoked=False, rail="A")
        rev = run(revoked=True, rail="A")
        w = next(v for v in build_venues() if v.project == "W")
        self.assertGreaterEqual(kept.final["W"].total, w.cost)
        self.assertLess(rev.final["W"].total, w.cost)
        self.assertIn("W", kept.itinerary.served)
        self.assertNotIn("W", rev.itinerary.served)


class TestRailA(unittest.TestCase):
    def test_requires_cutoff(self):
        t = Treasury(POOL)
        with self.assertRaises(ValueError):
            t.settle_conservative(build_ledger(False), at=CUTOFF - 1)

    def test_signs_exact_budget(self):
        r = run(revoked=False, rail="A")
        for p, b in r.final.items():
            self.assertEqual(r.signed[p], b.total)
        self.assertEqual(r.treasury.reserve_drawn, 0)
        self.assertEqual(r.treasury.gap, {})
        self.assertEqual(r.treasury.sunk, {})


class TestRailB(unittest.TestCase):
    def test_early_deposit_needs_basis(self):
        venues = build_venues()
        ledger = build_ledger(False)
        tr = Treasury(POOL)
        deposits = {v.project: v.deposit for v in venues}
        signed, prov, _ = tr.sign_early_deposits(ledger, venues, deposits, at=T_EARLY)
        for p, dep in signed.items():
            self.assertGreaterEqual(prov[p].total, dep)
        bumped = dict(deposits)
        bumped["O"] = prov["O"].total + 1
        signed2, _, _ = tr.sign_early_deposits(ledger, venues, bumped, at=T_EARLY)
        self.assertNotIn("O", signed2)

    def test_bridge_closes_gap_when_cap_sufficient(self):
        r = run(revoked=True, rail="B", reserve_cap=RESERVE_CAP)
        self.assertEqual(r.treasury.gap["W"], 9_200_000 - r.final["W"].total)
        self.assertTrue(r.treasury.honored["W"])
        self.assertEqual(r.signed["W"], 9_200_000)
        self.assertEqual(r.treasury.reserve_drawn, r.treasury.gap["W"])
        self.assertLessEqual(r.treasury.reserve_drawn, r.treasury.reserve_cap)

    def test_bridge_sinks_when_cap_short(self):
        gap = 9_200_000 - compute_budgets(build_ledger(True), POOL, as_of=CUTOFF)[0]["W"].total
        r = run(revoked=True, rail="B", reserve_cap=gap - 1)
        self.assertFalse(r.treasury.honored["W"])
        self.assertEqual(r.treasury.gap, {})
        self.assertEqual(r.treasury.sunk["W"], 2_000_000)
        self.assertEqual(r.signed["W"], r.final["W"].total)
        self.assertNotIn("W", r.itinerary.served)

    def test_boundary_exact(self):
        gap = 9_200_000 - compute_budgets(build_ledger(True), POOL, as_of=CUTOFF)[0]["W"].total
        ok = run(revoked=True, rail="B", reserve_cap=gap)
        self.assertTrue(ok.treasury.honored["W"])
        self.assertEqual(ok.treasury.reserve_drawn, gap)

    def test_no_gap_without_revoke(self):
        r = run(revoked=False, rail="B")
        self.assertEqual(r.treasury.reserve_drawn, 0)
        self.assertTrue(all(r.treasury.honored.values()))


class TestFleet(unittest.TestCase):
    def test_reads_only_signed(self):
        venues = build_venues()
        signed = {"S": 20 * UM, "W": 8_800_000, "O": 5 * UM}
        it = schedule(signed, venues)
        self.assertNotIn("W", it.served)
        self.assertIn("W", it.skipped_unaffordable)
        for p in it.served:
            v = next(v for v in venues if v.project == p)
            self.assertGreaterEqual(signed[p], v.cost)

    def test_respects_deadlines(self):
        venues = build_venues()
        signed = {"S": 20 * UM, "W": 20 * UM, "O": 5 * UM}
        it = schedule(signed, venues)
        for p in it.served:
            v = next(v for v in venues if v.project == p)
            self.assertLessEqual(it.night_of[p], v.deadline_night)

    def test_no_same_night_same_reel(self):
        venues = build_venues()
        signed = {"S": 20 * UM, "W": 20 * UM, "O": 5 * UM}
        it = schedule(signed, venues)
        self.assertNotEqual(it.night_of["S"], it.night_of["W"])
        self.assertEqual(it.collisions, [])

    def test_reel_forces_split(self):
        venues = build_venues()
        signed = {"S": 20 * UM, "W": 20 * UM, "O": 5 * UM}
        it = schedule(signed, venues)
        self.assertNotEqual(it.night_of["S"], it.night_of["W"])
        v2 = [Venue(v.project, v.venue, v.cost, v.deposit,
                    ("丙" if v.project == "W" else v.reel), v.loc, v.deadline_night)
              for v in venues]
        it2 = schedule(signed, v2)
        self.assertEqual(it2.night_of["S"], it2.night_of["W"])

    def test_restore_only_extends_one_segment(self):
        rev = run(revoked=True, rail="A")
        keep = run(revoked=False, rail="A")
        prefix = 0
        for a, b in zip(rev.itinerary.legs, keep.itinerary.legs):
            if a == b:
                prefix += 1
            else:
                break
        self.assertGreaterEqual(prefix, 2)
        self.assertGreater(keep.itinerary.total_km, rev.itinerary.total_km)
        self.assertGreater(keep.itinerary.night_of["W"], keep.itinerary.night_of["S"])


class TestAllChecks(unittest.TestCase):
    def test_all_checks_pass(self):
        for rail in ("A", "B"):
            for revoked in (False, True):
                r = run(revoked=revoked, rail=rail)
                self.assertTrue(r.checks)
                failed = [c for c in r.checks if not c.passed]
                self.assertFalse(
                    failed,
                    msg="\n".join(c.render() for c in failed),
                )

    def test_pool_fully_distributed(self):
        for rail in ("A", "B"):
            for rev in (False, True):
                r = run(revoked=rev, rail=rail)
                self.assertEqual(sum(r.allocation.awards.values()), POOL)


if __name__ == "__main__":
    unittest.main(verbosity=2)
