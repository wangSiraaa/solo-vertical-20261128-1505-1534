"""Wallet booking desk.

Inputs available to the desk: *only* the exported decoded materials and its own
device calendar (``slots.csv``).  It receives placeholders from two training
rooms, one shift change, and one reschedule request.  It must:

* place differently-expiring rights into genuinely free machine slots;
* confirm *attribution* using the two same-type frames that sit at different
  transaction numbers (``type 1`` at tx 0 is the old shared batch for owner 2;
  ``type 1`` at tx 2 is the new one-time slot for owner 1) -- reading either
  frame with the wrong generation would attribute the visit to the wrong holder;
* issue reservation slips that can be checked off one by one (each voucher is
  independently redeemable);
* change the deactivation time of exactly one machine, leaving the others alone;
* when an external order is handed to a second wallet it must be processable
  through the normal entrance -- an explanatory text blob is *not* a redemption.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

from .decoder import Decoder
from .model import Entitlement, SourceLoc
from .normalize import Normalised


# --------------------------------------------------------------------------- #
# Calendar / slots
# --------------------------------------------------------------------------- #
@dataclass(frozen=True)
class Slot:
    day: int
    machine: str
    start: int
    end: int
    room: str


@dataclass
class DeviceCalendar:
    """The desk's device calendar plus a per-machine deactivation time.

    ``stop_at`` is each machine's last operable day (inclusive).  Initially all
    machines run through the latest known slot day.  Changing one machine's
    stop time must not perturb any other machine.
    """

    slots: list[Slot]
    stop_at: dict[str, int] = field(default_factory=dict)
    allocated: list["Allocation"] = field(default_factory=list)

    @classmethod
    def load(cls, path: str | Path) -> "DeviceCalendar":
        lines = Path(path).read_text().strip().splitlines()
        assert lines[0].split(",") == ["day", "machine", "start", "end", "room"]
        slots: list[Slot] = []
        for line in lines[1:]:
            day, machine, start, end, room = line.split(",")
            slots.append(
                Slot(int(day), machine, int(start), int(end), room)
            )
        machines = sorted({s.machine for s in slots})
        last_day = max(s.day for s in slots)
        return cls(slots=slots, stop_at={m: last_day for m in machines})

    def free(self, day: int, room: str, hours: int, machine: Optional[str] = None) -> Optional[tuple[Slot, int]]:
        """Find a genuinely free contiguous window in ``room`` on ``day``.

        A slot qualifies only when it is in the requested room, the machine is
        not past its deactivation day, and the window does not overlap any
        already-allocated interval on that machine/day.
        """
        for slot in self.slots:
            if slot.day != day or slot.room != room:
                continue
            if machine is not None and slot.machine != machine:
                continue
            if day > self.stop_at.get(slot.machine, slot.day):
                continue
            for start in range(slot.start, slot.end - hours + 1):
                end = start + hours
                if self._conflicts(slot.machine, day, start, end):
                    continue
                return slot, start
        return None

    def _conflicts(self, machine: str, day: int, start: int, end: int) -> bool:
        for a in self.allocated:
            if a.machine != machine or a.day != day:
                continue
            if start < a.end and a.start < end:
                return True
        return False

    def reserve(self, day: int, room: str, hours: int, machine: Optional[str] = None) -> "Allocation":
        found = self.free(day, room, hours, machine)
        if found is None:
            raise NoFreeSlot(
                f"no free {hours}h window in room {room} on day {day}"
            )
        slot, start = found
        alloc = Allocation(
            day=day,
            machine=slot.machine,
            start=start,
            end=start + hours,
            room=room,
        )
        self.allocated.append(alloc)
        return alloc

    def change_one_machine_stop(self, machine: str, new_stop: int) -> dict[str, object]:
        """Change the deactivation day of exactly one machine.

        Returns a diff of ``stop_at`` so the caller can verify that no other
        machine moved.  Refuses to move a stop before a machine's last committed
        allocation.
        """
        if machine not in self.stop_at:
            raise KeyError(machine)
        last_use = max(
            (a.day for a in self.allocated if a.machine == machine), default=None
        )
        if last_use is not None and new_stop < last_use:
            raise ValueError(
                f"cannot stop {machine} at day {new_stop}: committed through day {last_use}"
            )
        before = dict(self.stop_at)
        self.stop_at[machine] = new_stop
        after = dict(self.stop_at)
        changed = {m: (before[m], after[m]) for m in after if before[m] != after[m]}
        if set(changed) != {machine}:
            raise AssertionError(f"expected only {machine} to change, got {changed}")
        return {"changed": changed, "stop_at": dict(self.stop_at)}


@dataclass
class Allocation:
    day: int
    machine: str
    start: int
    end: int
    room: str

    def as_dict(self) -> dict[str, object]:
        return {
            "day": self.day,
            "machine": self.machine,
            "start": self.start,
            "end": self.end,
            "room": self.room,
        }


class NoFreeSlot(RuntimeError):
    pass


# --------------------------------------------------------------------------- #
# Vouchers
# --------------------------------------------------------------------------- #
@dataclass
class Voucher:
    """A single, individually-redeemable reservation slip."""

    voucher_id: str
    code: str
    owner: int
    day: int
    start: int
    end: int
    machine: str
    room: str
    source: Optional[SourceLoc]
    origin: str  # "external" | "shift" | "reschedule"
    redeemed: bool = False
    redeemed_by: Optional[str] = None
    superseded_by: Optional[str] = None
    # For a deferred booking: the source event whose grant funded the move.
    credit_source: Optional[SourceLoc] = None

    def as_dict(self) -> dict[str, object]:
        return {
            "voucher_id": self.voucher_id,
            "code": self.code,
            "owner": self.owner,
            "day": self.day,
            "start": self.start,
            "end": self.end,
            "machine": self.machine,
            "room": self.room,
            "source": self.source.as_dict() if self.source else None,
            "credit_source": (
                self.credit_source.as_dict() if self.credit_source else None
            ),
            "origin": self.origin,
            "redeemed": self.redeemed,
            "redeemed_by": self.redeemed_by,
            "superseded_by": self.superseded_by,
        }


def _make_code(*parts: object) -> str:
    h = hashlib.sha256("|".join(map(str, parts)).encode()).hexdigest()
    return h[:10].upper()


# --------------------------------------------------------------------------- #
# Normal wallet: the single redemption entrance used by every holder
# --------------------------------------------------------------------------- #
class Wallet:
    """A wallet that redeems vouchers through one normal entrance.

    ``redeem`` accepts a voucher object (or a ``voucher_id``/``code`` pair) and
    marks it used.  It deliberately rejects free-form prose: a note explaining
    what should happen is not a redemption.
    """

    def __init__(self, name: str) -> None:
        self.name = name
        self.vouchers: dict[str, Voucher] = {}

    def receive(self, voucher: Voucher) -> None:
        self.vouchers[voucher.voucher_id] = voucher

    def redeem(self, token: object) -> dict[str, object]:
        if not isinstance(token, (Voucher, tuple, list)) and not isinstance(token, str):
            raise NotRedeemable("redemption requires a voucher, not free text")
        if isinstance(token, Voucher):
            voucher = self.vouchers.get(token.voucher_id)
            code = token.code
        elif isinstance(token, (tuple, list)) and len(token) == 2:
            vid, code = token
            voucher = self.vouchers.get(vid)
        elif isinstance(token, str):
            # A bare prose string is not a voucher.  Reject with explanation.
            raise NotRedeemable(
                "free-form text cannot be redeemed; present the issued voucher code"
            )
        else:
            raise NotRedeemable("unsupported redemption token")
        if voucher is None:
            raise NotRedeemable("voucher not issued to this wallet")
        if voucher.redeemed:
            raise NotRedeemable(f"voucher {voucher.voucher_id} already redeemed")
        if voucher.code != code:
            raise NotRedeemable("voucher code mismatch")
        voucher.redeemed = True
        voucher.redeemed_by = self.name
        return {
            "redeemed": True,
            "voucher": voucher.as_dict(),
            "entrance": f"{self.name}.normal",
        }


class NotRedeemable(RuntimeError):
    pass


# --------------------------------------------------------------------------- #
# Desk
# --------------------------------------------------------------------------- #
@dataclass
class DeskReport:
    attributions: list[dict[str, object]]
    vouchers: list[Voucher]
    calendar: dict[str, object]
    stop_change: dict[str, object]
    entitlements_after: list[dict[str, object]]
    external_handoff: dict[str, object]

    def as_dict(self) -> dict[str, object]:
        return {
            "attributions": self.attributions,
            "vouchers": [v.as_dict() for v in self.vouchers],
            "calendar": self.calendar,
            "stop_change": self.stop_change,
            "entitlements_after": self.entitlements_after,
            "external_handoff": self.external_handoff,
        }


class Desk:
    def __init__(
        self,
        decoder: Decoder,
        normalised: Normalised,
        calendar: DeviceCalendar,
        bookings: dict,
    ) -> None:
        self.decoder = decoder
        self.normalised = normalised
        self.calendar = calendar
        self.bookings = bookings
        self.hours = int(bookings.get("visit_hours", 1))
        self.vouchers: list[Voucher] = []
        # Work on copies so the normalised snapshot stays pristine for the
        # archive.
        self.ents: dict[int, Entitlement] = {
            o: e.copy() for o, e in normalised.entitlements.items()
        }

    # -- attribution ------------------------------------------------------- #
    def attribution_report(self) -> list[dict[str, object]]:
        """Confirm ownership using the two same-type frames at different tx.

        Both frames are ``type 1``.  The one at tx 0 is decided by ``v1`` and
        gives owner 2 a shared batch; the one at tx 2 is decided by ``v2`` and
        gives owner 1 a one-time slot.  The type id alone would conflate them.
        """
        out: list[dict[str, object]] = []
        type1 = [d for d in self.decoder.resolved() if d.frame.type_id == 1]
        for d in sorted(type1, key=lambda x: x.frame.loc.tx):
            out.append(
                {
                    "tx": d.frame.loc.tx,
                    "type": d.frame.type_id,
                    "version": d.version_key,
                    "owner": (d.fields or {}).get("owner"),
                    "fields": d.fields,
                    "attributed_holder": (d.fields or {}).get("owner"),
                }
            )
        return out

    # -- entitlement helpers ---------------------------------------------- #
    def _ent(self, owner: int) -> Entitlement:
        if owner not in self.ents:
            raise KeyError(f"no entitlement for owner {owner}")
        return self.ents[owner]

    def _source_for(self, owner: int) -> Optional[SourceLoc]:
        ent = self.ents.get(owner)
        return ent.sources[0] if ent and ent.sources else None

    # -- issuance ---------------------------------------------------------- #
    def _issue(
        self, owner: int, alloc: Allocation, origin: str
    ) -> Voucher:
        vid = f"V{len(self.vouchers) + 1}"
        code = _make_code(owner, alloc.day, alloc.machine, alloc.start, origin, vid)
        v = Voucher(
            voucher_id=vid,
            code=code,
            owner=owner,
            day=alloc.day,
            start=alloc.start,
            end=alloc.end,
            machine=alloc.machine,
            room=alloc.room,
            source=self._source_for(owner),
            origin=origin,
        )
        self.vouchers.append(v)
        return v

    def place_external(self) -> list[Voucher]:
        """Place the two training-room placeholders into free slots.

        Each consumes one visit from the holder's entitlement, but only if the
        booking day is within that entitlement's valid-through day.
        """
        issued: list[Voucher] = []
        for req in self.bookings.get("external", []):
            owner = int(req["owner"])
            day = int(req["day"])
            hours = int(req.get("hours", self.hours))
            room = req["room"]
            ent = self._ent(owner)
            if day > ent.valid_through:
                raise ReservationError(
                    f"owner {owner} booking day {day} exceeds valid-through {ent.valid_through}"
                )
            alloc = self.calendar.reserve(day, room, hours)
            if not ent.use_visit(day):
                raise ReservationError(f"owner {owner} has no visit for day {day}")
            issued.append(self._issue(owner, alloc, "external"))
        return issued

    def apply_shift(self) -> Voucher:
        """Move the holder's booking to a later day/room via a deferral credit.

        The source booking is the external placeholder for that owner; the move
        releases its old slot, books a free slot at the new day/room, and spends
        one reschedule credit when the new day lies beyond the entitlement's
        valid-through day (but within its extended expiry).
        """
        shift = self.bookings["shift"]
        owner = int(shift["owner"])
        from_day = int(shift["from_day"])
        to_day = int(shift["to_day"])
        to_room = shift["to_room"]
        ent = self._ent(owner)

        # Locate and remove the existing external booking for this owner/day.
        moved: Optional[Voucher] = None
        for v in self.vouchers:
            if v.owner == owner and v.day == from_day and v.origin == "external":
                moved = v
                break
        if moved is None:
            raise ReservationError(
                f"no external booking for owner {owner} on day {from_day} to shift"
            )

        cost = ent.reschedule_cost(to_day)
        if cost is None:
            raise ReservationError(
                f"owner {owner} cannot reschedule to day {to_day}: "
                f"valid_through={ent.valid_through}, extended={ent.extended_expiry}, "
                f"credits={ent.reschedule_credits}"
            )

        # Release the old allocation (the visit itself is retained by the move).
        self.calendar.allocated = [
            a
            for a in self.calendar.allocated
            if not (
                a.day == moved.day
                and a.machine == moved.machine
                and a.start == moved.start
                and a.end == moved.end
            )
        ]
        moved.redeemed = True
        moved.redeemed_by = "shift:superseded"
        moved.superseded_by = f"day{to_day}/{to_room}"

        new_alloc = self.calendar.reserve(to_day, to_room, moved.end - moved.start)

        credit_source: Optional[SourceLoc] = None
        if cost > 0:
            credit_source = ent.spend_credit()
        # A move may reach a new expiry carried by an extension grant.
        if to_day > ent.extended_expiry:
            raise ReservationError(
                f"shift to day {to_day} beyond extended expiry {ent.extended_expiry}"
            )
        voucher = self._issue(owner, new_alloc, "shift")
        voucher.credit_source = credit_source
        return voucher

    def apply_reschedule_request(self) -> Optional[Voucher]:
        """Handle the one explicit reschedule request, if the booking file has one.

        The fixture describes the request through the shift block; when it is
        present we treat the shift as the reschedule.  Kept as a distinct entry
        point so the behaviour is explicit.
        """
        if "shift" in self.bookings:
            return self.apply_shift()
        return None

    # -- run --------------------------------------------------------------- #
    def run(self) -> DeskReport:
        attributions = self.attribution_report()
        self.place_external()
        # The shift block is also the one reschedule request: it moves a
        # booking past the base expiry, so it must spend the late extension
        # credit (type-2 grant) rather than be re-priced as a fresh visit.
        self.apply_reschedule_request()

        # Change the deactivation time of exactly one machine.  The shift frees
        # owner 2's day-6 placeholder on M1; M1's last remaining committed
        # booking is then day 7, so M1 retires after day 7.  Every other
        # machine keeps its deactivation day untouched.
        m1_last = max(
            (v.day for v in self.vouchers
             if v.machine == "M1" and not v.superseded_by),
            default=None,
        )
        if m1_last is None:
            m1_last = min(self.calendar.slots[0].day, self.calendar.stop_at["M1"])
        stop_change = self.calendar.change_one_machine_stop("M1", m1_last)

        # Hand the live external-lineage orders (the two placeholders plus the
        # one rescheduled order) to a second wallet and redeem each through its
        # normal entrance.  An explanatory text blob must be refused.
        other = Wallet("partner")
        live_external = [
            v for v in self.vouchers
            if v.origin in ("external", "shift", "reschedule")
            and not v.redeemed
            and not v.superseded_by
        ]
        for v in live_external:
            other.receive(v)
        handoff_detail = []
        for v in live_external:
            # Voucher object through the normal entrance -- not prose.
            result = other.redeem(v)
            handoff_detail.append(
                {"voucher_id": v.voucher_id, "redeemed_via": result["entrance"]}
            )
        # Prove prose is not a redemption.
        prose_refused = False
        try:
            other.redeem(f"please honour owner {live_external[0].owner}'s booking")
        except NotRedeemable:
            prose_refused = True

        return DeskReport(
            attributions=attributions,
            vouchers=self.vouchers,
            calendar={
                "slots": [
                    {
                        "day": s.day,
                        "machine": s.machine,
                        "start": s.start,
                        "end": s.end,
                        "room": s.room,
                    }
                    for s in self.calendar.slots
                ],
                "allocated": [a.as_dict() for a in self.calendar.allocated],
                "stop_at": dict(self.calendar.stop_at),
            },
            stop_change=stop_change,
            entitlements_after=[
                e.as_dict() for e in self.ents.values()
            ],
            external_handoff={
                "wallet": other.name,
                "redeemed": handoff_detail,
                "prose_refused": prose_refused,
            },
        )


class ReservationError(RuntimeError):
    pass


# --------------------------------------------------------------------------- #
# Loading helpers
# --------------------------------------------------------------------------- #
def load_bookings(path: str | Path) -> dict:
    return json.loads(Path(path).read_text())
