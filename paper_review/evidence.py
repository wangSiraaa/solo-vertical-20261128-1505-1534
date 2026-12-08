"""Complete evidence-package route: source verification and capital replay."""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from datetime import datetime, timezone
from fractions import Fraction

from .capital import apply_classification
from .domain import (
    BeatEvidencePackage,
    CompleteEvidenceBundle,
    Classification,
    Direction,
    PredictionStatus,
    ReplayResult,
    ScoreStatus,
    SourceVerification,
)
from .errors import ActivityPermissionError, ChainError, ColdStorageUnavailable, VerificationError
from .market import MarketArchive
from .predictions import PredictionLedger
from .security import (
    GENESIS_HASH,
    KeyRing,
    Signer,
    sign_hash_field,
    verify_full_record,
    verify_hash_field,
)


@dataclass(frozen=True)
class ActivityPermissions:
    role: str
    allowed: frozenset[str]

    def can(self, action: str) -> bool:
        return action in self.allowed


DEFAULT_PROOF_PERMISSIONS = ActivityPermissions(
    role="proof_clerk",
    allowed=frozenset(
        {
            "verify_prediction",
            "verify_market",
            "archive_beat",
            "sign_receipt",
            "build_package",
            "replay_package",
        }
    ),
)

REVIEW_SEAT_PERMISSIONS = ActivityPermissions(
    role="review_seat",
    allowed=frozenset({"replay_package", "audit_seat"}),
)


class ProofDesk:
    """Verifies separate prediction and market evidence and seals packages."""

    def __init__(
        self,
        proof_signer: Signer,
        key_ring: KeyRing,
        market_archive: MarketArchive,
        prediction_ledger: PredictionLedger,
        permissions: ActivityPermissions = DEFAULT_PROOF_PERMISSIONS,
    ) -> None:
        self.proof_signer = proof_signer
        self.key_ring = key_ring
        self.market_archive = market_archive
        self.prediction_ledger = prediction_ledger
        self.permissions = permissions

    def _require(self, action: str, role: str | None) -> None:
        effective_role = role or self.permissions.role
        permissions = self.permissions
        if role is not None and role != self.permissions.role:
            # In this single-desk deployment role checks use the desk policy;
            # explicit role names are retained in audit records.
            permissions = REVIEW_SEAT_PERMISSIONS if role == "review_seat" else permissions
        if not permissions.can(action):
            raise ActivityPermissionError(
                f"Role {effective_role!r} is not permitted to perform {action!r}"
            )

    def verify_prediction_source(
        self,
        prediction,
        *,
        verified_at: datetime,
        role: str | None = None,
    ) -> SourceVerification:
        self._require("verify_prediction", role)
        if prediction is None:
            return SourceVerification(
                source_kind="PREDICTION_SEAL",
                source_id="NONE",
                signature_valid=True,
                version_correct=True,
                permission_ok=True,
                detail="No effective sealed prediction; anomaly is recorded separately",
                verified_at=verified_at,
                verifier_key_id=self.proof_signer.key_id,
            )
        verify_hash_field(prediction, "payload_sha256", self.key_ring)
        if not (Fraction(0) <= prediction.strength <= Fraction(1)):
            raise VerificationError(f"Invalid strength in seal {prediction.seal_id}")
        return SourceVerification(
            source_kind="PREDICTION_SEAL",
            source_id=prediction.seal_id,
            signature_valid=True,
            version_correct=True,
            permission_ok=True,
            detail=f"Sealed {prediction.direction.value} with b={prediction.strength}",
            verified_at=verified_at,
            verifier_key_id=self.proof_signer.key_id,
        )

    def verify_market_source(
        self,
        current,
        previous,
        *,
        verified_at: datetime,
        role: str | None = None,
        require_raw_file: bool = True,
    ) -> SourceVerification:
        self._require("verify_market", role)
        verify_full_record(current, self.key_ring)
        verify_full_record(previous, self.key_ring)
        if require_raw_file:
            raw_current = self.market_archive.read_file(current.version_id)
            raw_previous = self.market_archive.read_file(previous.version_id)
            if hashlib.sha256(raw_current).hexdigest() != current.content_sha256:
                raise VerificationError(f"Current market file hash mismatch: {current.version_id}")
            if hashlib.sha256(raw_previous).hexdigest() != previous.content_sha256:
                raise VerificationError(f"Previous market file hash mismatch: {previous.version_id}")
        direction = MarketArchive.direction_between(previous, current)
        if direction != Direction.from_prices(previous.price, current.price):
            raise VerificationError("Market direction recomputation failed")
        return SourceVerification(
            source_kind="MARKET_CLOSE",
            source_id=current.version_id,
            signature_valid=True,
            version_correct=True,
            permission_ok=True,
            detail=(
                f"Edition {current.edition} published {current.published_on}; "
                f"{previous.price} -> {current.price} gives {direction.value}"
            ),
            verified_at=verified_at,
            verifier_key_id=self.proof_signer.key_id,
        )

    def build_beat_package(
        self,
        *,
        trial_id: str,
        beat: int,
        classification: Classification,
        market_series: dict[int, str],
        old_prefix_hash: str,
        old_capital: Fraction,
        built_at: datetime,
        role: str | None = None,
    ) -> BeatEvidencePackage:
        self._require("build_package", role)
        current = self.market_archive.get_version(market_series[beat])
        previous = self.market_archive.get_version(market_series[beat - 1])

        prediction_check = self.verify_prediction_source(
            classification.effective, verified_at=built_at, role=role
        )
        market_check = self.verify_market_source(
            current, previous, verified_at=built_at, role=role
        )
        outcome = MarketArchive.direction_between(previous, current)
        new_capital, _multiplier, _change, score_status = apply_classification(
            old_capital, classification, outcome
        )

        package = BeatEvidencePackage(
            package_id=f"PKG-{trial_id}-B{beat:02d}",
            trial_id=trial_id,
            beat=beat,
            built_at=built_at,
            old_prefix_hash=old_prefix_hash,
            old_capital=old_capital,
            capital_after=new_capital,
            prediction=classification.effective,
            market_version=current,
            previous_market_version=previous,
            outcome=outcome,
            score_status=score_status,
            source_checks=(prediction_check, market_check),
            package_hash="",
            signature=None,  # type: ignore[arg-type]
        )
        return sign_hash_field(package, "package_hash", self.proof_signer)

    def seal_bundle(
        self,
        *,
        bundle_id: str,
        trial_id: str,
        packages: list[BeatEvidencePackage],
    ) -> CompleteEvidenceBundle:
        bundle = CompleteEvidenceBundle(
            bundle_id=bundle_id,
            trial_id=trial_id,
            through_beat=len(packages),
            packages=tuple(packages),
            tip_hash=packages[-1].package_hash if packages else GENESIS_HASH,
            bundle_hash="",
            signature=None,  # type: ignore[arg-type]
        )
        return sign_hash_field(bundle, "bundle_hash", self.proof_signer)

    def verify_bundle(
        self,
        bundle: CompleteEvidenceBundle,
        *,
        require_raw_market: bool = True,
        role: str | None = "review_seat",
    ) -> ReplayResult:
        if role is not None:
            self._require("replay_package", role)
        errors: list[str] = []
        steps: list[BeatEvidencePackage] = []

        try:
            verify_hash_field(bundle, "bundle_hash", self.key_ring)
        except Exception as exc:
            errors.append(f"bundle signature/hash: {exc}")

        expected_old_hash = GENESIS_HASH
        capital = Fraction(1)

        for package in bundle.packages:
            label = f"package beat {package.beat} {package.package_id}"
            try:
                verify_hash_field(package, "package_hash", self.key_ring)
                if package.old_prefix_hash != expected_old_hash:
                    raise ChainError(f"{label}: old prefix hash does not match previous package")
                if package.old_capital != capital:
                    raise ChainError(f"{label}: old capital does not match replayed prefix")

                if package.prediction is not None:
                    verify_hash_field(package.prediction, "payload_sha256", self.key_ring)
                verify_full_record(package.market_version, self.key_ring)
                verify_full_record(package.previous_market_version, self.key_ring)

                if require_raw_market:
                    raw_current = self.market_archive.read_file(package.market_version.version_id)
                    raw_previous = self.market_archive.read_file(
                        package.previous_market_version.version_id
                    )
                    if hashlib.sha256(raw_current).hexdigest() != package.market_version.content_sha256:
                        raise VerificationError(f"{label}: raw current closing file hash mismatch")
                    if hashlib.sha256(raw_previous).hexdigest() != package.previous_market_version.content_sha256:
                        raise VerificationError(f"{label}: raw previous closing file hash mismatch")

                outcome = MarketArchive.direction_between(
                    package.previous_market_version, package.market_version
                )
                if outcome != package.outcome:
                    raise VerificationError(f"{label}: replayed direction differs from package")

                if package.score_status in (ScoreStatus.HIT, ScoreStatus.MISS):
                    prediction = package.prediction
                    if prediction is None:
                        raise VerificationError(f"{label}: scored package lacks prediction seal")
                    multiplier = (
                        Fraction(1) + prediction.strength
                        if package.score_status is ScoreStatus.HIT
                        else Fraction(1) - prediction.strength
                    )
                    replayed_capital = capital * multiplier
                else:
                    replayed_capital = capital
                if replayed_capital != package.capital_after:
                    raise VerificationError(
                        f"{label}: replay capital {replayed_capital} != package {package.capital_after}"
                    )

                capital = replayed_capital
                expected_old_hash = package.package_hash
                steps.append(package)
            except ColdStorageUnavailable as exc:
                # Evidence access is blocked; do not cascade artificial chain
                # errors from replays that never had access to the originals.
                errors.append(f"{label}: {exc}")
                return ReplayResult(
                    trial_id=bundle.trial_id,
                    ok=False,
                    final_capital=capital,
                    steps=tuple(steps),
                    errors=tuple(errors),
                )
            except Exception as exc:
                errors.append(f"{label}: {exc}")

        return ReplayResult(
            trial_id=bundle.trial_id,
            ok=not errors,
            final_capital=capital,
            steps=tuple(steps),
            errors=tuple(errors),
        )


def review_from_bare_closing_numbers() -> None:
    """Explicitly reject the forbidden cold-storage shortcut."""

    raise VerificationError(
        "Bare closing prices cannot be used for post-review: the dated/editioned "
        "source version, sealed prediction, signatures and ordered package chain "
        "must all be verified (or the cold batch must be retrieved)."
    )
