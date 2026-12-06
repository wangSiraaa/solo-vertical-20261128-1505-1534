"""Edit mapping between original frames and a target cut.

A mapping is authoritative at its endpoints only: it says nothing about the
frames between two discontinuous endpoints.  Every gap is therefore recorded
explicitly as "unknown" and lookups must refuse to interpolate across it.

Rates are rational target-frames-per-original-frame values.  ``2`` means slow
motion (each original frame fills two consecutive target frames); ``"1/2"``
means the segment was shrunk to half its length.
"""

from __future__ import annotations

from dataclasses import dataclass
from fractions import Fraction
from typing import Optional, Union

from .frames import FrameRange, rate_to_str, to_rate


def _ceil(value: Fraction) -> int:
    return -((-value.numerator) // value.denominator)


@dataclass(frozen=True)
class Piece:
    """Contiguous, fully specified run of a mapping.

    Original frames ``[orig.start, orig.end)`` appear in the target at
    ``[target.start, target.end)``.  ``rate`` is target frames per original
    frame.  ``source_id`` is set when the piece maps a different reel.
    """

    orig: FrameRange
    target: FrameRange
    rate: Union[int, str, Fraction] = 1
    source_id: Optional[str] = None

    def __post_init__(self) -> None:
        normalized = to_rate(self.rate)
        object.__setattr__(self, "rate", normalized)
        expected = self.orig.length * normalized
        if expected.denominator != 1 or int(expected) != self.target.length:
            raise ValueError(
                f"piece lengths disagree: orig {self.orig} at rate "
                f"{rate_to_str(normalized)} -> {expected}, target {self.target}"
            )

    def first_target_for(self, orig_frame: int) -> int:
        """First target frame at which ``orig_frame`` appears."""

        if not self.covers_orig(orig_frame):
            raise IndexError(f"original frame {orig_frame} is outside piece {self.orig}")
        offset = Fraction(orig_frame - self.orig.start) * self.rate
        return self.target.start + offset.numerator // offset.denominator

    # Backwards-compatible alias used in tests/older call sites.
    def target_for(self, orig_frame: int) -> int:
        return self.first_target_for(orig_frame)

    def target_span_for(self, src: FrameRange) -> FrameRange:
        """Target span occupied by an original range within this piece.

        Uses floor for the first appearance and ceil for the end so a cue that
        covers even a sub-frame fraction still occupies at least one target
        frame.
        """

        if not (self.orig.start <= src.start and src.end <= self.orig.end):
            raise IndexError(f"range {src} is not inside piece {self.orig}")
        start_off = Fraction(src.start - self.orig.start) * self.rate
        end_off = Fraction(src.end - self.orig.start) * self.rate
        start = self.target.start + start_off.numerator // start_off.denominator
        end = self.target.start + _ceil(end_off)
        if end <= start:
            end = start + 1
        return FrameRange(start, end)

    def orig_for(self, target_frame: int) -> int:
        if not self.covers_target(target_frame):
            raise IndexError(f"target frame {target_frame} is outside piece {self.target}")
        offset = Fraction(target_frame - self.target.start) / self.rate
        return self.orig.start + offset.numerator // offset.denominator

    def covers_orig(self, frame: int) -> bool:
        return self.orig.start <= frame < self.orig.end

    def covers_target(self, frame: int) -> bool:
        return self.target.start <= frame < self.target.end

    def to_dict(self) -> dict:
        return {
            "orig": self.orig.to_dict(),
            "target": self.target.to_dict(),
            "rate": rate_to_str(self.rate),
            "source_id": self.source_id,
        }


@dataclass(frozen=True)
class Gap:
    """A stretch of the film that the mapping does not describe.

    A gap exists between two pieces whose source runs are not contiguous, or
    before the first piece / after the last piece.  Lookups do not fill it.
    """

    orig_after: Optional[int]
    orig_before: Optional[int]
    target: FrameRange

    def to_dict(self) -> dict:
        return {
            "orig_after": self.orig_after,
            "orig_before": self.orig_before,
            "target": self.target.to_dict(),
        }


@dataclass(frozen=True)
class EditMapping:
    pieces: tuple[Piece, ...]
    gaps: tuple[Gap, ...] = ()

    def __post_init__(self) -> None:
        object.__setattr__(
            self, "pieces", tuple(sorted(self.pieces, key=lambda p: p.target.start))
        )
        object.__setattr__(self, "gaps", tuple(self.gaps))
        # Pieces must not overlap in target space, and must not overlap in
        # original space for the same source.
        target_cursor = 0
        for piece in self.pieces:
            if piece.target.start < target_cursor:
                raise ValueError(f"overlapping target pieces at {piece.target}")
            target_cursor = piece.target.end
        per_source: dict[Optional[str], int] = {}
        for piece in sorted(self.pieces, key=lambda p: p.orig.start):
            cursor = per_source.get(piece.source_id, 0)
            if piece.orig.start < cursor:
                raise ValueError(
                    f"overlapping original pieces for {piece.source_id}: {piece.orig}"
                )
            per_source[piece.source_id] = piece.orig.end

    @classmethod
    def from_composition(cls, composition) -> "EditMapping":
        """Build a *partial* mapping from a full composition.

        Useful when a mapping covers only some original ranges.  No gap is
        inferred as "linear"; a discontinuous jump is recorded as an unknown
        gap and the frames strictly between the endpoints are never claimed.
        """

        pieces: list[Piece] = []
        gaps: list[Gap] = []
        cursor = 0
        prev: Optional[Piece] = None
        for entry in composition:
            piece = Piece(
                orig=entry.src,
                target=FrameRange(cursor, cursor + entry.target_length),
                rate=entry.rate,
                source_id=entry.source_id,
            )
            if prev is not None:
                contiguous_source = (
                    prev.source_id == piece.source_id
                    and prev.orig.end == piece.orig.start
                    and prev.rate == piece.rate
                )
                if not contiguous_source:
                    gaps.append(
                        Gap(
                            orig_after=prev.orig.end - 1,
                            orig_before=piece.orig.start,
                            target=FrameRange(piece.target.start, piece.target.start),
                        )
                    )
            pieces.append(piece)
            prev = piece
            cursor = piece.target.end
        return cls(tuple(pieces), tuple(gaps))

    # -- lookups ---------------------------------------------------------

    def _pieces_for(self, source_id: Optional[str]) -> list[Piece]:
        return [
            piece
            for piece in self.pieces
            if source_id is None or piece.source_id == source_id
        ]

    def target_for(self, orig_frame: int, source_id: Optional[str] = None) -> int:
        """First target frame at which ``orig_frame`` of ``source_id`` appears.

        Raises ``LookupError`` if the frame is not described by any piece, so
        callers can never silently interpolate across a gap.
        """

        matches = [
            piece for piece in self._pieces_for(source_id) if piece.covers_orig(orig_frame)
        ]
        if not matches:
            raise LookupError(
                f"original frame {orig_frame} (source {source_id!r}) is not present "
                "in the mapped target version"
            )
        first = min(matches, key=lambda p: p.target.start)
        return first.first_target_for(orig_frame)

    def target_range_for(
        self, orig: FrameRange, source_id: Optional[str] = None
    ) -> FrameRange:
        """Target range covering ``orig`` at its first appearance.

        Refuses any range that is not fully inside one continuous piece.
        """

        pieces = [
            piece
            for piece in self._pieces_for(source_id)
            if piece.orig.start <= orig.start and orig.end <= piece.orig.end
        ]
        if not pieces:
            raise LookupError(
                f"original range {orig} (source {source_id!r}) is not fully mapped "
                "as one continuous run"
            )
        first = min(pieces, key=lambda p: p.target.start)
        return first.target_span_for(orig)

    def orig_for(self, target_frame: int) -> Optional[int]:
        for piece in self.pieces:
            if piece.covers_target(target_frame):
                return piece.orig_for(target_frame)
        return None

    def piece_covering_target(self, target_frame: int) -> Optional[Piece]:
        for piece in self.pieces:
            if piece.covers_target(target_frame):
                return piece
        return None

    def covered_orig_ranges(self, source_id: Optional[str] = None) -> tuple[FrameRange, ...]:
        return tuple(piece.orig for piece in self._pieces_for(source_id))

    def is_fully_covered(self, orig: FrameRange, source_id: Optional[str] = None) -> bool:
        try:
            self.target_range_for(orig, source_id)
        except LookupError:
            return False
        return True

    def to_dict(self) -> dict:
        return {
            "pieces": [piece.to_dict() for piece in self.pieces],
            "gaps": [gap.to_dict() for gap in self.gaps],
        }
