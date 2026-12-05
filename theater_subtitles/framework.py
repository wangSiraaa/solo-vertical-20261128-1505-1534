"""Segmented-original frameworks and authorized mappings.

A framework is the lighter-weight alternative to a frozen kit: instead of
pre-freezing in-reel positions, the distributor ships *segmented original
pieces plus authorized mappings*.  The delivery desk then waits until this
show's version (the "screening version") is fixed before scheduling existing
word drafts into the finished product.  That avoids issuing languages nobody
asked for, while still letting specific requests be checked back against the
source draft that remains authorized.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Iterable, Mapping, Optional

from .cues import CueSheet, DeliveredCue, LanguageAuthorization
from .delivery import DeliveryDesk, DeliveryError, SheetStatus
from .frames import FrameRange
from .mapping import EditMapping, Gap, Piece


class FrameworkError(Exception):
    pass


@dataclass(frozen=True)
class OriginalPiece:
    """One segmented piece of original material shipped with a framework."""

    source_id: str
    src: FrameRange
    source_fingerprint: str


@dataclass(frozen=True)
class AuthorizedMapping:
    """A mapping the distributor has authorized for a target version.

    It may cover only part of the original material; uncovered stretches are
    explicit gaps and are never interpolated.
    """

    target_version: str
    pieces: tuple[Piece, ...]
    gaps: tuple[Gap, ...] = ()
    authorized_by: str = ""

    def __post_init__(self) -> None:
        object.__setattr__(
            self, "pieces", tuple(sorted(self.pieces, key=lambda p: p.target.start))
        )
        object.__setattr__(self, "gaps", tuple(self.gaps))

    @classmethod
    def from_edit_mapping(
        cls, target_version: str, mapping: EditMapping, *, authorized_by: str
    ) -> "AuthorizedMapping":
        return cls(
            target_version=target_version,
            pieces=mapping.pieces,
            gaps=mapping.gaps,
            authorized_by=authorized_by,
        )

    def to_edit_mapping(self) -> EditMapping:
        return EditMapping(pieces=self.pieces, gaps=self.gaps)

    def covers(self, source_id: str, src: FrameRange) -> bool:
        for piece in self.pieces:
            if (
                piece.source_id == source_id
                and piece.orig.start <= src.start
                and src.end <= piece.orig.end
            ):
                return True
        return False


@dataclass(frozen=True)
class Framework:
    framework_id: str
    target_version: str
    pieces: tuple[OriginalPiece, ...]
    mapping: AuthorizedMapping
    tickets: Mapping[str, str] = field(default_factory=dict)

    def __post_init__(self) -> None:
        object.__setattr__(self, "pieces", tuple(self.pieces))
        object.__setattr__(self, "tickets", dict(self.tickets))

    def has_piece(self, source_id: str, src: FrameRange) -> bool:
        for piece in self.pieces:
            if piece.source_id == source_id and piece.src.contains_range(src):
                return True
        return False

    def target_range(self, source_id: str, src: FrameRange) -> FrameRange:
        mapping = self.mapping.to_edit_mapping()
        return mapping.target_range_for(src, source_id)


@dataclass
class _Pending:
    language: str
    script: str
    sheet: CueSheet
    authorization: LanguageAuthorization
    requested_credential: str


class FrameworkSession:
    """Holds a framework until the show's screening version is fixed.

    Existing word drafts are queued, not yet scheduled into a finished
    product.  Nothing is materialized until ``fix_version`` is called, which
    pins the version that this show will actually screen.
    """

    def __init__(self, framework: Framework, desk: DeliveryDesk):
        self.framework = framework
        self.desk = desk
        self._queued: list[_Pending] = []
        self._fixed_version: Optional[str] = None
        self._scheduled: Optional[dict[str, list[DeliveredCue]]] = None

    # -- queuing ---------------------------------------------------------

    def queue_sheet(
        self,
        sheet: CueSheet,
        authorization: LanguageAuthorization,
        *,
        request_credential: str,
    ) -> None:
        if sheet.target_version != self.framework.target_version:
            raise FrameworkError(
                f"sheet {sheet.sheet_id} targets {sheet.target_version!r}, framework "
                f"targets {self.framework.target_version!r}"
            )
        self._queued.append(
            _Pending(
                language=authorization.language,
                script=authorization.script,
                sheet=sheet,
                authorization=authorization,
                requested_credential=request_credential,
            )
        )

    @property
    def queued_sheet_ids(self) -> tuple[str, ...]:
        return tuple(pending.sheet.sheet_id for pending in self._queued)

    @property
    def is_fixed(self) -> bool:
        return self._fixed_version is not None

    # -- fixing the version ---------------------------------------------

    def fix_version(self, target_version: str) -> None:
        if target_version != self.framework.target_version:
            raise FrameworkError(
                f"cannot fix version {target_version!r}; framework is for "
                f"{self.framework.target_version!r}"
            )
        self._fixed_version = target_version
        self._scheduled = None

    # -- scheduling ------------------------------------------------------

    def schedule(self, requested_script_keys: Iterable[str]) -> dict[str, list[DeliveredCue]]:
        """Schedule only the scripts actually requested ("少做无用的语言发行").

        Words drafts for unrequested scripts stay queued; they are neither
        released nor thrown away.  Scheduling refuses to place a cue whose
        original frames are not in both a shipped piece and the authorized
        mapping.
        """

        if self._fixed_version is None:
            raise DeliveryError("cannot schedule before this show's version is fixed")
        if self._scheduled is not None:
            return self._scheduled

        wanted = set(requested_script_keys)
        produced: dict[str, list[DeliveredCue]] = {}
        for pending in self._queued:
            script_key = f"{pending.language}/{pending.script}"
            if script_key not in wanted:
                continue
            # Authorization must still be valid, and the credential that was
            # used for the request must match the one on the authorization.
            if pending.requested_credential != pending.authorization.credential:
                continue
            sheet = pending.sheet
            for cue in sheet.cues:
                if not self.framework.has_piece(cue.source_id, cue.src):
                    continue
                if not self.framework.mapping.covers(cue.source_id, cue.src):
                    continue
                target = self.framework.target_range(cue.source_id, cue.src)
                produced.setdefault(script_key, []).append(
                    DeliveredCue(
                        cue_id=cue.cue_id,
                        target_version=self._fixed_version,
                        source_id=cue.source_id,
                        src=cue.src,
                        target=target,
                        text=cue.text,
                        language=pending.language,
                        script=pending.script,
                        ticket_id=self.framework.framework_id,
                        sheet_id=sheet.sheet_id,
                        evidence={
                            "framework_id": self.framework.framework_id,
                            "authorized_by": self.framework.mapping.authorized_by,
                            "mapping_target_version": self.framework.mapping.target_version,
                        },
                    )
                )
        self._scheduled = produced
        return produced

    # -- back-checks -----------------------------------------------------

    def back_check_authorized_source(
        self, sheet_id: str, *, source_id: str, src: FrameRange
    ) -> bool:
        """Check a specific request back against the still-authorized source draft.

        Returns True only if the sheet is still valid at the desk, its original
        range is inside a shipped piece, and the authorized mapping still
        covers it.
        """

        held = self.desk.sheet(sheet_id)
        if held.status != SheetStatus.VALID:
            return False
        if not self.framework.has_piece(source_id, src):
            return False
        if not self.framework.mapping.covers(source_id, src):
            return False
        return any(
            cue.source_id == source_id and src.contains_range(cue.src)
            for cue in held.sheet.cues
        )
