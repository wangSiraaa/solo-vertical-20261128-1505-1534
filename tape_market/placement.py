"""Placement strategies for keeping at least one on-time order per volume.

Strategy A — full-volume replica:
    For each key volume, lease a whole extra copy and *place it by joint outage
    scope*: the replica's custodian must not share a power domain with the
    existing holders, otherwise a single cabinet outage wipes both.

Strategy B — cross-volume erasure-coding group:
    Encode each segment into k data + m parity shards (Cauchy RS) and spread the
    shards across power domains.  When a shard lease expires, *pre-repair in
    expiry order*: rebuild it elsewhere before its lease runs out, so the group
    always keeps >= k surviving shards and needs enough backhaul time slots.
"""
from __future__ import annotations

from dataclasses import dataclass, field


@dataclass
class ReplicaPlan:
    volume_id: str
    primary_lease_ids: list[str]
    replica_lease_id: str
    replica_domain: str
    ok: bool
    reason: str


def plan_full_replicas(market, volume_ids, candidate_lease_by_domain, ranking=None,
                       lease_filter=None):
    """Pick a replica placement per volume outside the union of primary domains.

    `candidate_lease_by_domain`: domain -> lease_id that would hold the replica.
    `lease_filter`: optional predicate to select which leases count as the
    volume's primary holders (defaults to all leases for that volume).
    """
    plans: list[ReplicaPlan] = []
    for vid in volume_ids:
        primaries = [l for l in market.leases.values()
                     if l.volume_id == vid and (lease_filter is None or lease_filter(l))]
        domains = {market.station_domain(l.station_id) for l in primaries}
        choices = [(d, lid) for d, lid in candidate_lease_by_domain.items()
                   if d not in domains]
        if ranking:
            choices.sort(key=lambda dl: ranking(dl[0]))
        if not choices:
            plans.append(ReplicaPlan(vid, [l.id for l in primaries], "", "",
                                     False, f"no replica domain outside {sorted(domains)}"))
            continue
        d, lid = choices[0]
        plans.append(ReplicaPlan(vid, [l.id for l in primaries], lid, d, True,
                                 f"replica in {d}, outside primary domains {sorted(domains)}"))
    return plans


@dataclass
class ShardLease:
    group_id: str
    shard_index: int
    lease_id: str
    domain: str
    expiry_height: int


@dataclass
class RepairEvent:
    group_id: str
    shard_index: int
    at_height: int             # when pre-repair must complete
    slot_s: int                # backhaul slots consumed
    rebuilt_on_domain: str
    kind: str                  # "mandatory" | "margin"
    survivors_after: int
    feasible: bool
    reason: str


@dataclass
class GroupPlan:
    group_id: str
    k: int
    m: int
    shards: list[ShardLease]
    repairs: list[RepairEvent] = field(default_factory=list)

    @property
    def feasible(self) -> bool:
        return all(r.feasible for r in self.repairs)


def plan_group_repairs(group: GroupPlan,
                       available_slots_by_period: dict[int, int]) -> GroupPlan:
    """Pre-repair a segment's shards in expiry order.

    Simulate each lease lapsing at its expiry.  If survivors would fall below
    k the shard *must* be rebuilt in that period (mandatory); if survivors would
    sit exactly at k a margin repair is done when a backhaul slot exists.  A
    rebuild is only feasible if its period still has a backhaul slot.
    """
    shards = sorted(group.shards, key=lambda s: (s.expiry_height, s.shard_index))
    domains_used = {s.domain for s in group.shards}
    alive = set(range(group.k + group.m))
    repairs: list[RepairEvent] = []

    for s in shards:
        period = s.expiry_height // 100
        alive.discard(s.shard_index)
        survivors = len(alive)
        if survivors < group.k:
            budget = available_slots_by_period.get(period, 0)
            if budget >= 1:
                dom = _pick_domain(domains_used)
                domains_used.add(dom)
                alive.add(s.shard_index)          # rebuilt elsewhere, still alive
                available_slots_by_period[period] = budget - 1
                repairs.append(RepairEvent(
                    group.group_id, s.shard_index, s.expiry_height - 10, 1, dom,
                    "mandatory", len(alive), True,
                    f"period {period}: would drop to {survivors} < k={group.k}; "
                    f"rebuilt on {dom}"))
            else:
                repairs.append(RepairEvent(
                    group.group_id, s.shard_index, s.expiry_height - 10, 1, "",
                    "mandatory", survivors, False,
                    f"period {period}: would drop to {survivors} < k={group.k} "
                    f"and no backhaul slot left"))
        elif survivors == group.k:
            budget = available_slots_by_period.get(period, 0)
            if budget >= 1:
                dom = _pick_domain(domains_used)
                domains_used.add(dom)
                alive.add(s.shard_index)
                available_slots_by_period[period] = budget - 1
                repairs.append(RepairEvent(
                    group.group_id, s.shard_index, s.expiry_height - 10, 1, dom,
                    "margin", len(alive), True,
                    f"period {period}: exactly k={group.k} survivors; margin "
                    f"re-replicated on {dom}"))
            else:
                repairs.append(RepairEvent(
                    group.group_id, s.shard_index, s.expiry_height - 10, 0, "",
                    "margin", survivors, True,
                    f"period {period}: exactly k={group.k} survivors, no slot for "
                    f"margin repair (still feasible)"))
    group.repairs = repairs
    return group


def _pick_domain(used: set[str]) -> str:
    for cand in ("D1", "D2", "D3", "D4", "D5"):
        if cand not in used:
            return cand
    return "D3"
