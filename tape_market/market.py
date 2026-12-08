"""Storage-market engine: cabinets, custodians, leases, proofs, rewards.

Key rules modelled here (from the exercise):

* A lease binds a *period* (epoch) to a station, a data segment range and an
  expiration height on the chain.
* A station's fulfillment receipt only proves it *held* the segment at the
  time.  Two custodians in the same cabinet / on the same power domain are
  NOT two independent sources.
* A period's reward is released only when that period's proof is *accepted by
  that period's blocks*.  Re-sending a previous period's receipt cannot unlock
  the money again (replay protection is keyed on (lease, period)).
* Already-released balance may be spent on repair renewals, within a per-period
  quota.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional

from .audio import digest


class TxError(Exception):
    pass


@dataclass(frozen=True)
class Cabinet:
    """A physical rack.  Everything on the same cabinet shares a power domain,
    so a single outage takes all of them down together."""
    id: str
    power_domain: str


@dataclass(frozen=True)
class Station:
    id: str
    cabinet_id: str


@dataclass(frozen=True)
class Lease:
    id: str
    volume_id: str
    seg_indices: tuple[int, ...]
    station_id: str
    period: int                 # the epoch/period the lease is written for
    start_height: int
    expiry_height: int
    reward_per_period: int

    def covers(self, volume_id: str, seg_index: int) -> bool:
        return self.volume_id == volume_id and seg_index in self.seg_indices


@dataclass(frozen=True)
class Receipt:
    """A custody receipt.  `content_digest` is the digest of exactly the
    segment bytes the station reports holding at issue time."""
    lease_id: str
    station_id: str
    period: int
    volume_id: str
    seg_indices: tuple[int, ...]
    content_digest: str
    issued_height: int


@dataclass
class Ledger:
    balances: dict[str, int] = field(default_factory=dict)
    released: list[dict] = field(default_factory=list)
    spent: list[dict] = field(default_factory=list)

    def balance(self, acct: str) -> int:
        return self.balances.get(acct, 0)

    def credit(self, acct: str, amt: int, note: str) -> None:
        self.balances[acct] = self.balance(acct) + amt
        self.released.append({"acct": acct, "amount": amt, "note": note})

    def debit(self, acct: str, amt: int, note: str) -> None:
        if amt > self.balance(acct):
            raise TxError(f"insufficient released balance in {acct}: "
                          f"have {self.balance(acct)}, need {amt}")
        self.balances[acct] = self.balance(acct) - amt
        self.spent.append({"acct": acct, "amount": amt, "note": note})


class Market:
    """Chain + market state.  Heights are logical; `advance_to(h)` mines."""

    def __init__(self, renewal_quota_per_period: int = 60):
        self.height = 0
        self.cabinets: dict[str, Cabinet] = {}
        self.stations: dict[str, Station] = {}
        self.leases: dict[str, Lease] = {}
        self.ledger = Ledger()
        # (lease_id, period) -> accepted receipt, so a proof is single-use.
        self.accepted: dict[tuple[str, int], Receipt] = {}
        self.rejected: list[dict] = []
        self.renewal_quota_per_period = renewal_quota_per_period
        self._spent_this_period: dict[str, int] = {}   # per-account, per-period
        self._current_period = 0

    # -- setup -----------------------------------------------------------
    def add_cabinet(self, cab: Cabinet) -> None:
        self.cabinets[cab.id] = cab

    def add_station(self, st: Station) -> None:
        if st.cabinet_id not in self.cabinets:
            raise TxError(f"station {st.id} references unknown cabinet {st.cabinet_id}")
        self.stations[st.id] = st

    def station_domain(self, station_id: str) -> str:
        st = self.stations[station_id]
        return self.cabinets[st.cabinet_id].power_domain

    def add_lease(self, lease: Lease) -> None:
        if lease.station_id not in self.stations:
            raise TxError(f"lease {lease.id} references unknown station")
        self.leases[lease.id] = lease

    def period_of_height(self, h: int) -> int:
        return h // 100

    def advance_to(self, h: int) -> None:
        if h < self.height:
            raise TxError("cannot rewind height")
        self.height = h
        p = self.period_of_height(h)
        if p != self._current_period:
            self._current_period = p
            self._spent_this_period = {}

    # -- proof admission -------------------------------------------------
    def submit_receipt(self, receipt: Receipt, at_height: Optional[int] = None) -> bool:
        """Try to have a receipt accepted *by the current period's blocks*.

        Accepted iff: height within the lease's active window, receipt period
        matches the chain period at acceptance, and (lease, period) unused.
        A stale receipt (older period) is rejected as a replay.
        """
        at = self.height if at_height is None else at_height
        lease = self.leases.get(receipt.lease_id)
        if lease is None:
            raise TxError(f"unknown lease {receipt.lease_id}")
        chain_period = self.period_of_height(at)

        if receipt.period != chain_period:
            self.rejected.append({
                "lease": receipt.lease_id, "period": receipt.period,
                "reason": f"replay: receipt period {receipt.period} != chain period {chain_period}",
            })
            return False
        if not (lease.start_height <= at < lease.expiry_height):
            self.rejected.append({
                "lease": receipt.lease_id, "period": receipt.period,
                "reason": f"outside lease window [{lease.start_height},{lease.expiry_height}) at h={at}",
            })
            return False
        key = (receipt.lease_id, receipt.period)
        if key in self.accepted:
            self.rejected.append({
                "lease": receipt.lease_id, "period": receipt.period,
                "reason": "duplicate: (lease, period) already paid",
            })
            return False
        if receipt.station_id != lease.station_id:
            self.rejected.append({
                "lease": receipt.lease_id, "period": receipt.period,
                "reason": "wrong station",
            })
            return False

        self.accepted[key] = receipt
        self.ledger.credit(
            receipt.station_id, lease.reward_per_period,
            f"reward lease={lease.id} period={receipt.period}",
        )
        return True

    # -- renewal ---------------------------------------------------------
    def spend_renewal(self, from_acct: str, amount: int, note: str) -> None:
        spent = self._spent_this_period.get(from_acct, 0)
        if spent + amount > self.renewal_quota_per_period:
            raise TxError(
                f"renewal quota exceeded this period for {from_acct}: "
                f"spent {spent}+{amount} > {self.renewal_quota_per_period}"
            )
        self.ledger.debit(from_acct, amount, note)
        self._spent_this_period[from_acct] = spent + amount

    def renew_lease(self, lease_id: str, extra_periods: int,
                    price_per_period: int, from_acct: Optional[str] = None) -> Lease:
        old = self.leases[lease_id]
        acct = from_acct or old.station_id
        cost = extra_periods * price_per_period
        self.spend_renewal(acct, cost, f"renew lease={lease_id} +{extra_periods}p")
        new = Lease(
            id=f"{lease_id}.r{extra_periods}@{self.height}",
            volume_id=old.volume_id,
            seg_indices=old.seg_indices,
            station_id=old.station_id,
            period=old.period + extra_periods,
            start_height=old.expiry_height,
            expiry_height=old.expiry_height + extra_periods * 100,
            reward_per_period=old.reward_per_period,
        )
        self.leases[new.id] = new
        # retire the old one's remaining window
        retired = Lease(
            id=old.id, volume_id=old.volume_id, seg_indices=old.seg_indices,
            station_id=old.station_id, period=old.period, start_height=old.start_height,
            expiry_height=min(old.expiry_height, self.height), reward_per_period=old.reward_per_period,
        )
        self.leases[old.id] = retired
        return new

    # -- outage modelling ------------------------------------------------
    def independent_sources(self, lease_ids: list[str], down_domains: set[str]) -> int:
        """Number of *independent* sources still holding, given which power
        domains are down.  Co-located custodians collapse to one source."""
        domains = set()
        for lid in lease_ids:
            lease = self.leases[lid]
            dom = self.station_domain(lease.station_id)
            if dom in down_domains:
                continue
            domains.add(dom)
        return len(domains)


# ---------------------------------------------------------------------------
# Receipt construction helper (what a station would emit while holding data).
# ---------------------------------------------------------------------------

def make_receipt(lease: Lease, period: int, issued_height: int,
                 segment_bytes: dict[int, bytes]) -> Receipt:
    h = digest(b"".join(
        segment_bytes[i] for i in sorted(lease.seg_indices) if i in segment_bytes
    ))
    return Receipt(
        lease_id=lease.id,
        station_id=lease.station_id,
        period=period,
        volume_id=lease.volume_id,
        seg_indices=lease.seg_indices,
        content_digest=h,
        issued_height=issued_height,
    )
