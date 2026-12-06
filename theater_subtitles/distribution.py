"""Distribution index: check a signed manifest against the real timetable.

The chain only tells us what the distributor *signed*.  The index is the
component that opens the actual delivered sample film and confirms that the
signed claims match its real frame timetable.  Only then does it emit
evidenced frame segments tied to a target version, which a commissioned
translation house can request by original frame range.
"""

from __future__ import annotations

from dataclasses import dataclass
from fractions import Fraction
from typing import Mapping, Optional

from .chain import Manifest, ManifestChain
from .frames import FrameRange, Timetable, rate_to_str
from .mapping import EditMapping, Piece


class IndexError_(Exception):
    """Base error for the distribution index."""


class ManifestMismatch(IndexError_):
    """The signed manifest does not match the actual sample timetable."""


@dataclass(frozen=True)
class Evidence:
    """What the index actually observed in the real material."""

    source_id: str
    source_fingerprint: str
    first_frame_hash: str
    last_frame_hash: str
    target_version: str
    timetable_fingerprint: str

    def to_dict(self) -> dict:
        return {
            "source_id": self.source_id,
            "source_fingerprint": self.source_fingerprint,
            "first_frame_hash": self.first_frame_hash,
            "last_frame_hash": self.last_frame_hash,
            "target_version": self.target_version,
            "timetable_fingerprint": self.timetable_fingerprint,
        }


@dataclass(frozen=True)
class VerifiedSegment:
    """An original frame range confirmed present in a target version.

    This is the unit a translation house requests: origin reel, original
    frames, the target position they occupy, and the evidence proving it.
    """

    target_version: str
    source_id: str
    src: FrameRange
    target: FrameRange
    rate: Fraction
    manifest_id: str
    evidence: Evidence

    @property
    def is_partial(self) -> bool:
        return True

    def overlaps_source(self, other: FrameRange) -> bool:
        return self.src.overlaps(other)

    def target_span_for(self, src: FrameRange) -> FrameRange:
        """Target span for an original range at its first appearance."""

        if not self.src.contains_range(src):
            raise IndexError(f"range {src} is not inside segment {self.src}")
        piece = Piece(orig=self.src, target=self.target, rate=self.rate, source_id=self.source_id)
        return piece.target_span_for(src)

    def to_dict(self) -> dict:
        return {
            "target_version": self.target_version,
            "source_id": self.source_id,
            "src": self.src.to_dict(),
            "target": self.target.to_dict(),
            "rate": rate_to_str(self.rate),
            "manifest_id": self.manifest_id,
            "evidence": self.evidence.to_dict(),
        }


@dataclass(frozen=True)
class SegmentRequest:
    """A translation house's request for a fragment of a target version."""

    request_id: str
    target_version: str
    source_id: str
    src: FrameRange
    requester: str


@dataclass(frozen=True)
class IndexReport:
    target_version: str
    manifest_id: str
    verified_segments: tuple[VerifiedSegment, ...]
    discrepancies: tuple[str, ...] = ()

    @property
    def ok(self) -> bool:
        return not self.discrepancies

    def segments_for(self, source_id: Optional[str] = None) -> tuple[VerifiedSegment, ...]:
        if source_id is None:
            return self.verified_segments
        return tuple(
            segment
            for segment in self.verified_segments
            if segment.source_id == source_id
        )

    def to_dict(self) -> dict:
        return {
            "target_version": self.target_version,
            "manifest_id": self.manifest_id,
            "ok": self.ok,
            "discrepancies": list(self.discrepancies),
            "verified_segments": [s.to_dict() for s in self.verified_segments],
        }


class DistributionIndex:
    """Verifies manifests against real timetables and serves frame segments."""

    def __init__(self) -> None:
        self._timetables: dict[str, Timetable] = {}
        self._mappings: dict[str, EditMapping] = {}
        self._reports: dict[str, IndexReport] = {}

    # -- registration ----------------------------------------------------

    def register_timetable(self, target_version: str, timetable: Timetable) -> EditMapping:
        if not target_version:
            raise ValueError("target_version must not be empty")
        self._timetables[target_version] = timetable
        mapping = EditMapping.from_composition(timetable.composition)
        self._mappings[target_version] = mapping
        return mapping

    def has_version(self, target_version: str) -> bool:
        return target_version in self._timetables

    def timetable(self, target_version: str) -> Timetable:
        try:
            return self._timetables[target_version]
        except KeyError as exc:
            raise IndexError_(f"no timetable registered for version {target_version!r}") from exc

    def mapping(self, target_version: str) -> EditMapping:
        try:
            return self._mappings[target_version]
        except KeyError as exc:
            raise IndexError_(f"no timetable registered for version {target_version!r}") from exc

    # -- verification ----------------------------------------------------

    def verify(self, manifest: Manifest, *, chain: Optional[ManifestChain] = None) -> IndexReport:
        """Check the signed manifest against the actual timetable.

        A report is always returned.  If the manifest cannot be trusted at all
        (unknown version, fingerprint drift, segment not present in the real
        material) the report is marked not-ok and carries discrepancy strings;
        nothing is silently repaired.
        """

        if chain is not None:
            chain.verify_integrity()

        version = manifest.target_version
        if not self.has_version(version):
            return IndexReport(
                target_version=version,
                manifest_id=manifest.manifest_id,
                verified_segments=(),
                discrepancies=(
                    f"no actual timetable registered for target version {version!r}",
                ),
            )

        timetable = self.timetable(version)
        mapping = self.mapping(version)
        discrepancies: list[str] = []
        segments: list[VerifiedSegment] = []

        actual_fingerprints = timetable.reel_fingerprints()
        for source_id, claimed in sorted(manifest.reel_fingerprints.items()):
            actual = actual_fingerprints.get(source_id)
            if actual is None:
                discrepancies.append(
                    f"manifest claims reel {source_id!r} but the actual target "
                    f"version {version!r} does not use it"
                )
            elif actual != claimed:
                discrepancies.append(
                    f"reel {source_id!r} fingerprint drifted: manifest {claimed[:12]} "
                    f"!= actual {actual[:12]} (source material was modified)"
                )

        target_spans: list[tuple[str, FrameRange]] = []
        for segment in manifest.segments:
            try:
                verified = self._verify_segment(manifest, segment, timetable, mapping)
            except ManifestMismatch as exc:
                discrepancies.append(str(exc))
                continue
            segments.append(verified)
            target_spans.append((segment.source_id, segment.target))

        # Target spans claimed by the manifest must not overlap each other.
        ordered = sorted(target_spans, key=lambda item: item[1].start)
        for (prev_src, prev_range), (cur_src, cur_range) in zip(ordered, ordered[1:]):
            if prev_range.overlaps(cur_range):
                discrepancies.append(
                    f"manifest target spans overlap: {prev_src}{prev_range.to_dict()} "
                    f"and {cur_src}{cur_range.to_dict()}"
                )

        report = IndexReport(
            target_version=version,
            manifest_id=manifest.manifest_id,
            verified_segments=tuple(segments),
            discrepancies=tuple(discrepancies),
        )
        if report.ok:
            self._reports[manifest.manifest_id] = report
        return report

    def _verify_segment(
        self,
        manifest: Manifest,
        segment,
        timetable: Timetable,
        mapping: EditMapping,
    ) -> VerifiedSegment:
        stamped = f"manifest {manifest.manifest_id} segment {segment.source_id}{segment.src.to_dict()}"

        actual_fp = timetable.reel_fingerprints().get(segment.source_id)
        if actual_fp is None:
            raise ManifestMismatch(
                f"{stamped}: source reel {segment.source_id!r} is not part of the "
                f"actual target version {manifest.target_version!r}"
            )
        if segment.source_fingerprint != actual_fp:
            raise ManifestMismatch(
                f"{stamped}: source fingerprint does not match actual reel "
                f"{segment.source_id!r}"
            )

        reel = timetable.reels[segment.source_id]
        if not reel.full_range.contains_range(segment.src):
            raise ManifestMismatch(
                f"{stamped}: source range exceeds actual reel length {reel.frame_count}"
            )

        piece = self._covering_piece(mapping, segment)
        if piece is None:
            raise ManifestMismatch(
                f"{stamped}: original range is not present as one continuous run in "
                f"the actual target version {manifest.target_version!r}; a discontinuous "
                "edit cannot be patched from its endpoints"
            )
        if piece.rate != segment.rate:
            raise ManifestMismatch(
                f"{stamped}: declared rate {rate_to_str(segment.rate)} but actual "
                f"rate {rate_to_str(piece.rate)}"
            )
        actual_target_start = piece.first_target_for(segment.src.start)
        if actual_target_start != segment.target.start:
            raise ManifestMismatch(
                f"{stamped}: declared target start {segment.target.start} but actual "
                f"target start {actual_target_start}"
            )

        evidence = Evidence(
            source_id=segment.source_id,
            source_fingerprint=actual_fp,
            first_frame_hash=reel.frame_hash(segment.src.start),
            last_frame_hash=reel.frame_hash(segment.src.end - 1),
            target_version=manifest.target_version,
            timetable_fingerprint=timetable.fingerprint,
        )
        return VerifiedSegment(
            target_version=manifest.target_version,
            source_id=segment.source_id,
            src=segment.src,
            target=segment.target,
            rate=piece.rate,
            manifest_id=manifest.manifest_id,
            evidence=evidence,
        )

    @staticmethod
    def _covering_piece(mapping: EditMapping, segment) -> Optional[Piece]:
        for piece in mapping.pieces:
            if piece.source_id != segment.source_id:
                continue
            if piece.orig.start <= segment.src.start and segment.src.end <= piece.orig.end:
                return piece
        return None

    # -- serving requests -------------------------------------------------

    def request_segment(self, request: SegmentRequest) -> VerifiedSegment:
        """Serve a translation house's fragment request from verified evidence.

        The requested original range must actually be present in the target
        version as one continuous run.  A request that spans a discontinuity is
        refused rather than stitched from endpoints.
        """

        if not self.has_version(request.target_version):
            raise IndexError_(
                f"no actual timetable for target version {request.target_version!r}"
            )
        mapping = self.mapping(request.target_version)

        piece = self._covering_piece_for_request(mapping, request)
        if piece is None:
            raise ManifestMismatch(
                f"request {request.request_id}: original range {request.src} on "
                f"{request.source_id!r} is not one continuous run in target version "
                f"{request.target_version!r}"
            )
        coverage = mapping.target_range_for(request.src, request.source_id)
        reel = self.timetable(request.target_version).reels[request.source_id]
        timetable = self.timetable(request.target_version)
        evidence = Evidence(
            source_id=request.source_id,
            source_fingerprint=timetable.reel_fingerprints()[request.source_id],
            first_frame_hash=reel.frame_hash(request.src.start),
            last_frame_hash=reel.frame_hash(request.src.end - 1),
            target_version=request.target_version,
            timetable_fingerprint=timetable.fingerprint,
        )
        return VerifiedSegment(
            target_version=request.target_version,
            source_id=request.source_id,
            src=request.src,
            target=coverage,
            rate=piece.rate,
            manifest_id="request:" + request.request_id,
            evidence=evidence,
        )

    @staticmethod
    def _covering_piece_for_request(mapping: EditMapping, request: SegmentRequest) -> Optional[Piece]:
        for piece in mapping.pieces:
            if piece.source_id != request.source_id:
                continue
            if piece.orig.start <= request.src.start and request.src.end <= piece.orig.end:
                return piece
        return None

    # -- cross-version guard ---------------------------------------------

    def assert_source_identity(
        self,
        *,
        source_id: str,
        src: FrameRange,
        from_version: str,
        to_version: str,
    ) -> VerifiedSegment:
        """Prove an original frame range in one version is the same material.

        This is the guard that stops a promo-version subtitle from being moved
        onto a feature version just because it sits at the same timecode.  The
        original frames must be byte-identical and present in both versions.
        """

        if from_version not in self._timetables or to_version not in self._timetables:
            raise IndexError_("both versions must have registered timetables")
        src_tt = self._timetables[from_version]
        dst_tt = self._timetables[to_version]
        src_reel = src_tt.reels.get(source_id)
        dst_reel = dst_tt.reels.get(source_id)
        if src_reel is None or dst_reel is None:
            raise ManifestMismatch(
                f"source reel {source_id!r} is not present in both versions"
            )
        if src_reel.fingerprint != dst_reel.fingerprint:
            raise ManifestMismatch(
                f"source reel {source_id!r} differs between {from_version!r} and "
                f"{to_version!r}; original frames are not identical"
            )
        if not dst_reel.full_range.contains_range(src):
            raise ManifestMismatch(
                f"range {src} is outside actual reel {source_id!r} in {to_version!r}"
            )
        mapping = self.mapping(to_version)
        target = mapping.target_range_for(src, source_id)
        return VerifiedSegment(
            target_version=to_version,
            source_id=source_id,
            src=src,
            target=target,
            rate=Fraction(1),
            manifest_id="identity-check",
            evidence=Evidence(
                source_id=source_id,
                source_fingerprint=dst_reel.fingerprint,
                first_frame_hash=dst_reel.frame_hash(src.start),
                last_frame_hash=dst_reel.frame_hash(src.end - 1),
                target_version=to_version,
                timetable_fingerprint=dst_tt.fingerprint,
            ),
        )
