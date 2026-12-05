"""Subtitle cues, language/script tickets and work orders."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Mapping, Optional

from .frames import FrameRange, frame_to_timecode


@dataclass(frozen=True)
class Cue:
    """A subtitle cue located by *original* frame number.

    ``source_id`` makes the original frame unambiguous across reels: frame 3 of
    reel A is not frame 3 of reel B, and a cue can never be moved onto another
    reel's frame with the same number.
    """

    cue_id: str
    source_id: str
    src: FrameRange
    text: str
    language: str
    script: str = "default"

    def __post_init__(self) -> None:
        if not self.cue_id:
            raise ValueError("cue_id must not be empty")
        if not self.source_id:
            raise ValueError("source_id must not be empty")
        if not self.language:
            raise ValueError("language must not be empty")
        if self.src.is_empty:
            raise ValueError(f"cue {self.cue_id} has an empty frame range")

    @property
    def script_key(self) -> str:
        return f"{self.language}/{self.script}"

    def to_dict(self) -> dict:
        return {
            "cue_id": self.cue_id,
            "source_id": self.source_id,
            "src": self.src.to_dict(),
            "text": self.text,
            "language": self.language,
            "script": self.script,
        }


@dataclass(frozen=True)
class ScriptTicket:
    """A ticket to deliver subtitles in one specific script.

    Some renewal orders only buy one script (e.g. "subtitles in Cyrillic only")
    or a contiguous screening window.  A ticket scopes *what may be
    delivered*; it never grants permission for a different script.
    """

    ticket_id: str
    language: str
    script: str
    window: Optional[FrameRange] = None

    def __post_init__(self) -> None:
        if not self.ticket_id:
            raise ValueError("ticket_id must not be empty")
        if not self.language:
            raise ValueError("language must not be empty")

    @property
    def script_key(self) -> str:
        return f"{self.language}/{self.script}"

    def allows_script(self, language: str, script: str) -> bool:
        return self.language == language and self.script == script

    def allows_source_range(self, src: FrameRange) -> bool:
        if self.window is None:
            return True
        return self.window.contains_range(src)

    def to_dict(self) -> dict:
        payload = {
            "ticket_id": self.ticket_id,
            "language": self.language,
            "script": self.script,
        }
        if self.window is not None:
            payload["window"] = self.window.to_dict()
        return payload


@dataclass(frozen=True)
class LanguageAuthorization:
    """Explicit authorization to deliver one language/script.

    A "both scripts" package is delivered only when both authorizations are
    present *and* the requester's credentials allow each one.
    """

    language: str
    script: str
    credential: str

    @property
    def script_key(self) -> str:
        return f"{self.language}/{self.script}"


@dataclass(frozen=True)
class TranslatedCue:
    """A translated line tied to the original frame range it belongs to."""

    cue_id: str
    source_id: str
    src: FrameRange
    text: str
    language: str
    script: str = "default"


@dataclass(frozen=True)
class CueSheet:
    """A translator's submitted word list for a set of original ranges."""

    sheet_id: str
    target_version: str
    language: str
    script: str
    cues: tuple[TranslatedCue, ...]
    source_ranges: Mapping[str, tuple[FrameRange, ...]] = field(default_factory=dict)

    def __post_init__(self) -> None:
        object.__setattr__(self, "cues", tuple(self.cues))
        object.__setattr__(self, "source_ranges", dict(self.source_ranges))

    @property
    def script_key(self) -> str:
        return f"{self.language}/{self.script}"

    def cues_for_source(self, source_id: str, src: FrameRange) -> tuple[TranslatedCue, ...]:
        return tuple(
            cue
            for cue in self.cues
            if cue.source_id == source_id and src.contains_range(cue.src)
        )


@dataclass(frozen=True)
class DeliveredCue:
    """An actual deliverable subtitle line in a target version.

    Carries the target frame position and the original source it came from,
    plus the evidence used to place it.
    """

    cue_id: str
    target_version: str
    source_id: str
    src: FrameRange
    target: FrameRange
    text: str
    language: str
    script: str
    ticket_id: str
    sheet_id: str
    evidence: Mapping = field(default_factory=dict)

    @property
    def script_key(self) -> str:
        return f"{self.language}/{self.script}"

    def to_srt(self, fps: int = 24) -> str:
        start = frame_to_timecode(self.target.start, fps)
        end = frame_to_timecode(self.target.end, fps)
        return f"{self.cue_id}\n{start} --> {end}\n{self.text}\n"

    def render_srt(self, fps: int = 24) -> str:
        start = frame_to_timecode(self.target.start, fps)
        end = frame_to_timecode(self.target.end, fps)
        return f"{start} --> {end}\n{self.text}\n"

    def to_dict(self) -> dict:
        return {
            "cue_id": self.cue_id,
            "target_version": self.target_version,
            "source_id": self.source_id,
            "src": self.src.to_dict(),
            "target": self.target.to_dict(),
            "text": self.text,
            "language": self.language,
            "script": self.script,
            "ticket_id": self.ticket_id,
            "sheet_id": self.sheet_id,
            "evidence": dict(self.evidence),
        }
