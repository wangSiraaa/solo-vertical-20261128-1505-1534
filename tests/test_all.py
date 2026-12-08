"""Property tests for the teaching storage-market + restore-desk system.

Run:  python3 -m tests.test_all      (or)   python3 -m pytest -q
"""
from __future__ import annotations

import itertools
import os
import tempfile
import wave

from tape_market.audio import build_volume, render_pcm, SAMPLE_RATE
from tape_market.gf256 import CauchyRS, gf_inv, gf_mul
from tape_market.market import (Cabinet, Lease, Market, Receipt, Station, TxError,
                                make_receipt)
from tape_market.restore import Request, RestoreDesk
from tape_market.scenarios import (auditors, build_world, build_ec_group, make_desk,
                                   market_phase, drill_colocate, drill_advance_one,
                                   ec_available, run_all, K,
                                   group_plans, stress_plan)


class Check:
    def __init__(self):
        self.passed = 0
        self.failed = []

    def ok(self, cond, msg):
        if cond:
            self.passed += 1
        else:
            self.failed.append(msg)

    def eq(self, a, b, msg):
        self.ok(a == b, f"{msg}: {a!r} != {b!r}")


def test_gf_and_rs(c: Check):
    rs = CauchyRS(4, 3)
    data = [os.urandom(41) for _ in range(4)]
    shards = rs.encode(data)
    c.eq(shards[:4], data, "systematic shards equal data")
    for combo in itertools.combinations(range(7), 4):
        got = rs.decode({i: shards[i] for i in combo})
        c.eq(got, data, f"reconstruct from {combo}")
    # field identities
    for a in range(1, 256):
        c.eq(gf_mul(a, gf_inv(a)), 1, f"a*inv(a)=1 for {a}")


def test_market_rules(c: Check):
    mkt = Market(renewal_quota_per_period=60)
    mkt.add_cabinet(Cabinet("C1", "D1"))
    mkt.add_cabinet(Cabinet("C2", "D2"))
    mkt.add_station(Station("S1", "C1"))
    mkt.add_station(Station("S2", "C2"))
    lease = Lease("L1", "V1", (0, 1), "S1", period=0,
                  start_height=0, expiry_height=100, reward_per_period=60)
    mkt.add_lease(lease)
    seg = {0: b"aaaa", 1: b"bbbb"}

    mkt.advance_to(50)
    r0 = make_receipt(lease, 0, 50, seg)
    c.ok(mkt.submit_receipt(r0), "period-0 proof accepted in period 0")
    c.eq(mkt.ledger.balance("S1"), 60, "reward released once")

    # duplicate of the same (lease, period) at the same period -> rejected
    c.ok(not mkt.submit_receipt(r0), "duplicate (lease,period) rejected")

    # replay the period-0 receipt in period 1 -> rejected
    mkt.advance_to(150)
    c.ok(not mkt.submit_receipt(r0), "replayed stale receipt rejected")
    c.eq(mkt.ledger.balance("S1"), 60, "replay released no new money")

    # renewal within quota succeeds
    new = mkt.renew_lease("L1", extra_periods=1, price_per_period=45, from_acct="S1")
    c.eq(mkt.ledger.balance("S1"), 15, "renewal debited released balance")
    # exceeding the per-period quota is blocked
    try:
        mkt.renew_lease(new.id, extra_periods=1, price_per_period=45, from_acct="S1")
        c.ok(False, "over-quota renewal should raise")
    except TxError:
        c.ok(True, "over-quota renewal blocked")


def test_independent_sources_collapse(c: Check):
    mkt = Market()
    mkt.add_cabinet(Cabinet("C1", "D1"))
    mkt.add_cabinet(Cabinet("C2", "D1"))   # same power domain!
    mkt.add_station(Station("S1", "C1"))
    mkt.add_station(Station("S2", "C2"))
    mkt.add_lease(Lease("A", "V1", (0,), "S1", 0, 0, 100, 10))
    mkt.add_lease(Lease("B", "V1", (0,), "S2", 0, 0, 100, 10))
    c.eq(mkt.independent_sources(["A", "B"], {"D1"}), 0,
         "co-located custodians are not independent")
    c.eq(mkt.independent_sources(["A", "B"], set()), 1,
         "same domain counts as one source")


def test_ec_group_and_repairs(c: Check):
    world = build_world()
    rs, holds = build_ec_group(world)
    plans = group_plans(world, holds)
    c.eq(len(plans), len(world.volumes) * 3, "one group per segment")
    c.ok(all(gp.feasible for gp in plans), "all pre-repairs feasible with slots")
    # no-backhaul stress must fail for the concentrated segment
    stress = stress_plan(world, holds)
    c.ok(not stress["feasible"], "no backhaul slots -> group loses quorum")


def test_drill_colocate(c: Check):
    world = build_world()
    _, holds = build_ec_group(world)
    d = drill_colocate(world, holds)
    missing = {(f["volume"], f["segment"]) for f in d["missing_shard_segments"]}
    c.ok(("V2", 1) in missing,
         "critical segment loses shard quorum when stations co-located")
    # every finding must actually lack at least one shard
    for f in d["missing_shard_segments"]:
        c.ok(f["missing_shards"] >= 1, f"segment {f} missing shards")


def test_drill_advance(c: Check):
    world = build_world()
    d = drill_advance_one(world)
    late = {x["request"] for x in d["late_reads"]}
    c.eq(late, {"B1"}, "exactly the advanced auditor's first pickup is late")
    for x in d["late_reads"]:
        c.ok(x["finish_s"] > x["deadline_s"], "late read finishes after deadline")


def test_restore_schedule_and_export(c: Check):
    world = build_world()
    desk = make_desk(world)
    with tempfile.TemporaryDirectory() as td:
        res = desk.run(auditors(), td)
        c.ok(res.all_on_time, "all requests on time in base schedule")
        c.ok(res.buffer_peak_s <= res.buffer_capacity_s,
             "base buffer stays within capacity")
        c.eq(len(res.exported), 4, "all four segments exported")
        # every export is a valid, playable 6 s mono WAV
        for rid, path in res.exported.items():
            with wave.open(path, "rb") as w:
                dur = w.getnframes() / w.getframerate()
                c.eq(w.getnchannels(), 1, f"{rid} mono")
                c.eq(w.getframerate(), SAMPLE_RATE, f"{rid} sample rate")
                c.ok(abs(dur - 6.0) < 1e-3, f"{rid} duration 6s")
        # distinct segments have distinct audio
        by_vol = {}
        for op in res.ops:
            by_vol[(op.volume_id, op.seg_index)] = res.exported[op.request_id]
        digests = set()
        for k, p in by_vol.items():
            digests.add(open(p, "rb").read())
        c.eq(len(digests), len(by_vol), "distinct segments -> distinct audio")


def test_schedule_is_stateless(c: Check):
    world = build_world()
    desk = make_desk(world)
    a = [op.finish_s for op in desk.schedule(auditors())]
    b = [op.finish_s for op in desk.schedule(auditors())]
    c.eq(a, b, "repeated schedules are identical (no drive-state leak)")


def test_end_to_end(c: Check):
    with tempfile.TemporaryDirectory() as td:
        s = run_all(td)
    c.ok(all(x["ok"] for x in s["market"]["accepted"]), "all period proofs accepted")
    c.ok(all(not x["accepted"] for x in s["market"]["rejected"]),
         "all replays rejected")
    c.ok(all("new" in r for r in s["market"]["renewals"]),
         "all renewals succeeded")
    c.ok(s["market"]["quota_demo"]["ok"] is False, "quota demo blocked")
    c.ok(s["ec_group"]["repair_ok"], "EC group repairs feasible")
    c.ok(all(r["ok"] for r in s["replicas"]), "all replica placements outside scope")
    c.ok(s["restore"]["on_time"], "restore all on time")
    c.eq(s["delivery_order"][0]["volume"], "V1", "V1 delivered first")


def main():
    c = Check()
    for fn in (test_gf_and_rs, test_market_rules, test_independent_sources_collapse,
               test_ec_group_and_repairs, test_drill_colocate, test_drill_advance,
               test_restore_schedule_and_export, test_schedule_is_stateless,
               test_end_to_end):
        try:
            fn(c)
        except Exception as e:  # noqa: BLE001
            import traceback
            c.failed.append(f"{fn.__name__} raised {e!r}\n{traceback.format_exc()}")
    print(f"passed {c.passed} checks, {len(c.failed)} failures")
    for f in c.failed:
        print("FAIL:", f)
    return 0 if not c.failed else 1


if __name__ == "__main__":
    raise SystemExit(main())
