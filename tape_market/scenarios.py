"""End-to-end teaching scenarios.

Story: several oral-history volumes are leased to custodians across cabinets.
Custodians have all submitted persistence proofs.  Tonight the restore desk must
return, in order, the volumes it can still read on time.

Part 1 — market: per-period proof admission, replay rejection, quota-limited
          repair renewal.
Part 2 — placement: strategy B (cross-volume erasure coding + pre-repair by
          expiry order) keeps >= k surviving shards and one on-time order per
          volume; strategy A (full replica placed outside the joint outage
          scope) is the alternative.
Part 3 — restore desk: swap tapes, sequential reads, limited temp store,
          export playable WAVs for both auditors.
Part 4 — two fault drills:
           (a) move two stations into the same outage cabinet -> which segment
               is missing a shard;
           (b) original stations, advance one auditor's pickup -> which segment
               is too late to read.
"""
from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field
from pathlib import Path

from .audio import Volume, build_volume, render_pcm, digest
from .gf256 import CauchyRS
from .market import (Cabinet, Lease, Market, Station, TxError,
                     make_receipt)
from .placement import (GroupPlan, ShardLease, plan_full_replicas, plan_group_repairs)
from .restore import Request, RestoreDesk

K, M = 3, 2            # erasure code parameters for the cross-volume group
PERIOD = 100           # blocks per period
SEG_DUR = 6.0
GAP = 1.0
N_SEG = 3


# ---------------------------------------------------------------------------
# World
# ---------------------------------------------------------------------------

@dataclass
class World:
    volumes: dict[str, Volume]
    market: Market
    events: list[dict] = field(default_factory=list)

    def log(self, kind: str, **kw) -> None:
        self.events.append({"t": self.market.height, "kind": kind, **kw})


def build_world() -> World:
    vols = {
        "V1": build_volume(0, "码头工人口述·上", N_SEG, SEG_DUR, GAP),
        "V2": build_volume(1, "纺织厂女工口述", N_SEG, SEG_DUR, GAP),
        "V3": build_volume(2, "矿区口述·续", N_SEG, SEG_DUR, GAP),
    }
    mkt = Market(renewal_quota_per_period=60)
    # five cabinets, each its own power domain, plus two spares for replicas
    for i, dom in enumerate(["D1", "D2", "D3", "D4", "D5", "D6", "D7"]):
        mkt.add_cabinet(Cabinet(id=f"CAB-{chr(65+i)}", power_domain=dom))
    for i in range(7):
        mkt.add_station(Station(id=f"S{i+1}", cabinet_id=f"CAB-{chr(65+i)}"))
    return World(volumes=vols, market=mkt)


# ---------------------------------------------------------------------------
# Part 1 — market: proofs, replay, renewal
# ---------------------------------------------------------------------------

def market_phase(world: World) -> dict:
    mkt = world.market
    log = world.log
    out: dict = {"accepted": [], "rejected": [], "renewals": [],
                 "quota_demo": None, "balances": {}}

    # Primary leases covering every segment of every volume, one per volume,
    # written for period 0, active [0, 100).
    primary_leases = {}
    for vi, (vid, vol) in enumerate(world.volumes.items()):
        lid = f"L-{vid}-p0"
        lease = Lease(id=lid, volume_id=vid,
                      seg_indices=tuple(s.index for s in vol.segments),
                      station_id=f"S{vi+1}", period=0,
                      start_height=0, expiry_height=PERIOD,
                      reward_per_period=60)
        mkt.add_lease(lease)
        primary_leases[vid] = lease

    # A helper to turn a volume's segments into bytes, sliced per segment.
    def seg_bytes(vid: str) -> dict[int, bytes]:
        return {s.index: render_pcm(s.spec) for s in world.volumes[vid].segments}

    # period 0: each primary submits proof, accepted by period-0 blocks.
    mkt.advance_to(50)
    for vid, lease in primary_leases.items():
        r = make_receipt(lease, period=0, issued_height=45, segment_bytes=seg_bytes(vid))
        ok = mkt.submit_receipt(r)
        out["accepted"].append({"lease": lease.id, "period": 0, "ok": ok})
        log("proof_submitted", lease=lease.id, period=0, accepted=ok)

    # Next period: re-send the SAME period-0 receipt.  It cannot unlock the
    # money again, because the blocks accepting it are period-1 blocks.
    mkt.advance_to(150)
    for vid, lease in primary_leases.items():
        stale = make_receipt(lease, period=0, issued_height=45, segment_bytes=seg_bytes(vid))
        ok = mkt.submit_receipt(stale)
        out["rejected"].append({"lease": lease.id, "period": 0,
                                "reason": mkt.rejected[-1]["reason"], "accepted": ok})
        log("proof_replay_attempt", lease=lease.id, period=0, accepted=ok)

    # Renewals funded from released balance, within the per-period quota.
    for vid, lease in primary_leases.items():
        try:
            new = mkt.renew_lease(lease.id, extra_periods=1, price_per_period=45,
                                  from_acct=lease.station_id)
            out["renewals"].append({"old": lease.id, "new": new.id,
                                    "station": lease.station_id,
                                    "balance": mkt.ledger.balance(lease.station_id)})
            log("renewal", old=lease.id, new=new.id, station=lease.station_id)
        except TxError as e:
            out["renewals"].append({"old": lease.id, "error": str(e)})

    # Quota demonstration: one more renewal this period would exceed the cap.
    v1_new = [l for l in mkt.leases.values()
              if l.id.startswith("L-V1") and ".r" in l.id][0]
    try:
        mkt.renew_lease(v1_new.id, extra_periods=1, price_per_period=45,
                        from_acct=v1_new.station_id)
        out["quota_demo"] = {"lease": v1_new.id, "ok": True}
    except TxError as e:
        out["quota_demo"] = {"lease": v1_new.id, "ok": False, "error": str(e),
                             "quota": mkt.renewal_quota_per_period}
        log("renewal_quota_rejected", lease=v1_new.id, error=str(e))

    # period 1: the renewed leases accept fresh period-1 proofs.
    renewed = [l for l in mkt.leases.values() if ".r" in l.id]
    for lease in renewed:
        segb = seg_bytes(lease.volume_id)
        r = make_receipt(lease, period=1, issued_height=150, segment_bytes=segb)
        ok = mkt.submit_receipt(r)
        out["accepted"].append({"lease": lease.id, "period": 1, "ok": ok})
        log("proof_submitted", lease=lease.id, period=1, accepted=ok)

    out["balances"] = dict(mkt.ledger.balances)
    out["rejected_total"] = len(mkt.rejected)
    out["primary_lease_ids"] = {vid: l.id for vid, l in primary_leases.items()}
    return out


# ---------------------------------------------------------------------------
# Part 2 — erasure-coded group + pre-repair
# ---------------------------------------------------------------------------

@dataclass
class ShardHold:
    volume_id: str
    seg_index: int
    shard_index: int
    station_id: str
    domain: str
    lease_id: str
    expiry_height: int


def build_ec_group(world: World) -> tuple[CauchyRS, list[ShardHold]]:
    rs = CauchyRS(K, M)
    holds: list[ShardHold] = []
    # Placement policy:
    #   By default spread the K+M shards across S1..S5 (five separate domains).
    #   For the *critical* segment (V2 seg1) we concentrate four shards on two
    #   stations, S1 and S2.  This models the trap: "two custodians in one
    #   cabinet are not two independent sources".
    critical = ("V2", 1)
    for vid, vol in world.volumes.items():
        for seg in vol.segments:
            shards = rs.encode(_split_segment(seg))
            if (vid, seg.index) == critical:
                station_of = {0: "S1", 1: "S1", 2: "S2", 3: "S2", 4: "S3"}
            else:
                station_of = {0: "S1", 1: "S2", 2: "S3", 3: "S4", 4: "S5"}
            for si in range(K + M):
                st = station_of[si]
                dom = world.market.station_domain(st)
                lid = f"EC-{vid}-s{seg.index}-sh{si}"
                # one shard expires per period, so pre-repair happens in expiry
                # order with a full period of backhaul budget each time
                expiry = 200 + 100 * si
                world.market.add_lease(Lease(
                    id=lid, volume_id=vid, seg_indices=(seg.index,),
                    station_id=st, period=2,
                    start_height=200, expiry_height=expiry,
                    reward_per_period=5,
                ))
                holds.append(ShardHold(vid, seg.index, si, st, dom, lid, expiry))
    return rs, holds


def _split_segment(seg) -> list[bytes]:
    raw = render_pcm(seg.spec)
    # pad to a multiple of K, split into K equal data shards
    pad = (-len(raw)) % K
    raw = raw + b"\x00" * pad
    step = len(raw) // K
    return [raw[i * step:(i + 1) * step] for i in range(K)]


def ec_available(world: World, holds: list[ShardHold], volume_id: str,
                 seg_index: int, down_domains: set[str]) -> tuple[int, int]:
    """(surviving shards, k) for a segment given down power domains.

    Domains are recomputed *live* from the market so station moves are seen.
    """
    survive = 0
    for h in holds:
        if h.volume_id != volume_id or h.seg_index != seg_index:
            continue
        dom = world.market.station_domain(h.station_id)
        if dom not in down_domains:
            survive += 1
    return survive, K


def group_plans(world: World, holds: list[ShardHold],
                slots_per_period: int = 2) -> list[GroupPlan]:
    """One GroupPlan per (volume, segment): each segment is its own EC group and
    is pre-repaired in its own expiry order."""
    plans: list[GroupPlan] = []
    for vid, vol in world.volumes.items():
        for seg in vol.segments:
            hs = [h for h in holds
                  if h.volume_id == vid and h.seg_index == seg.index]
            shards = [ShardLease(group_id=f"G-{vid}-s{seg.index}",
                                 shard_index=h.shard_index, lease_id=h.lease_id,
                                 domain=h.domain, expiry_height=h.expiry_height)
                      for h in hs]
            gp = GroupPlan(group_id=f"G-{vid}-s{seg.index}", k=K, m=M, shards=shards)
            slots = {p: slots_per_period for p in range(2, 8)}
            plans.append(plan_group_repairs(gp, available_slots_by_period=slots))
    return plans


def stress_plan(world: World, holds: list[ShardHold]) -> dict:
    """Contrast: the same EC group with *zero* backhaul slots — pre-repair is
    impossible and the group loses its quorum.  Teaches that saved storage is
    only usable when survivors and backhaul time are both arranged."""
    hs = [h for h in holds if h.volume_id == "V2" and h.seg_index == 1]
    shards = [ShardLease(group_id="G-V2-s1", shard_index=h.shard_index,
                         lease_id=h.lease_id, domain=h.domain,
                         expiry_height=h.expiry_height) for h in hs]
    gp = GroupPlan(group_id="G-V2-s1", k=K, m=M, shards=shards)
    gp = plan_group_repairs(gp, available_slots_by_period={p: 0 for p in range(2, 8)})
    return {"group": gp.group_id, "feasible": gp.feasible,
            "failed_repairs": [asdict(r) for r in gp.repairs if not r.feasible]}


def replicas_plan(world: World):
    """Strategy A: for each volume, lease one full extra copy on a spare
    station whose power domain is outside the volume's primary holders'."""
    mkt = world.market
    plans = []
    for vi, vid in enumerate(world.volumes):
        primaries = [l for l in mkt.leases.values()
                     if l.volume_id == vid and l.id.startswith("L-")]
        primary_domains = {mkt.station_domain(l.station_id) for l in primaries}
        # candidate spare stations, by domain
        cand = {}
        for st in mkt.stations.values():
            dom = mkt.station_domain(st.id)
            if dom not in primary_domains:
                cand[dom] = f"REPL-{vid}-{st.id}"
        plans.append(plan_full_replicas(
            mkt, [vid], {d: lid for d, lid in cand.items()},
            lease_filter=lambda l: l.id.startswith("L-"))[0])
    return plans


# ---------------------------------------------------------------------------
# Part 3 — restore desk
# ---------------------------------------------------------------------------

def auditors() -> list[Request]:
    # 甲 (A) wants V1 seg0 (offset 0) and V2 seg2 (offset 14)
    # 乙 (B) wants V3 seg1 (offset 7) and V1 seg1 (offset 7)
    return [
        Request("A1", "甲", "V1", 0, deadline_s=70.0),
        Request("A2", "甲", "V2", 2, deadline_s=95.0),
        Request("B1", "乙", "V3", 1, deadline_s=40.0),
        Request("B2", "乙", "V1", 1, deadline_s=80.0),
    ]


def make_desk(world: World) -> RestoreDesk:
    return RestoreDesk(world.volumes, num_drives=2, load_time_s=8.0,
                       swap_time_s=12.0, wind_mult=20.0, buffer_capacity_s=30.0)


# ---------------------------------------------------------------------------
# Part 4 — fault drills
# ---------------------------------------------------------------------------

def drill_colocate(world: World, holds: list[ShardHold]) -> dict:
    """Move S1 and S2 into the same outage cabinet; find segments that lose
    their shard quorum under that single power domain."""
    mkt = world.market
    old = {sid: mkt.stations[sid].cabinet_id for sid in ("S1", "S2")}
    # new shared cabinet on the SAME power domain as S1 (D1)
    mkt.add_cabinet(Cabinet(id="CAB-SHARED", power_domain="D1"))
    mkt.stations["S1"] = Station(id="S1", cabinet_id="CAB-SHARED")
    mkt.stations["S2"] = Station(id="S2", cabinet_id="CAB-SHARED")

    down = {"D1"}  # a single cabinet outage on the shared domain
    findings = []
    for vid, vol in world.volumes.items():
        for seg in vol.segments:
            survive, k = ec_available(world, holds, vid, seg.index, down)
            if survive < k:
                findings.append({"volume": vid, "segment": seg.index,
                                 "survivors": survive, "k": k,
                                 "missing_shards": k - survive})
    return {"moved": old, "shared_cabinet": "CAB-SHARED", "down_domains": sorted(down),
            "missing_shard_segments": findings}


def drill_advance_one(world: World) -> dict:
    """Original stations, but move auditor 乙's first pickup earlier by 10 s."""
    base = auditors()
    desk = make_desk(world)
    base_ops = desk.schedule(base)
    advanced = []
    for r in base:
        if r.id == "B1":
            advanced.append(Request(r.id, r.auditor, r.volume_id, r.seg_index,
                                    deadline_s=r.deadline_s - 30.0))
        else:
            advanced.append(r)
    adv_ops = desk.schedule(advanced)
    late = [{"request": op.request_id, "volume": op.volume_id,
             "segment": op.seg_index, "finish_s": round(op.finish_s, 1),
             "deadline_s": op.deadline_s,
             "late_by_s": round(op.finish_s - op.deadline_s, 1)}
            for op in adv_ops if not op.on_time]
    return {"late_reads": late,
            "base_finish": {op.request_id: round(op.finish_s, 1) for op in base_ops}}


# ---------------------------------------------------------------------------
# Report
# ---------------------------------------------------------------------------

def run_all(out_dir: str | Path = "out") -> dict:
    out = Path(out_dir)
    world = build_world()

    m = market_phase(world)

    rs, holds = build_ec_group(world)
    # verify the EC group can reconstruct the critical segment with all shards
    seg_crit = world.volumes["V2"].segments[1]
    data = _split_segment(seg_crit)
    shards = rs.encode(data)
    assert rs.decode({i: shards[i] for i in range(K)}) == data

    gp_list = group_plans(world, holds)
    stress = stress_plan(world, holds)
    reps = replicas_plan(world)

    # restore desk (content is only handed over now that leases are renewed)
    desk = make_desk(world)
    reqs = auditors()
    res = desk.run(reqs, out / "audio")

    d1 = drill_colocate(world, holds)
    d2 = drill_advance_one(world)

    # ordered delivery: volumes in tape order with a fully on-time export
    order = []
    for vid in ("V1", "V2", "V3"):
        got = [op for op in res.ops if op.volume_id == vid and op.on_time]
        order.append({"volume": vid, "delivered_segments":
                      sorted({op.seg_index for op in got}),
                      "on_time": len(got) > 0})

    summary = {
        "market": m,
        "ec_group": {
            "k": K, "m": M,
            "segments": len(gp_list),
            "repairs": [asdict(r) for gp in gp_list for r in gp.repairs],
            "repair_ok": all(gp.feasible for gp in gp_list),
            "stress_no_backhaul": stress,
        },
        "replicas": [asdict(r) for r in reps],
        "restore": {
            "on_time": res.all_on_time,
            "buffer_peak_s": round(res.buffer_peak_s, 1),
            "buffer_capacity_s": res.buffer_capacity_s,
            "exported": res.exported,
            "ops": [{"request": op.request_id, "drive": op.drive_id,
                     "volume": op.volume_id, "segment": op.seg_index,
                     "auditor": next(r.auditor for r in reqs if r.id == op.request_id),
                     "method": op.method, "start": round(op.start_s, 1),
                     "finish": round(op.finish_s, 1),
                     "deadline": op.deadline_s, "on_time": op.on_time}
                    for op in res.ops],
        },
        "delivery_order": order,
        "drill_colocate": d1,
        "drill_advance": d2,
    }

    # replayable maintenance access log
    (out / "access_log.jsonl").write_text(
        "\n".join(json.dumps(e, ensure_ascii=False) for e in world.events) + "\n")
    (out / "report.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2))
    return summary
