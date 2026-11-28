"""Core data types for the reservation-market decoder and wallet desk.

The exercise hinges on a few invariants that are encoded here explicitly:

* An event's meaning is fixed by the dictionary *in force at its location*
  ``(block, tx)`` -- not by the address, not by the event type number, and not
  by "the newest dictionary we happen to hold".  Two frames can share the same
  address ``R`` and the same type id ``1`` and still mean different things
  because they sit at different transaction numbers around an upgrade boundary.
* Once an event has been decided its meaning is frozen.  A dictionary that
  arrives late may resolve fragments that were previously *unresolved*, but it
  may never re-interpret an already-decided event.
* Different contract generations normalise to a single entitlement shape that a
  wallet can consume directly, while still remembering the source location of
  every entitlement movement.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Optional


# --------------------------------------------------------------------------- #
# Locations and dictionary
# --------------------------------------------------------------------------- #
@dataclass(frozen=True, order=True)
class SourceLoc:
    """Where a frame was observed on chain: block, transaction, address, offset."""

    block: int
    tx: int
    addr: str
    offset: int

    @property
    def block_tx(self) -> tuple[int, int]:
        return (self.block, self.tx)

    def as_dict(self) -> dict[str, Any]:
        return {
            "block": self.block,
            "tx": self.tx,
            "addr": self.addr,
            "offset": self.offset,
        }


@dataclass(frozen=True)
class DictVersion:
    """One generation of the contract dictionary.

    ``origin`` is the inclusive ``(block, tx)`` from which the version applies.
    ``types`` maps an event type id to the ordered tuple of field names.  The
    number of field names is what makes a frame "match" (a nonmatching length
    stays unresolved).
    """

    key: str
    from_block: int
    from_tx: int
    types: dict[int, tuple[str, ...]]

    @property
    def origin(self) -> tuple[int, int]:
        return (self.from_block, self.from_tx)

    def applies_at(self, loc: SourceLoc) -> bool:
        return self.origin <= loc.block_tx

    def expected_fields(self, type_id: int) -> Optional[tuple[str, ...]]:
        return self.types.get(type_id)


# --------------------------------------------------------------------------- #
# Frames
# --------------------------------------------------------------------------- #
@dataclass
class RawFrame:
    """A single length-prefixed frame carved out of the stream.

    Wire layout: ``u8 type``, ``u8 payload bytes``, then ``payload//4`` big
    endian u32 words.  The frame's byte length on the wire is ``2 + payload``.
    """

    loc: SourceLoc
    type_id: int
    payload: bytes
    words: tuple[int, ...]

    @property
    def payload_bytes(self) -> int:
        return len(self.payload)

    @property
    def word_count(self) -> int:
        return len(self.words)

    @property
    def byte_len(self) -> int:
        return 2 + self.payload_bytes

    @property
    def is_word_aligned(self) -> bool:
        return self.payload_bytes % 4 == 0


# --------------------------------------------------------------------------- #
# Decided events
# --------------------------------------------------------------------------- #
UNRESOLVED = "unresolved"
RESOLVED = "resolved"


@dataclass
class EventDecision:
    """The (possibly still pending) interpretation of one frame."""

    frame: RawFrame
    status: str = UNRESOLVED
    version_key: Optional[str] = None
    fields: Optional[dict[str, int]] = None
    # A decision is frozen the first time it resolves; it is never rewritten.
    frozen: bool = False

    @property
    def offset(self) -> int:
        return self.frame.loc.offset

    def as_dict(self) -> dict[str, Any]:
        return {
            "offset": self.frame.loc.offset,
            "loc": self.frame.loc.as_dict(),
            "type": self.frame.type_id,
            "payload_bytes": self.frame.payload_bytes,
            "words": list(self.frame.words),
            "status": self.status,
            "version": self.version_key,
            "fields": self.fields,
            "frozen": self.frozen,
        }


# --------------------------------------------------------------------------- #
# Unified entitlements
# --------------------------------------------------------------------------- #
# Reschedule policies.  The old generation lets a shared batch move between
# valid days for free ("within_expiry"); the new generation makes every move of
# a one-time slot spend a deferral credit ("consumes_credit").
WITHIN_EXPIRY = "within_expiry"
CONSUMES_CREDIT = "consumes_credit"


@dataclass
class Entitlement:
    """One owner's reserve of reservable visits, normalised across generations.

    ``valid_through`` is the last day the visits may be *used* (inclusive).
    ``extended_expiry`` is the furthest day a *reschedule* can reach when a
    deferral credit is spent (from the new type-2 grant).  ``reschedule_credits``
    counts how many such paid moves remain.
    """

    owner: int
    visits: int
    valid_through: int
    extended_expiry: int
    reschedule_credits: int
    reschedule_mode: str
    sources: list[SourceLoc] = field(default_factory=list)
    # Source locations of the extension grants that funded each deferral
    # credit, so a voucher that spends a credit can point at the exact event
    # (e.g. the late type-2 grant) that authorised it.
    credit_sources: list[SourceLoc] = field(default_factory=list)

    def use_visit(self, day: int) -> bool:
        """Consume one visit at ``day``.  Only days <= valid_through count."""
        if self.visits <= 0 or day > self.valid_through:
            return False
        self.visits -= 1
        return True

    def reschedule_cost(self, to_day: int) -> Optional[int]:
        """Credits required to move an existing visit to ``to_day``.

        Returns 0 for a free move, a positive number for a paid move, or
        ``None`` when the move is not reachable at all.
        """
        if to_day <= self.valid_through:
            if self.reschedule_mode == WITHIN_EXPIRY:
                return 0
            return 1 if self.reschedule_credits > 0 else None
        if to_day <= self.extended_expiry and self.reschedule_credits > 0:
            return 1
        return None

    def as_dict(self) -> dict[str, Any]:
        return {
            "owner": self.owner,
            "visits": self.visits,
            "valid_through": self.valid_through,
            "extended_expiry": self.extended_expiry,
            "reschedule_credits": self.reschedule_credits,
            "reschedule_mode": self.reschedule_mode,
            "sources": [s.as_dict() for s in self.sources],
            "credit_sources": [s.as_dict() for s in self.credit_sources],
        }

    def copy(self) -> "Entitlement":
        return Entitlement(
            owner=self.owner,
            visits=self.visits,
            valid_through=self.valid_through,
            extended_expiry=self.extended_expiry,
            reschedule_credits=self.reschedule_credits,
            reschedule_mode=self.reschedule_mode,
            sources=list(self.sources),
            credit_sources=list(self.credit_sources),
        )

    def spend_credit(self) -> Optional[SourceLoc]:
        """Spend one deferral credit, returning the source that funded it."""
        if self.reschedule_credits <= 0:
            return None
        self.reschedule_credits -= 1
        if self.credit_sources:
            return self.credit_sources.pop(0)
        return None


@dataclass
class ExtensionGrant:
    """A new-generation type-2 grant: extra deferral credits to a new expiry."""

    owner: int
    count: int
    new_expiry: int
    source: SourceLoc

    def as_dict(self) -> dict[str, Any]:
        return {
            "owner": self.owner,
            "count": self.count,
            "new_expiry": self.new_expiry,
            "source": self.source.as_dict(),
        }
