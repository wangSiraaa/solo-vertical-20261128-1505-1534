"""Frame-level primitives.

Everything in this system is addressed by *original* frame numbers, never by
timecode.  A frame of one reel is never interchangeable with the frame that
happens to sit under the same timecode on another reel.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from fractions import Fraction
from typing import Mapping, Optional, Union


def to_rate(value: Union[int, float, str, Fraction]) -> Fraction:
    """Normalize a target-frames-per-original-frame rate.

    ``2`` means each original frame occupies two consecutive target frames
    (slow motion); ``"1/2"`` means two original frames share one target frame
    (a segment shrunk to half its length).  The rate must be positive.
    """

    if isinstance(value, Fraction):
        rate = value
    elif isinstance(value, str):
        rate = Fraction(value)
    else:
        rate = Fraction(value).limit_denominator(1000)
    if rate <= 0:
        raise ValueError(f"rate must be positive, got {value!r}")
    return rate


def rate_to_str(rate: Fraction) -> str:
    return f"{rate.numerator}/{rate.denominator}"


def rate_from_str(text: str) -> Fraction:
    return to_rate(text)


@dataclass(frozen=True, order=True)
class FrameRange:
    """Half-open frame range ``[start, end)``.

    Subtitle cues, edit segments and screening windows are all expressed with
    half-open ranges so that lengths and hand-off boundaries are unambiguous.
    """

    start: int
    end: int

    def __post_init__(self) -> None:
        if self.start < 0:
            raise ValueError(f"negative frame start: {self.start}")
        if self.end < self.start:
            raise ValueError(f"inverted frame range: {self.start}..{self.end}")

    @property
    def length(self) -> int:
        return self.end - self.start

    @property
    def is_empty(self) -> bool:
        return self.end == self.start

    def contains(self, frame: int) -> bool:
        return self.start <= frame < self.end

    def contains_range(self, other: "FrameRange") -> bool:
        return self.start <= other.start and other.end <= self.end

    def overlaps(self, other: "FrameRange") -> bool:
        return self.start < other.end and other.start < self.end

    def intersection(self, other: "FrameRange") -> Optional["FrameRange"]:
        start = max(self.start, other.start)
        end = min(self.end, other.end)
        return FrameRange(start, end) if start < end else None

    def to_dict(self) -> dict:
        return {"start": self.start, "end": self.end}

    @classmethod
    def from_dict(cls, data: Mapping) -> "FrameRange":
        return cls(int(data["start"]), int(data["end"]))


def frame_to_timecode(frame: int, fps: int = 24) -> str:
    """Convert an absolute frame number to an SRT-style timecode."""

    if fps <= 0:
        raise ValueError("fps must be positive")
    total_ms = round(frame * 1000.0 / fps)
    hours, rem = divmod(total_ms, 3_600_000)
    minutes, rem = divmod(rem, 60_000)
    seconds, millis = divmod(rem, 1_000)
    return f"{hours:02d}:{minutes:02d}:{seconds:02d},{millis:03d}"


@dataclass(frozen=True)
class SourceReel:
    """A real reel of original material.

    ``frames`` holds the actual frame payloads.  The fingerprint therefore
    changes if a venue modifies the source material, which is what lets a
    pre-computed release kit notice that it has gone stale.
    """

    reel_id: str
    frames: tuple[bytes, ...]

    def __post_init__(self) -> None:
        if not self.reel_id:
            raise ValueError("reel_id must not be empty")
        object.__setattr__(self, "frames", tuple(self.frames))
        for index, frame in enumerate(self.frames):
            if not isinstance(frame, (bytes, bytearray)):
                raise TypeError(f"frame {index} of reel {self.reel_id} is not bytes")

    @property
    def frame_count(self) -> int:
        return len(self.frames)

    @property
    def full_range(self) -> FrameRange:
        return FrameRange(0, self.frame_count)

    def frame_hash(self, frame: int) -> str:
        if not self.full_range.contains(frame):
            raise IndexError(f"frame {frame} outside reel {self.reel_id}")
        return hashlib.sha256(self.frames[frame]).hexdigest()

    @property
    def fingerprint(self) -> str:
        digest = hashlib.sha256()
        digest.update(b"reel\0")
        digest.update(self.reel_id.encode("utf-8"))
        digest.update(b"\0")
        for frame in self.frames:
            digest.update(hashlib.sha256(frame).digest())
        return digest.hexdigest()


@dataclass(frozen=True)
class CompositionEntry:
    """One span of the *actual* edited sample film.

    ``src`` is a range of original frames of ``source_id``.  ``rate`` is the
    number of target frames each original frame occupies:

    * ``2``     -> each original frame spread over two consecutive target
      frames (slow motion),
    * ``1``     -> real time,
    * ``"1/2"`` -> a segment shrunk to half its length, two original frames
      per target frame.

    The original span length must produce a whole number of target frames.
    """

    source_id: str
    src: FrameRange
    rate: Union[int, str, Fraction] = 1

    def __post_init__(self) -> None:
        normalized = to_rate(self.rate)
        object.__setattr__(self, "rate", normalized)
        target_frames = self.src.length * normalized
        if target_frames.denominator != 1:
            raise ValueError(
                f"composition {self.source_id}{self.src.to_dict()} at rate "
                f"{rate_to_str(normalized)} produces a fractional target length "
                f"({target_frames}); the target span must be a whole number of frames"
            )

    @property
    def target_length(self) -> int:
        return int(self.src.length * self.rate)

    def to_dict(self) -> dict:
        return {
            "source_id": self.source_id,
            "src": self.src.to_dict(),
            "rate": rate_to_str(self.rate),
        }


@dataclass(frozen=True)
class Timetable:
    """The real, physical timetable of the sample film that was delivered.

    This is the ground truth against which a signed manifest is checked.  It
    is deliberately separate from the manifest: the chain only ever stores what
    the distributor signed, while the index checks that against real material.
    """

    reels: Mapping[str, SourceReel]
    composition: tuple[CompositionEntry, ...]

    def __post_init__(self) -> None:
        object.__setattr__(self, "reels", dict(self.reels))
        object.__setattr__(self, "composition", tuple(self.composition))
        for entry in self.composition:
            reel = self.reels.get(entry.source_id)
            if reel is None:
                raise ValueError(f"composition references unknown reel {entry.source_id!r}")
            if not reel.full_range.contains_range(entry.src):
                raise ValueError(
                    f"composition range {entry.src} outside reel {entry.source_id!r} "
                    f"({reel.frame_count} frames)"
                )

    @property
    def target_length(self) -> int:
        return sum(entry.target_length for entry in self.composition)

    @property
    def used_source_ids(self) -> tuple[str, ...]:
        seen: list[str] = []
        for entry in self.composition:
            if entry.source_id not in seen:
                seen.append(entry.source_id)
        return tuple(seen)

    @property
    def fingerprint(self) -> str:
        payload = {
            "reels": {
                reel_id: self.reels[reel_id].fingerprint
                for reel_id in sorted(self.reels)
            },
            "composition": [entry.to_dict() for entry in self.composition],
        }
        return hashlib.sha256(_canonical_bytes(payload)).hexdigest()

    def reel_fingerprints(self) -> dict[str, str]:
        return {
            source_id: self.reels[source_id].fingerprint
            for source_id in self.used_source_ids
        }


def _canonical_bytes(payload: Mapping) -> bytes:
    return json.dumps(
        payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False
    ).encode("utf-8")


def build_synthetic_reel(reel_id: str, frame_count: int, *, marker: str = "") -> SourceReel:
    """Helper used by tests/demos to make real frame payloads."""

    tag = marker or reel_id
    return SourceReel(
        reel_id=reel_id,
        frames=tuple(f"{tag}:frame:{i}".encode("utf-8") for i in range(frame_count)),
    )
