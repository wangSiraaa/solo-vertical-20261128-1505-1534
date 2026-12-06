"""Immutable domain records for predictions, markets, receipts and seats."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime
from enum import Enum
from fractions import Fraction

from .security import UNSIGNED, Signature


class Direction(str, Enum):
    UP = "UP"
    DOWN = "DOWN"

    @classmethod
    def from_prices(cls, previous: Fraction, current: Fraction) -> "Direction":
        if previous == current:
            raise ValueError("Adjacent settlement prices must not be equal")
        return cls.UP if current > previous else cls.DOWN

    @property
    def opposite(self) -> "Direction":
        return Direction.DOWN if self is Direction.UP else Direction.UP


class PredictionStatus(str, Enum):
    EFFECTIVE = "EFFECTIVE"
    LATE = "LATE"
    DUPLICATE_AMBIGUOUS = "DUPLICATE_AMBIGUOUS"
    MISSING = "MISSING"


class ScoreStatus(str, Enum):
    HIT = "HIT"
    MISS = "MISS"
    LATE_PREDICTION = "LATE_PREDICTION"
    DUPLICATE_AMBIGUOUS = "DUPLICATE_AMBIGUOUS"
    MISSING_PREDICTION = "MISSING_PREDICTION"


class EvidenceRoute(str, Enum):
    SIGNED_RECEIPT_PREFIX = "SIGNED_RECEIPT_PREFIX"
    COMPLETE_PACKAGE = "COMPLETE_PACKAGE"


@dataclass(frozen=True)
class Window:
    """Inclusive observation window in beat indices."""

    start: int
    end: int

    def __post_init__(self) -> None:
        if not isinstance(self.start, int) or not isinstance(self.end, int):
            raise TypeError("Window bounds must be integer beat numbers")
        if self.start < 1 or self.end < 1:
            raise ValueError("Observation windows use positive beat indices")
        if self.start > self.end:
            raise ValueError("Window start must be <= window end")

    def contains(self, beat: int) -> bool:
        return self.start <= beat <= self.end


@dataclass(frozen=True)
class Allocation:
    """Pre-opening allocation for one trial/answer sheet."""

    trial_id: str
    registration_no: int
    alpha: Fraction
    window: Window
    duty_officer: str
    seat_id: str
    issued_before_open: datetime

    def __post_init__(self) -> None:
        if not self.trial_id:
            raise ValueError("trial_id is required")
        if not isinstance(self.registration_no, int) or self.registration_no <= 0:
            raise ValueError("registration_no must be a positive integer")
        if not isinstance(self.alpha, Fraction):
            raise TypeError("alpha must be a rational Fraction")
        if not (Fraction(0) < self.alpha <= Fraction(1)):
            raise ValueError("alpha must lie in (0, 1]")
        if not self.duty_officer or not self.seat_id:
            raise ValueError("duty_officer and seat_id are required")

    @property
    def threshold(self) -> Fraction:
        return Fraction(1) / self.alpha


@dataclass(frozen=True)
class SeatSpec:
    seat_id: str
    duty_officer: str
    capacity: int = 1

    def __post_init__(self) -> None:
        if not self.seat_id or not self.duty_officer:
            raise ValueError("seat_id and duty_officer are required")
        if self.capacity < 1:
            raise ValueError("Seat capacity must be at least one")


@dataclass(frozen=True)
class AllocationManifest:
    session_id: str
    issued_before_open: datetime
    allocations: tuple[Allocation, ...]
    seats: tuple[SeatSpec, ...]
    manifest_hash: str = ""
    signature: Signature = UNSIGNED

    def allocation(self, trial_id: str) -> Allocation:
        for item in self.allocations:
            if item.trial_id == trial_id:
                return item
        raise KeyError(f"Unknown trial: {trial_id}")

    @property
    def allocation_by_trial(self) -> dict[str, Allocation]:
        return {item.trial_id: item for item in self.allocations}

    @property
    def seat_by_id(self) -> dict[str, SeatSpec]:
        return {item.seat_id: item for item in self.seats}


@dataclass(frozen=True)
class MarketCloseVersion:
    """One dated, editioned closing-data version."""

    version_id: str
    beat: int
    price: Fraction
    published_on: date
    edition: int
    batch_id: str
    file_name: str
    content_sha256: str
    signature: Signature = UNSIGNED

    def __post_init__(self) -> None:
        if self.beat < 0 or self.edition < 1:
            raise ValueError("beat must be >= 0 and edition >= 1")
        if self.price <= 0:
            raise ValueError("Settlement price must be positive")


@dataclass(frozen=True)
class PredictionSeal:
    seal_id: str
    trial_id: str
    beat: int
    direction: Direction
    strength: Fraction
    arrived_at: datetime
    sealed_at: datetime
    version: int
    payload_sha256: str = ""
    signature: Signature = UNSIGNED

    def __post_init__(self) -> None:
        if self.beat < 1:
            raise ValueError("Prediction beat must be positive")
        if not isinstance(self.strength, Fraction) or not (Fraction(0) <= self.strength <= Fraction(1)):
            raise ValueError("strength b must be a rational in [0, 1]")
        if self.version < 1:
            raise ValueError("Seal version must be positive")


@dataclass(frozen=True)
class BeatTiming:
    beat: int
    market_published_at: datetime | None
    result_revealed_at: datetime
    prediction_arrived_at: datetime | None
    prediction_sealed_at: datetime | None


@dataclass(frozen=True)
class AnomalyRecord:
    anomaly_id: str
    trial_id: str
    beat: int
    kind: PredictionStatus
    seal_ids: tuple[str, ...]
    message: str
    recorded_at: datetime


@dataclass(frozen=True)
class Classification:
    trial_id: str
    beat: int
    status: PredictionStatus
    effective: PredictionSeal | None
    on_time_seals: tuple[PredictionSeal, ...]
    late_seals: tuple[PredictionSeal, ...]
    ambiguous_seals: tuple[PredictionSeal, ...]
    timing: BeatTiming
    reason: str


@dataclass(frozen=True)
class CapitalChangeReceipt:
    receipt_id: str
    trial_id: str
    beat: int
    seq: int
    prev_receipt_hash: str
    prev_capital: Fraction
    capital_after: Fraction
    change: Fraction
    score_status: ScoreStatus
    outcome_direction: Direction
    prediction_direction: Direction | None
    strength: Fraction | None
    multiplier: Fraction | None
    prediction_seal_id: str | None
    market_version_id: str
    market_edition: int
    market_published_on: date
    archive_manifest_hash: str
    issued_at: datetime
    signer_key_id: str
    receipt_hash: str = ""
    signature: Signature = UNSIGNED


@dataclass(frozen=True)
class BeatArchiveManifest:
    manifest_id: str
    trial_id: str
    beat: int
    archived_at: datetime
    prediction_status: PredictionStatus
    prediction_seal_id: str | None
    market_version_id: str
    market_edition: int
    market_published_on: date
    market_content_hash: str
    manifest_hash: str = ""
    signature: Signature = UNSIGNED


@dataclass(frozen=True)
class SignedCapitalPrefix:
    trial_id: str
    through_beat: int
    initial_capital: Fraction
    receipts: tuple[CapitalChangeReceipt, ...]
    archive_manifests: tuple[BeatArchiveManifest, ...]
    route: EvidenceRoute
    prefix_hash: str
    prefix_signature: Signature


@dataclass(frozen=True)
class PrefixVerification:
    trial_id: str
    ok: bool
    final_capital: Fraction
    first_cross_beat: int | None
    errors: tuple[str, ...] = ()


@dataclass(frozen=True)
class SourceVerification:
    source_kind: str
    source_id: str
    signature_valid: bool
    version_correct: bool
    permission_ok: bool
    detail: str
    verified_at: datetime
    verifier_key_id: str


@dataclass(frozen=True)
class BeatEvidencePackage:
    package_id: str
    trial_id: str
    beat: int
    built_at: datetime
    old_prefix_hash: str
    old_capital: Fraction
    capital_after: Fraction
    prediction: PredictionSeal | None
    market_version: MarketCloseVersion
    previous_market_version: MarketCloseVersion
    outcome: Direction
    score_status: ScoreStatus
    source_checks: tuple[SourceVerification, ...]
    package_hash: str = ""
    signature: Signature = UNSIGNED


@dataclass(frozen=True)
class CompleteEvidenceBundle:
    bundle_id: str
    trial_id: str
    through_beat: int
    packages: tuple[BeatEvidencePackage, ...]
    tip_hash: str
    bundle_hash: str = ""
    signature: Signature = UNSIGNED


@dataclass(frozen=True)
class ReplayResult:
    trial_id: str
    ok: bool
    final_capital: Fraction
    steps: tuple[CapitalChangeReceipt | BeatEvidencePackage, ...]
    errors: tuple[str, ...] = ()


@dataclass(frozen=True)
class CapitalSnapshot:
    trial_id: str
    beat: int
    capital: Fraction
    first_cross_beat: int | None
    evidence_ref: str


@dataclass(frozen=True)
class ReviewCase:
    case_id: str
    session_id: str
    trial_id: str
    registration_no: int
    seat_id: str
    duty_officer: str
    alpha: Fraction
    window: Window
    assigned_beat: int
    threshold: Fraction
    capital_at_cross: Fraction
    evidence_route: EvidenceRoute
    evidence_ref: str
    allocation_manifest_hash: str
    assigned_at: datetime
    status: str = "ACTIVE"


@dataclass(frozen=True)
class OverflowRecord:
    overflow_id: str
    session_id: str
    beat: int
    trial_id: str
    registration_no: int
    seat_id: str
    first_cross_beat: int
    threshold: Fraction
    capital_at_cross: Fraction
    evidence_ref: str
    reason: str
    recorded_at: datetime


@dataclass(frozen=True)
class LateReviewAttempt:
    attempt_id: str
    session_id: str
    trial_id: str
    requested_at: datetime
    requested_beat: int | None
    decision: str
    existing_case_id: str | None
    detail: str


@dataclass(frozen=True)
class BeatAllocationResult:
    beat: int
    assigned: tuple[ReviewCase, ...]
    overflow: tuple[OverflowRecord, ...]


@dataclass(frozen=True)
class SeatDecisionReceipt:
    """Signed review-seat decision for one finalized beat."""

    receipt_id: str
    session_id: str
    beat: int
    manifest_hash: str
    assigned_case_ids: tuple[str, ...]
    overflow_ids: tuple[str, ...]
    evidence_refs: tuple[str, ...]
    decided_at: datetime
    decision_hash: str = ""
    signature: Signature = UNSIGNED


@dataclass(frozen=True)
class OccupancyAudit:
    session_id: str
    audit_date: date
    manifest_hash: str
    signature_valid: bool
    seats: tuple[dict[str, object], ...]
    cases: tuple[ReviewCase, ...]
    overflow: tuple[OverflowRecord, ...]
    late_attempts: tuple[LateReviewAttempt, ...]
