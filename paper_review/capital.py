"""Exact rational capital transitions and signed per-beat prefixes."""

from __future__ import annotations

from datetime import datetime
from fractions import Fraction
from typing import Mapping, Sequence

from .domain import (
    BeatArchiveManifest,
    CapitalChangeReceipt,
    Classification,
    Direction,
    EvidenceRoute,
    PrefixVerification,
    PredictionStatus,
    ScoreStatus,
    SignedCapitalPrefix,
)
from .errors import ChainError, VerificationError
from .market import MarketArchive
from .security import (
    GENESIS_HASH,
    UNSIGNED,
    KeyRing,
    Signer,
    sign_hash_field,
    verify_hash_field,
)

_ANOMALY_SCORE_STATUS = {
    PredictionStatus.LATE: ScoreStatus.LATE_PREDICTION,
    PredictionStatus.DUPLICATE_AMBIGUOUS: ScoreStatus.DUPLICATE_AMBIGUOUS,
    PredictionStatus.MISSING: ScoreStatus.MISSING_PREDICTION,
}


def apply_classification(
    capital: Fraction,
    classification: Classification,
    outcome: Direction,
) -> tuple[Fraction, Fraction | None, Fraction, ScoreStatus]:
    """Apply one beat using only the resolved effective sealed prediction."""

    prediction = classification.effective
    if classification.status is not PredictionStatus.EFFECTIVE or prediction is None:
        return (
            capital,
            None,
            Fraction(0),
            _ANOMALY_SCORE_STATUS[classification.status],
        )

    if prediction.direction == outcome:
        score_status = ScoreStatus.HIT
        multiplier = Fraction(1) + prediction.strength
    else:
        score_status = ScoreStatus.MISS
        multiplier = Fraction(1) - prediction.strength
    new_capital = capital * multiplier
    return new_capital, multiplier, new_capital - capital, score_status


def first_crossing(
    receipts: Sequence[CapitalChangeReceipt] | None,
    threshold: Fraction = Fraction(1),
) -> tuple[int | None, CapitalChangeReceipt | None]:
    """Return the first beat at which capital reaches ``threshold``.

    Beat 0 is the opening capital of 1.  Crossing uses inclusive ``>=`` and
    only reports the transition from strictly below the threshold.
    """

    if Fraction(1) >= threshold:
        return 0, None
    previous = Fraction(1)
    for receipt in receipts or ():
        if previous < threshold <= receipt.capital_after:
            return receipt.beat, receipt
        previous = receipt.capital_after
    return None, None


class SignedPrefixBuilder:
    """Builds ordered, individually signed capital change receipts."""

    def __init__(self, allocation, signer: Signer) -> None:
        self.allocation = allocation
        self.signer = signer
        self.trial_id = allocation.trial_id
        self.capital = Fraction(1)
        self.receipts: list[CapitalChangeReceipt] = []
        self.archive_manifests: list[BeatArchiveManifest] = []
        self.previous_receipt_hash = GENESIS_HASH
        self.first_cross_beat: int | None = (
            0 if self.capital >= allocation.threshold else None
        )

    def process_beat(
        self,
        beat: int,
        classification: Classification,
        market_archive: MarketArchive,
        market_series: Mapping[int, str],
        issued_at: datetime,
    ) -> CapitalChangeReceipt:
        current_market_id = market_series[beat]
        previous_market_id = market_series[beat - 1]
        market_version = market_archive.get_version(current_market_id)
        outcome = market_archive.direction_for_beat(current_market_id, previous_market_id)

        new_capital, multiplier, change, score_status = apply_classification(
            self.capital, classification, outcome
        )
        prediction = classification.effective

        manifest = BeatArchiveManifest(
            manifest_id=f"ARCH-{self.trial_id}-B{beat:02d}",
            trial_id=self.trial_id,
            beat=beat,
            archived_at=issued_at,
            prediction_status=classification.status,
            prediction_seal_id=prediction.seal_id if prediction is not None else None,
            market_version_id=current_market_id,
            market_edition=market_version.edition,
            market_published_on=market_version.published_on,
            market_content_hash=market_version.content_sha256,
        )
        manifest = sign_hash_field(manifest, "manifest_hash", self.signer)

        receipt = CapitalChangeReceipt(
            receipt_id=f"RCPT-{self.trial_id}-B{beat:02d}",
            trial_id=self.trial_id,
            beat=beat,
            seq=beat,
            prev_receipt_hash=self.previous_receipt_hash,
            prev_capital=self.capital,
            capital_after=new_capital,
            change=change,
            score_status=score_status,
            outcome_direction=outcome,
            prediction_direction=prediction.direction if prediction is not None else None,
            strength=prediction.strength if prediction is not None else None,
            multiplier=multiplier,
            prediction_seal_id=prediction.seal_id if prediction is not None else None,
            market_version_id=current_market_id,
            market_edition=market_version.edition,
            market_published_on=market_version.published_on,
            archive_manifest_hash=manifest.manifest_hash,
            issued_at=issued_at,
            signer_key_id=self.signer.key_id,
        )
        receipt = sign_hash_field(receipt, "receipt_hash", self.signer)

        self.receipts.append(receipt)
        self.archive_manifests.append(manifest)
        self.capital = new_capital
        self.previous_receipt_hash = receipt.receipt_hash
        if self.first_cross_beat is None and new_capital >= self.allocation.threshold:
            self.first_cross_beat = beat
        return receipt

    def finalize(self) -> SignedCapitalPrefix:
        prefix = SignedCapitalPrefix(
            trial_id=self.trial_id,
            through_beat=len(self.receipts),
            initial_capital=Fraction(1),
            receipts=tuple(self.receipts),
            archive_manifests=tuple(self.archive_manifests),
            route=EvidenceRoute.SIGNED_RECEIPT_PREFIX,
            prefix_hash="",
            prefix_signature=UNSIGNED,
        )
        return sign_hash_field(
            prefix,
            "prefix_hash",
            self.signer,
            signature_field="prefix_signature",
        )


def verify_signed_prefix(
    prefix: SignedCapitalPrefix,
    key_ring: KeyRing,
    threshold: Fraction | None = None,
) -> PrefixVerification:
    errors: list[str] = []

    try:
        verify_hash_field(
            prefix,
            "prefix_hash",
            key_ring,
            signature_field="prefix_signature",
        )
    except Exception as exc:  # collect all evidence failures for reconciliation
        errors.append(f"prefix signature/hash: {exc}")

    manifests_by_beat = {manifest.beat: manifest for manifest in prefix.archive_manifests}
    expected_previous = GENESIS_HASH
    previous_capital = Fraction(1)

    for receipt in prefix.receipts:
        label = f"beat {receipt.beat} receipt {receipt.receipt_id}"
        try:
            verify_hash_field(receipt, "receipt_hash", key_ring)
            if receipt.seq != receipt.beat:
                raise ChainError(f"{label}: sequence {receipt.seq} does not match beat {receipt.beat}")
            if receipt.prev_receipt_hash != expected_previous:
                raise ChainError(f"{label}: previous receipt hash does not match chain tip")
            if receipt.prev_capital != previous_capital:
                raise ChainError(f"{label}: opening capital does not match prior receipt")
            if receipt.capital_after != receipt.prev_capital + receipt.change:
                raise VerificationError(f"{label}: capital change arithmetic does not reconcile")

            manifest = manifests_by_beat.get(receipt.beat)
            if manifest is None:
                raise VerificationError(f"{label}: missing archive manifest")
            if receipt.archive_manifest_hash != manifest.manifest_hash:
                raise VerificationError(f"{label}: receipt does not reference the signed archive manifest")
            verify_hash_field(manifest, "manifest_hash", key_ring)
            if manifest.market_version_id != receipt.market_version_id:
                raise VerificationError(f"{label}: manifest market version differs from receipt")
            if manifest.prediction_seal_id != receipt.prediction_seal_id:
                raise VerificationError(f"{label}: manifest prediction version differs from receipt")

            if receipt.score_status in (ScoreStatus.HIT, ScoreStatus.MISS):
                if receipt.strength is None or receipt.multiplier is None:
                    raise VerificationError(f"{label}: scored receipt lacks strength/multiplier")
                expected_multiplier = (
                    Fraction(1) + receipt.strength
                    if receipt.score_status is ScoreStatus.HIT
                    else Fraction(1) - receipt.strength
                )
                if receipt.multiplier != expected_multiplier:
                    raise VerificationError(f"{label}: multiplier does not match b and hit/miss")
                if receipt.capital_after != receipt.prev_capital * expected_multiplier:
                    raise VerificationError(f"{label}: capital does not equal prior capital times multiplier")
            else:
                if receipt.capital_after != receipt.prev_capital or receipt.change != 0:
                    raise VerificationError(
                        f"{label}: anomalous/unscored beat must carry capital forward unchanged"
                    )
                if receipt.multiplier is not None:
                    raise VerificationError(f"{label}: anomalous beat must not carry a scoring multiplier")
        except Exception as exc:
            errors.append(f"{label}: {exc}")

        expected_previous = receipt.receipt_hash
        previous_capital = receipt.capital_after

    final_capital = prefix.receipts[-1].capital_after if prefix.receipts else Fraction(1)
    crossing_beat: int | None = None
    if threshold is not None:
        crossing_beat, _ = first_crossing(prefix.receipts, threshold)

    return PrefixVerification(
        trial_id=prefix.trial_id,
        ok=not errors,
        final_capital=final_capital,
        first_cross_beat=crossing_beat,
        errors=tuple(errors),
    )


def require_verified(verification: PrefixVerification) -> PrefixVerification:
    if not verification.ok:
        raise VerificationError("Signed prefix verification failed: " + "; ".join(verification.errors))
    return verification


def legal_prefix_receipts(
    prefix: SignedCapitalPrefix, through_beat: int
) -> tuple[CapitalChangeReceipt, ...]:
    if not isinstance(through_beat, int) or through_beat < 1 or through_beat > prefix.through_beat:
        raise ValueError(f"Illegal prefix beat {through_beat}; valid range is 1..{prefix.through_beat}")
    return prefix.receipts[:through_beat]
