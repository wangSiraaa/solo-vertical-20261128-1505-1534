"""The subtitle delivery desk.

The desk is deliberately *independent* of the chain and the distribution index.
It owns:

* which languages/scripts are currently deliverable,
* the cue sheets (word lists) it has received, including incomplete drafts,
* the screening window for a segment,
* and every draft it has already delivered, with immutable receipts.

Delivery is line-by-line, driven only by freshly issued version frame segments:
a cue is delivered only when its original range is actually inside a verified
segment of the target version.  Cues outside the kept range are never borrowed
from another segment just because they belong to the same reel.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import Iterable, Optional

from .cues import (
    CueSheet,
    DeliveredCue,
    LanguageAuthorization,
    TranslatedCue,
)
from .distribution import VerifiedSegment
from .frames import FrameRange


def _hash(payload) -> str:
    blob = json.dumps(
        payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False
    ).encode("utf-8")
    return hashlib.sha256(blob).hexdigest()


class SheetStatus(str, Enum):
    VALID = "valid"       # complete, may be delivered
    DRAFT = "draft"       # received but incomplete / withdrawn; never delivered
    WITHDRAWN = "withdrawn"


@dataclass
class HeldSheet:
    sheet: CueSheet
    status: SheetStatus = SheetStatus.VALID
    note: str = ""

    @property
    def script_key(self) -> str:
        return self.sheet.script_key


class DeliveryError(Exception):
    pass


class NotAuthorized(DeliveryError):
    pass


@dataclass(frozen=True)
class DeliveryRequest:
    """One pickup at the desk.

    ``authorizations`` carries the per-script authorization objects (each with
    its own credential holder).  ``presented_credentials`` is what the person
    at the counter actually presented.  A "both scripts" package is therefore
    picked up in two separate movements: each script is only released if its
    own credential is presented.
    """

    request_id: str
    target_version: str
    segments: tuple[VerifiedSegment, ...]
    authorizations: tuple[LanguageAuthorization, ...]
    presented_credentials: frozenset[str]
    order_id: str = ""

    def __post_init__(self) -> None:
        object.__setattr__(self, "segments", tuple(self.segments))
        object.__setattr__(self, "authorizations", tuple(self.authorizations))
        object.__setattr__(
            self,
            "presented_credentials",
            frozenset(self.presented_credentials),
        )


@dataclass(frozen=True)
class Receipt:
    """Immutable evidence of a delivered draft.

    The receipt is bound to the target version *and* the timetable fingerprint
    that was current at delivery time.  Old signed-off drafts therefore keep
    pointing at the version they were delivered for, even after the film is
    re-cut.
    """

    receipt_id: str
    order_id: str
    request_id: str
    target_version: str
    script_key: str
    cue: DeliveredCue
    signed_by: str
    sequence: int
    content_hash: str
    version_fingerprint: str

    def points_to_version(self, target_version: str, version_fingerprint: str) -> bool:
        return (
            self.target_version == target_version
            and self.version_fingerprint == version_fingerprint
        )

    def to_dict(self) -> dict:
        return {
            "receipt_id": self.receipt_id,
            "order_id": self.order_id,
            "request_id": self.request_id,
            "target_version": self.target_version,
            "script_key": self.script_key,
            "cue": self.cue.to_dict(),
            "signed_by": self.signed_by,
            "sequence": self.sequence,
            "content_hash": self.content_hash,
            "version_fingerprint": self.version_fingerprint,
        }


class SkipReason(str, Enum):
    SCRIPT_UNAVAILABLE = "script_unavailable"
    NO_VALID_SHEET = "no_valid_sheet"
    NOT_AUTHORIZED = "not_authorized"
    CREDENTIAL_NOT_PRESENTED = "credential_not_presented"
    OUTSIDE_WINDOW = "outside_screening_window"
    NOT_IN_VERSION = "original_frames_not_present_in_version"
    NO_SEGMENT = "no_verified_segment_covers_cue"


@dataclass(frozen=True)
class Skip:
    script_key: str
    cue_id: str
    reason: SkipReason
    detail: str = ""

    def to_dict(self) -> dict:
        return {
            "script_key": self.script_key,
            "cue_id": self.cue_id,
            "reason": self.reason.value,
            "detail": self.detail,
        }


@dataclass(frozen=True)
class ScriptBundle:
    script_key: str
    order_id: str
    target_version: str
    cues: tuple[DeliveredCue, ...]
    receipts: tuple[Receipt, ...]
    skipped: tuple[Skip, ...]
    files: tuple[str, ...] = ()

    def to_dict(self) -> dict:
        return {
            "script_key": self.script_key,
            "order_id": self.order_id,
            "target_version": self.target_version,
            "cues": [cue.to_dict() for cue in self.cues],
            "receipts": [receipt.to_dict() for receipt in self.receipts],
            "skipped": [skip.to_dict() for skip in self.skipped],
            "files": list(self.files),
        }


@dataclass
class DeliveryResult:
    request_id: str
    target_version: str
    bundles: dict[str, ScriptBundle]
    skipped_scripts: dict[str, SkipReason] = field(default_factory=dict)

    @property
    def all_cues(self) -> tuple[DeliveredCue, ...]:
        cues: list[DeliveredCue] = []
        for bundle in self.bundles.values():
            cues.extend(bundle.cues)
        return tuple(cues)

    @property
    def all_receipts(self) -> tuple[Receipt, ...]:
        receipts: list[Receipt] = []
        for bundle in self.bundles.values():
            receipts.extend(bundle.receipts)
        return tuple(receipts)

    def to_dict(self) -> dict:
        return {
            "request_id": self.request_id,
            "target_version": self.target_version,
            "bundles": {
                key: bundle.to_dict() for key, bundle in sorted(self.bundles.items())
            },
            "skipped_scripts": {
                key: reason.value for key, reason in sorted(self.skipped_scripts.items())
            },
        }


class DeliveryDesk:
    def __init__(self, *, root: Optional[Path] = None):
        self._available: set[str] = set()
        self._sheets: dict[str, HeldSheet] = {}
        self._windows: dict[tuple[str, str], FrameRange] = {}
        self._receipts: dict[str, Receipt] = {}
        self._order_receipts: dict[str, list[str]] = {}
        self._sequence = 0
        self._root = Path(root) if root is not None else None

    # -- desk inventory --------------------------------------------------

    def make_available(self, language: str, script: str) -> None:
        self._available.add(f"{language}/{script}")

    def withdraw_availability(self, language: str, script: str) -> None:
        self._available.discard(f"{language}/{script}")

    def is_available(self, language: str, script: str) -> bool:
        return f"{language}/{script}" in self._available

    @property
    def available_scripts(self) -> tuple[str, ...]:
        return tuple(sorted(self._available))

    def receive_cue_sheet(
        self, sheet: CueSheet, *, status: SheetStatus = SheetStatus.VALID, note: str = ""
    ) -> HeldSheet:
        if sheet.sheet_id in self._sheets:
            raise DeliveryError(f"cue sheet {sheet.sheet_id!r} already received")
        held = HeldSheet(sheet=sheet, status=status, note=note)
        self._sheets[sheet.sheet_id] = held
        return held

    def sheet(self, sheet_id: str) -> HeldSheet:
        try:
            return self._sheets[sheet_id]
        except KeyError as exc:
            raise DeliveryError(f"unknown cue sheet {sheet_id!r}") from exc

    def valid_sheets(self, *, target_version: str, script_key: str) -> tuple[HeldSheet, ...]:
        return tuple(
            held
            for held in self._sheets.values()
            if held.status == SheetStatus.VALID
            and held.sheet.target_version == target_version
            and held.sheet.script_key == script_key
        )

    def withdraw_script(self, language: str, script: str, *, reason: str = "") -> tuple[str, ...]:
        """Withdraw a script's *valid* word sheets and its availability.

        The sheets are not deleted: valid ones become incomplete drafts
        ("译稿未齐").  Already-delivered receipts are untouched and remain
        queryable.
        """

        script_key = f"{language}/{script}"
        self._available.discard(script_key)
        touched: list[str] = []
        for held in self._sheets.values():
            if held.sheet.script_key == script_key and held.status == SheetStatus.VALID:
                held.status = SheetStatus.DRAFT
                held.note = reason or "withdrawn: cue sheet is no longer valid"
                touched.append(held.sheet.sheet_id)
        return tuple(touched)

    def set_window(self, target_version: str, source_id: str, window: FrameRange) -> None:
        self._windows[(target_version, source_id)] = window

    def window(self, target_version: str, source_id: str) -> Optional[FrameRange]:
        return self._windows.get((target_version, source_id))

    # -- delivery --------------------------------------------------------

    def deliver(self, request: DeliveryRequest) -> DeliveryResult:
        bundles: dict[str, ScriptBundle] = {}
        skipped_scripts: dict[str, SkipReason] = {}

        by_script: dict[str, list[LanguageAuthorization]] = {}
        for auth in request.authorizations:
            by_script.setdefault(auth.script_key, []).append(auth)

        for script_key in sorted(by_script):
            language, script = script_key.split("/", 1)
            auths = by_script[script_key]

            if not self.is_available(language, script):
                skipped_scripts[script_key] = SkipReason.SCRIPT_UNAVAILABLE
                continue

            valid = self.valid_sheets(
                target_version=request.target_version, script_key=script_key
            )
            if not valid:
                skipped_scripts[script_key] = SkipReason.NO_VALID_SHEET
                continue

            credentials = {auth.credential for auth in auths}
            if not request.presented_credentials:
                skipped_scripts[script_key] = SkipReason.NOT_AUTHORIZED
                continue
            if not (credentials & set(request.presented_credentials)):
                skipped_scripts[script_key] = SkipReason.CREDENTIAL_NOT_PRESENTED
                continue

            bundle = self._deliver_script(
                request=request,
                language=language,
                script=script,
                held_sheets=valid,
                signed_by=sorted(credentials & set(request.presented_credentials))[0],
            )
            bundles[script_key] = bundle

        return DeliveryResult(
            request_id=request.request_id,
            target_version=request.target_version,
            bundles=bundles,
            skipped_scripts=skipped_scripts,
        )

    def _deliver_script(
        self,
        *,
        request: DeliveryRequest,
        language: str,
        script: str,
        held_sheets: tuple[HeldSheet, ...],
        signed_by: str,
    ) -> ScriptBundle:
        cues: list[DeliveredCue] = []
        receipts: list[Receipt] = []
        skipped: list[Skip] = []
        script_key = f"{language}/{script}"

        for held in held_sheets:
            sheet = held.sheet
            for cue in sheet.cues:
                if cue.language != language or cue.script != script:
                    skipped.append(
                        Skip(script_key, cue.cue_id, SkipReason.NOT_AUTHORIZED,
                             "cue belongs to a different script")
                    )
                    continue

                segment = self._segment_for(request.segments, cue)
                if segment is None:
                    skipped.append(
                        Skip(
                            script_key,
                            cue.cue_id,
                            SkipReason.NOT_IN_VERSION,
                            f"{cue.source_id}{cue.src.to_dict()} not in any issued segment",
                        )
                    )
                    continue

                source_window = self.window(request.target_version, cue.source_id)
                if source_window is not None and not source_window.contains_range(cue.src):
                    skipped.append(
                        Skip(
                            script_key,
                            cue.cue_id,
                            SkipReason.OUTSIDE_WINDOW,
                            f"cue {cue.src.to_dict()} outside window "
                            f"{source_window.to_dict()}",
                        )
                    )
                    continue

                target = self._target_for(segment, cue.src)
                if target is None:
                    skipped.append(
                        Skip(script_key, cue.cue_id, SkipReason.NO_SEGMENT,
                             "cue range straddles a segment boundary")
                    )
                    continue

                delivered = DeliveredCue(
                    cue_id=cue.cue_id,
                    target_version=request.target_version,
                    source_id=cue.source_id,
                    src=cue.src,
                    target=target,
                    text=cue.text,
                    language=language,
                    script=script,
                    ticket_id=sheet.sheet_id,
                    sheet_id=sheet.sheet_id,
                    evidence={
                        "manifest_id": segment.manifest_id,
                        "timetable_fingerprint": segment.evidence.timetable_fingerprint,
                        "source_fingerprint": segment.evidence.source_fingerprint,
                        "rate": f"{segment.rate.numerator}/{segment.rate.denominator}",
                    },
                )
                receipt = self._issue_receipt(
                    request=request,
                    delivered=delivered,
                    signed_by=signed_by,
                    version_fingerprint=segment.evidence.timetable_fingerprint,
                )
                cues.append(delivered)
                receipts.append(receipt)

        files = self._materialize(script_key, request.order_id or request.request_id, cues)
        return ScriptBundle(
            script_key=script_key,
            order_id=request.order_id or request.request_id,
            target_version=request.target_version,
            cues=tuple(cues),
            receipts=tuple(receipts),
            skipped=tuple(skipped),
            files=files,
        )

    @staticmethod
    def _segment_for(
        segments: Iterable[VerifiedSegment], cue: TranslatedCue
    ) -> Optional[VerifiedSegment]:
        for segment in segments:
            if segment.source_id != cue.source_id:
                continue
            if segment.src.contains_range(cue.src):
                return segment
        return None

    @staticmethod
    def _target_for(segment: VerifiedSegment, src: FrameRange) -> Optional[FrameRange]:
        if not segment.src.contains_range(src):
            return None
        # First appearance of the original frame in the target version.  With
        # a rate > 1 (slow motion) each original frame occupies multiple target
        # frames; with a rate < 1 (shrunk segment) several original frames share
        # a target frame, so the span is measured from floor->ceil.
        return segment.target_span_for(src)

    # -- receipts --------------------------------------------------------

    def _issue_receipt(
        self,
        *,
        request: DeliveryRequest,
        delivered: DeliveredCue,
        signed_by: str,
        version_fingerprint: str,
    ) -> Receipt:
        self._sequence += 1
        sequence = self._sequence
        payload = {
            "order_id": request.order_id or request.request_id,
            "request_id": request.request_id,
            "target_version": request.target_version,
            "version_fingerprint": version_fingerprint,
            "cue": delivered.to_dict(),
            "signed_by": signed_by,
            "sequence": sequence,
        }
        content_hash = _hash(payload)
        receipt = Receipt(
            receipt_id=f"rcpt-{sequence:06d}-{content_hash[:10]}",
            order_id=request.order_id or request.request_id,
            request_id=request.request_id,
            target_version=request.target_version,
            script_key=delivered.script_key,
            cue=delivered,
            signed_by=signed_by,
            sequence=sequence,
            content_hash=content_hash,
            version_fingerprint=version_fingerprint,
        )
        self._receipts[receipt.receipt_id] = receipt
        self._order_receipts.setdefault(receipt.order_id, []).append(receipt.receipt_id)
        return receipt

    def receipt(self, receipt_id: str) -> Receipt:
        try:
            return self._receipts[receipt_id]
        except KeyError as exc:
            raise DeliveryError(f"unknown receipt {receipt_id!r}") from exc

    def receipts_for_order(self, order_id: str) -> tuple[Receipt, ...]:
        return tuple(self._receipts[rid] for rid in self._order_receipts.get(order_id, ()))

    def all_receipts(self) -> tuple[Receipt, ...]:
        return tuple(sorted(self._receipts.values(), key=lambda r: r.sequence))

    # -- materialisation -------------------------------------------------

    def _materialize(
        self, script_key: str, order_id: str, cues: Iterable[DeliveredCue]
    ) -> tuple[str, ...]:
        """Write real SRT files, not just log lines.

        Returns the written paths.  If no root directory is configured the
        caller still receives fully structured ``DeliveredCue`` objects; the
        delivery is never merely a log message.
        """

        cue_list = list(cues)
        if self._root is None:
            return ()
        safe_script = script_key.replace("/", "_")
        safe_order = "".join(ch if ch.isalnum() or ch in "-_" else "_" for ch in order_id)
        directory = self._root / safe_order
        directory.mkdir(parents=True, exist_ok=True)
        path = directory / f"{safe_script}.srt"
        ordered = sorted(cue_list, key=lambda cue: (cue.target.start, cue.cue_id))
        lines = []
        for index, cue in enumerate(ordered, start=1):
            start = _timecode(cue.target.start)
            end = _timecode(cue.target.end)
            lines.append(f"{index}\n{start} --> {end}\n{cue.text}\n")
        path.write_text("\n".join(lines), encoding="utf-8")
        return (str(path),)


def _timecode(frame: int, fps: int = 24) -> str:
    total_ms = round(frame * 1000.0 / fps)
    hours, rem = divmod(total_ms, 3_600_000)
    minutes, rem = divmod(rem, 60_000)
    seconds, millis = divmod(rem, 1_000)
    return f"{hours:02d}:{minutes:02d}:{seconds:02d},{millis:03d}"
