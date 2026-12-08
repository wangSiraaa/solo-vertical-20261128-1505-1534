"""Event stream decoder.

Responsibilities:

1. Parse the versioned contract dictionary and pick, for any source location,
   the generation whose inclusive ``(block, tx)`` origin is the greatest one at
   or before that location.
2. Carve the length-prefixed binary stream into frames and attach each frame to
   its source location from the location table.
3. Decide each frame against the generation in force at its location.  A frame
   whose (type, word-count) does not match that generation stays *unresolved*.
4. Accept *late* dictionaries.  A late dictionary may resolve frames that were
   previously unresolved -- but only frames at or after its origin, and never a
   frame that has already been decided.  This is the crux: a late dictionary can
   fill in what we could not previously read, it cannot give an old, already
   decided event a new meaning.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable, Optional

from .model import (
    DictVersion,
    EventDecision,
    RawFrame,
    RESOLVED,
    SourceLoc,
    UNRESOLVED,
)


# --------------------------------------------------------------------------- #
# Loading
# --------------------------------------------------------------------------- #
def load_dictionary(path: str | Path) -> list[DictVersion]:
    """Load the versioned dictionary, newest-origin order preserved."""
    doc = json.loads(Path(path).read_text())
    versions: list[DictVersion] = []
    for idx, entry in enumerate(doc["versions"]):
        from_block, from_tx = entry["from"]
        types = {
            int(tid): tuple(names)
            for tid, names in entry["types"].items()
        }
        versions.append(
            DictVersion(
                key=f"v{idx + 1}",
                from_block=int(from_block),
                from_tx=int(from_tx),
                types=types,
            )
        )
    # Sort by origin so selection is a simple "last one <= loc".
    versions.sort(key=lambda v: v.origin)
    return versions


def load_locations(path: str | Path) -> dict[int, tuple[int, int, str]]:
    """Map stream offset -> (block, tx, addr) from the location table."""
    table: dict[int, tuple[int, int, str]] = {}
    lines = Path(path).read_text().strip().splitlines()
    header = lines[0].split(",")
    assert header == ["block", "tx", "addr", "offset"], header
    for line in lines[1:]:
        block, tx, addr, offset = line.split(",")
        table[int(offset)] = (int(block), int(tx), addr)
    return table


def parse_frames(
    stream: bytes, locations: dict[int, tuple[int, int, str]]
) -> list[RawFrame]:
    """Carve ``stream`` into frames.  Every frame must have a location entry.

    Wire format per the dictionary layout note:
    ``u8 type, u8 payload bytes, then u32 big endian fields``.
    """
    frames: list[RawFrame] = []
    off = 0
    while off < len(stream):
        if off not in locations:
            raise ValueError(f"no location entry for frame at offset {off}")
        type_id = stream[off]
        payload_bytes = stream[off + 1]
        body = stream[off + 2 : off + 2 + payload_bytes]
        if len(body) != payload_bytes:
            raise ValueError(
                f"truncated frame at offset {off}: wanted {payload_bytes} "
                f"payload bytes, got {len(body)}"
            )
        block, tx, addr = locations[off]
        words = tuple(
            int.from_bytes(body[i : i + 4], "big")
            for i in range(0, len(body) - len(body) % 4, 4)
        )
        frames.append(
            RawFrame(
                loc=SourceLoc(block=block, tx=tx, addr=addr, offset=off),
                type_id=type_id,
                payload=body,
                words=words,
            )
        )
        off += 2 + payload_bytes
    if off != len(stream):
        raise ValueError(f"frame stream overran: ended at {off}, len {len(stream)}")
    return frames


def select_version(
    versions: Iterable[DictVersion], loc: SourceLoc
) -> Optional[DictVersion]:
    """Return the generation in force at ``loc`` (greatest origin <= loc)."""
    chosen: Optional[DictVersion] = None
    for version in versions:
        if version.applies_at(loc):
            if chosen is None or version.origin >= chosen.origin:
                chosen = version
    return chosen


# --------------------------------------------------------------------------- #
# Decoder
# --------------------------------------------------------------------------- #
@dataclass
class Decoder:
    """Holds frames and their evolving-but-append-only decisions."""

    versions: list[DictVersion]
    frames: list[RawFrame]
    decisions: list[EventDecision]

    # ---- construction ---------------------------------------------------- #
    @classmethod
    def from_fixtures(
        cls,
        stream_path: str | Path,
        locations_path: str | Path,
        dictionary_path: str | Path,
    ) -> "Decoder":
        versions = load_dictionary(dictionary_path)
        locations = load_locations(locations_path)
        frames = parse_frames(Path(stream_path).read_bytes(), locations)
        decoder = cls(versions=versions, frames=frames, decisions=[])
        decoder.decide_all()
        return decoder

    # ---- deciding -------------------------------------------------------- #
    def _resolve(self, decision: EventDecision, version: DictVersion) -> bool:
        frame = decision.frame
        names = version.expected_fields(frame.type_id)
        if names is None:
            return False
        if frame.word_count != len(names):
            return False
        if not frame.is_word_aligned:
            return False
        decision.status = RESOLVED
        decision.version_key = version.key
        decision.fields = dict(zip(names, frame.words))
        decision.frozen = True
        return True

    def decide_all(self) -> None:
        """(Re)decide every not-yet-frozen frame.  Frozen decisions survive."""
        for frame in self.frames:
            decision = self._decision_for(frame.loc.offset)
            if decision is None:
                decision = EventDecision(frame=frame)
                self.decisions.append(decision)
            if decision.frozen:
                continue
            version = select_version(self.versions, frame.loc)
            if version is not None:
                self._resolve(decision, version)

    def _decision_for(self, offset: int) -> Optional[EventDecision]:
        for decision in self.decisions:
            if decision.offset == offset:
                return decision
        return None

    # ---- late dictionary ------------------------------------------------- #
    def add_late_dictionary(
        self, late_versions: list[DictVersion]
    ) -> list[dict[str, object]]:
        """Merge a late dictionary and try to resolve pending frames.

        A late version only resolves a frame when it is the generation in force
        at that frame's own location.  Frames already frozen are untouched:
        a late dictionary cannot re-sign an old event.
        """
        known = {v.key for v in self.versions}
        merged = list(self.versions)
        for version in late_versions:
            if version.key in known:
                continue
            merged.append(version)
            known.add(version.key)
        merged.sort(key=lambda v: v.origin)
        self.versions = merged

        newly: list[dict[str, object]] = []
        for decision in self.decisions:
            if decision.frozen:
                continue
            version = select_version(self.versions, decision.frame.loc)
            if version is not None and self._resolve(decision, version):
                newly.append(decision.as_dict())
        return newly

    # ---- accessors ------------------------------------------------------- #
    def by_status(self, status: str) -> list[EventDecision]:
        return [d for d in self.decisions if d.status == status]

    def resolved(self) -> list[EventDecision]:
        return self.by_status(RESOLVED)

    def unresolved(self) -> list[EventDecision]:
        return self.by_status(UNRESOLVED)
