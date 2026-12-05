"""Release kits shipped to the box office alongside the sample film.

A kit freezes, *before* dispatch, the in-reel target position of every cue in
each commonly sold script.  Once frozen it can be rendered locally without any
connection to the master material library, so a venue can hand out drafts on
schedule even after the master library is disconnected.

The freeze is tied to the exact reel fingerprints that were current at build
time.  If a venue later modifies the source reel, the kit is stale and that
venue must wait for an updated supply rather than silently emit wrong frames.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterable, Mapping, Optional

from .cues import CueSheet
from .distribution import VerifiedSegment
from .frames import FrameRange, Timetable


class KitError(Exception):
    pass


class StaleKitError(KitError):
    """The kit no longer matches the venue's actual source reels."""


def _hash(payload) -> str:
    blob = json.dumps(
        payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False
    ).encode("utf-8")
    return hashlib.sha256(blob).hexdigest()


@dataclass(frozen=True)
class FrozenCue:
    cue_id: str
    script_key: str
    source_id: str
    src: FrameRange
    target: FrameRange
    text: str

    def to_dict(self) -> dict:
        return {
            "cue_id": self.cue_id,
            "script_key": self.script_key,
            "source_id": self.source_id,
            "src": self.src.to_dict(),
            "target": self.target.to_dict(),
            "text": self.text,
        }


@dataclass(frozen=True)
class ReleaseKit:
    """A self-contained, pre-frozen subtitle release for one target version.

    It stores absolute target frame positions, so rendering only needs the
    frozen data -- never the source reels or the master library.
    """

    kit_id: str
    target_version: str
    target_fingerprint: str
    reel_fingerprints: Mapping[str, str]
    cues: tuple[FrozenCue, ...]
    tickets: Mapping[str, str] = field(default_factory=dict)

    def __post_init__(self) -> None:
        object.__setattr__(self, "reel_fingerprints", dict(self.reel_fingerprints))
        object.__setattr__(self, "cues", tuple(self.cues))
        object.__setattr__(self, "tickets", dict(self.tickets))

    @property
    def scripts(self) -> tuple[str, ...]:
        return tuple(sorted({cue.script_key for cue in self.cues}))

    def cues_for(self, script_key: str) -> tuple[FrozenCue, ...]:
        return tuple(
            sorted(
                (cue for cue in self.cues if cue.script_key == script_key),
                key=lambda cue: (cue.target.start, cue.cue_id),
            )
        )

    def is_stale_for(self, timetable: Timetable) -> bool:
        """True if the venue's actual source reels no longer match the freeze."""

        actual = timetable.reel_fingerprints()
        for source_id, frozen in self.reel_fingerprints.items():
            if actual.get(source_id) != frozen:
                return True
        return False

    def assert_fresh_for(self, timetable: Timetable) -> None:
        if self.is_stale_for(timetable):
            raise StaleKitError(
                f"release kit {self.kit_id} is stale for target version "
                f"{self.target_version!r}: the source reels were modified; "
                "wait for an updated supply"
            )

    def render(self, script_key: str, *, require_fresh: Optional[Timetable] = None) -> str:
        """Render a script's SRT purely from frozen data (no master library).

        ``require_fresh`` lets a caller assert the kit still matches a venue's
        actual material.  Omitting it renders offline; the caller is
        responsible for having checked freshness when the kit was frozen.
        """

        if require_fresh is not None:
            self.assert_fresh_for(require_fresh)
        cues = self.cues_for(script_key)
        if not cues:
            raise KitError(f"kit {self.kit_id} has no cues for script {script_key!r}")
        blocks = []
        for index, cue in enumerate(cues, start=1):
            start = _timecode(cue.target.start)
            end = _timecode(cue.target.end)
            blocks.append(f"{index}\n{start} --> {end}\n{cue.text}\n")
        return "\n".join(blocks)

    def write(self, directory: Path) -> tuple[str, ...]:
        directory.mkdir(parents=True, exist_ok=True)
        written = []
        for script_key in self.scripts:
            safe = script_key.replace("/", "_")
            path = directory / f"{safe}.srt"
            path.write_text(self.render(script_key), encoding="utf-8")
            written.append(str(path))
        return tuple(written)

    def to_dict(self) -> dict:
        return {
            "kit_id": self.kit_id,
            "target_version": self.target_version,
            "target_fingerprint": self.target_fingerprint,
            "reel_fingerprints": dict(sorted(self.reel_fingerprints.items())),
            "tickets": dict(sorted(self.tickets.items())),
            "cues": [cue.to_dict() for cue in self.cues],
        }


def build_release_kit(
    *,
    kit_id: str,
    target_version: str,
    timetable: Timetable,
    segments: Iterable[VerifiedSegment],
    sheets: Iterable[CueSheet],
    tickets: Optional[Mapping[str, str]] = None,
) -> ReleaseKit:
    """Freeze the in-reel positions of every cue in every supplied sheet.

    ``segments`` must be verified, evidenced segments for ``target_version``.
    Cues whose original range is not inside any verified segment are omitted
    from the kit rather than placed by guesswork.
    """

    segment_list = list(segments)
    frozen: list[FrozenCue] = []
    for sheet in sheets:
        for cue in sheet.cues:
            segment = _segment_for(segment_list, cue.source_id, cue.src)
            if segment is None:
                continue
            target = segment.target_span_for(cue.src)
            frozen.append(
                FrozenCue(
                    cue_id=cue.cue_id,
                    script_key=sheet.script_key,
                    source_id=cue.source_id,
                    src=cue.src,
                    target=target,
                    text=cue.text,
                )
            )

    fingerprints = timetable.reel_fingerprints()
    payload = {
        "kit_id": kit_id,
        "target_version": target_version,
        "target_fingerprint": timetable.fingerprint,
        "reel_fingerprints": dict(sorted(fingerprints.items())),
        "cues": [cue.to_dict() for cue in frozen],
    }
    return ReleaseKit(
        kit_id=kit_id,
        target_version=target_version,
        target_fingerprint=timetable.fingerprint,
        reel_fingerprints=fingerprints,
        cues=tuple(frozen),
        tickets=dict(tickets or {}),
    )


def _segment_for(
    segments: Iterable[VerifiedSegment], source_id: str, src: FrameRange
) -> Optional[VerifiedSegment]:
    for segment in segments:
        if segment.source_id == source_id and segment.src.contains_range(src):
            return segment
    return None


def _timecode(frame: int, fps: int = 24) -> str:
    total_ms = round(frame * 1000.0 / fps)
    hours, rem = divmod(total_ms, 3_600_000)
    minutes, rem = divmod(rem, 60_000)
    seconds, millis = divmod(rem, 1_000)
    return f"{hours:02d}:{minutes:02d}:{seconds:02d},{millis:03d}"
