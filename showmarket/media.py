"""The film library and the two kinds of viewing package.

The library independently owns three things the delivery rules must respect:

* **clip substitution** -- a segment may list several clips; a more general
  "safety" clip can stand in when the specific one is out of stock;
* **opening dependency** -- a segment may declare ``depends_on`` another
  segment (normally the opening); it cannot be played unless that dependency is
  in the playlist;
* **live stock** -- a clip may be on hand only for some outcomes
  (``stock_atoms``); outside them it is simply absent.

Two package modes are supported for a view order backed by a position:

``finished``
    A finished package only opens once *all* conditions are decided and the
    order holds the realized outcome.  It delivers the matching material for
    the final state in one shipment.

``reservation``
    A reservation package ships progressively as conditions get decided.  It
    first ships the material common to every outcome still possible for the
    order; variants the order does not cover are never shipped and stay in the
    library.

Once both conditions are decided and the order holds complete viewing rights,
both modes resolve to the *same* full playlist, so either package can be
played.  See :func:`deliver`.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Iterable, Optional

from .outcomes import ATOMS, UNIVERSE, right_id


class MediaError(Exception):
    pass


@dataclass(frozen=True)
class Clip:
    clip_id: str
    segment_id: str
    content: str
    variant_atoms: frozenset
    in_stock: bool = True
    stock_atoms: Optional[frozenset] = None  # live stock: present only here

    def variant_ok(self, atoms: frozenset) -> bool:
        """Clip's content is correct for *all* of ``atoms``."""
        return atoms <= self.variant_atoms

    def stocked(self, atoms: frozenset) -> bool:
        """Physically present for *all* of ``atoms``."""
        if not self.in_stock:
            return False
        if self.stock_atoms is not None and not atoms <= self.stock_atoms:
            return False
        return True


@dataclass
class Segment:
    segment_id: str
    role: str
    applies_to: frozenset = UNIVERSE
    depends_on: Optional[str] = None
    clips: list = field(default_factory=list)

    def specific_clip(self, atom) -> Optional[Clip]:
        """The most specific clip whose variant covers ``atom``."""
        cands = [c for c in self.clips if atom in c.variant_atoms]
        if not cands:
            return None
        cands.sort(key=lambda c: (len(c.variant_atoms), self.clips.index(c)))
        return cands[0]


@dataclass
class PlaylistEntry:
    segment_id: str
    role: str
    clip_id: str
    content: str
    substituted: bool
    variant_atoms: frozenset


@dataclass
class Omission:
    segment_id: str
    role: str
    reason: str


@dataclass
class Playlist:
    mode: str
    coverage: frozenset
    entries: list = field(default_factory=list)
    omissions: list = field(default_factory=list)
    order_id: Optional[str] = None

    @property
    def playable(self) -> bool:
        return bool(self.entries)

    @property
    def clip_ids(self) -> list:
        return [e.clip_id for e in self.entries]

    def as_dict(self) -> dict:
        return {
            "order_id": self.order_id,
            "mode": self.mode,
            "coverage": sorted(right_id({a}) for a in self.coverage),
            "playable": self.playable,
            "entries": [
                {
                    "segment": e.segment_id,
                    "role": e.role,
                    "clip": e.clip_id,
                    "content": e.content,
                    "substituted": e.substituted,
                }
                for e in self.entries
            ],
            "omissions": [
                {"segment": o.segment_id, "role": o.role, "reason": o.reason}
                for o in self.omissions
            ],
        }


class MediaLibrary:
    def __init__(self) -> None:
        self.segments: dict[str, Segment] = {}

    # -- construction -----------------------------------------------------
    def add_segment(
        self,
        segment_id: str,
        role: str,
        applies_to: Iterable = UNIVERSE,
        depends_on: Optional[str] = None,
    ) -> Segment:
        if segment_id in self.segments:
            raise MediaError(f"duplicate segment {segment_id!r}")
        if depends_on is not None and depends_on not in self.segments:
            raise MediaError(f"{segment_id!r} depends on unknown {depends_on!r}")
        seg = Segment(
            segment_id=segment_id,
            role=role,
            applies_to=frozenset(applies_to),
            depends_on=depends_on,
        )
        self.segments[segment_id] = seg
        return seg

    def add_clip(
        self,
        segment_id: str,
        clip_id: str,
        content: str,
        variant_atoms: Iterable = UNIVERSE,
        in_stock: bool = True,
        stock_atoms: Optional[Iterable] = None,
    ) -> Clip:
        seg = self.segments.get(segment_id)
        if seg is None:
            raise MediaError(f"unknown segment {segment_id!r}")
        clip = Clip(
            clip_id=clip_id,
            segment_id=segment_id,
            content=content,
            variant_atoms=frozenset(variant_atoms),
            in_stock=in_stock,
            stock_atoms=frozenset(stock_atoms) if stock_atoms is not None else None,
        )
        seg.clips.append(clip)
        return clip

    def set_stock(self, clip_id: str, in_stock: bool) -> None:
        for seg in self.segments.values():
            for i, c in enumerate(seg.clips):
                if c.clip_id == clip_id:
                    seg.clips[i] = Clip(
                        clip_id=c.clip_id,
                        segment_id=c.segment_id,
                        content=c.content,
                        variant_atoms=c.variant_atoms,
                        in_stock=in_stock,
                        stock_atoms=c.stock_atoms,
                    )
                    return
        raise MediaError(f"unknown clip {clip_id!r}")

    # -- entitlement (pure ledger/position view, ignores physical stock) ---
    def entitled_for_outcome(self, atom) -> dict:
        """``{segment_id: clip_id-or-None}`` the holder of ``atom`` may claim."""
        out: dict[str, Optional[str]] = {}
        for seg in self.segments.values():
            if atom not in seg.applies_to:
                continue
            c = seg.specific_clip(atom)
            out[seg.segment_id] = c.clip_id if c else None
        return out

    def claimable(self, atoms: Iterable) -> set:
        """All clip ids reachable from any outcome in ``atoms``.

        This answers "which shots can the holder still claim" for a position:
        the union over the still-owned outcomes of each segment's specific
        variant.
        """
        out: set = set()
        for atom in atoms:
            for clip_id in self.entitled_for_outcome(atom).values():
                if clip_id is not None:
                    out.add(clip_id)
        return out

    # -- playable plan (stock, dependency, substitution) ------------------
    def plan(
        self,
        atoms_to_cover: Iterable,
        mode: str,
        order_id: Optional[str] = None,
    ) -> Playlist:
        coverage = frozenset(atoms_to_cover)
        if not coverage:
            raise MediaError("cannot plan for an empty outcome set")

        resolved: dict[str, dict] = {}

        def resolve(seg_id: str, stack: tuple) -> dict:
            if seg_id in resolved:
                return resolved[seg_id]
            if seg_id in stack:
                raise MediaError(f"dependency cycle at {seg_id!r}")
            seg = self.segments[seg_id]
            if not (coverage <= seg.applies_to):
                r = {"included": False, "reason": "not part of the show for these outcomes"}
                resolved[seg_id] = r
                return r
            if seg.depends_on is not None:
                dep = resolve(seg.depends_on, stack + (seg_id,))
                if not dep["included"]:
                    r = {
                        "included": False,
                        "reason": f"opening/dependency {seg.depends_on!r} unavailable",
                    }
                    resolved[seg_id] = r
                    return r
            cands = [c for c in seg.clips if c.variant_ok(coverage)]
            cands.sort(key=lambda c: (len(c.variant_atoms), seg.clips.index(c)))
            if not cands:
                r = {
                    "included": False,
                    "reason": "no clip covers every remaining outcome",
                }
                resolved[seg_id] = r
                return r
            desired = cands[0]
            chosen = next((c for c in cands if c.stocked(coverage)), None)
            if chosen is None:
                r = {"included": False, "reason": "all matching clips out of stock"}
                resolved[seg_id] = r
                return r
            r = {
                "included": True,
                "clip": chosen,
                "desired": desired,
                "substituted": chosen.clip_id != desired.clip_id,
            }
            resolved[seg_id] = r
            return r

        playlist = Playlist(mode=mode, coverage=coverage, order_id=order_id)
        for seg_id in self.segments:
            r = resolve(seg_id, ())
            seg = self.segments[seg_id]
            if r["included"]:
                c = r["clip"]
                playlist.entries.append(
                    PlaylistEntry(
                        segment_id=seg_id,
                        role=seg.role,
                        clip_id=c.clip_id,
                        content=c.content,
                        substituted=r["substituted"],
                        variant_atoms=c.variant_atoms,
                    )
                )
            else:
                playlist.omissions.append(
                    Omission(segment_id=seg_id, role=seg.role, reason=r["reason"])
                )
        return playlist


# ---------------------------------------------------------------------------
# delivery rules for the two package modes
# ---------------------------------------------------------------------------


class OrderError(Exception):
    """Base error for view orders."""


class PackageClosed(OrderError):
    """A finished package was requested before all conditions were decided."""


class NotEntitled(OrderError):
    """The order does not hold the outcome(s) required to play."""


@dataclass(frozen=True)
class Order:
    order_id: str
    owner: str
    mode: str  # "finished" | "reservation"
    position: frozenset


def make_order(order_id: str, owner: str, mode: str, position: Iterable) -> Order:
    if mode not in ("finished", "reservation"):
        raise OrderError(f"unknown mode {mode!r}")
    pos = frozenset(position)
    if not pos:
        raise OrderError("an order must be backed by at least one outcome")
    return Order(order_id=order_id, owner=owner, mode=mode, position=pos)


def deliver(library: MediaLibrary, order: Order, events) -> Playlist:
    """Produce the shipment for ``order`` given the current event state.

    ``finished`` opens only once both conditions are decided *and* the order
    holds the realized outcome, then ships the full final-state material.

    ``reservation`` ships what is common to every outcome still possible for
    the order -- progressively, and with uncovered variants left in the
    library.  At settlement this equals the finished shipment.
    """
    possible = events.possible()
    remaining = order.position & possible

    if order.mode == "finished":
        if not events.settled:
            raise PackageClosed(
                "finished package opens only after both conditions are decided"
            )
        final = events.final
        assert final is not None
        if final not in order.position:
            raise NotEntitled(
                f"order {order.order_id!r} does not hold realized outcome A{final[0]}B{final[1]}"
            )
        return library.plan({final}, mode="finished", order_id=order.order_id)

    # reservation
    if not remaining:
        raise NotEntitled(
            f"order {order.order_id!r} has no outcome left consistent with the events"
        )
    return library.plan(remaining, mode="reservation", order_id=order.order_id)


def covering_atoms(library: MediaLibrary, clip_ids: Iterable) -> frozenset:
    """Union of variant coverage of the given clips (helper for reporting)."""
    wanted = set(clip_ids)
    out = frozenset()
    for seg in library.segments.values():
        for c in seg.clips:
            if c.clip_id in wanted:
                out |= c.variant_atoms
    return out


__all__ = [
    "ATOMS",
    "UNIVERSE",
    "Clip",
    "Segment",
    "Playlist",
    "PlaylistEntry",
    "Omission",
    "MediaLibrary",
    "MediaError",
    "Order",
    "OrderError",
    "PackageClosed",
    "NotEntitled",
    "make_order",
    "deliver",
    "covering_atoms",
]
