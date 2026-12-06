"""Historical-receipt gateway for researcher queries."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from fractions import Fraction

from .capital import first_crossing, legal_prefix_receipts
from .domain import SignedCapitalPrefix
from .errors import VerificationError
from .predictions import PredictionLedger
from .security import KeyRing, Signer, sign_hash_field, verify_hash_field


@dataclass(frozen=True)
class HistoricalReceipt:
    receipt_id: str
    trial_id: str
    issued_at: datetime
    through_beat: int
    scopes: tuple[str, ...]
    prefix_tip_hash: str
    receipt_hash: str = ""
    signature: object = None


class ResearchQueryDesk:
    """Issues a signed historical receipt and answers scoped queries."""

    def __init__(self, key_ring: KeyRing, ledger: PredictionLedger) -> None:
        self.key_ring = key_ring
        self.ledger = ledger
        self.prefixes: dict[str, SignedCapitalPrefix] = {}

    def register_prefix(self, prefix: SignedCapitalPrefix) -> None:
        self.prefixes[prefix.trial_id] = prefix

    def issue_receipt(
        self,
        *,
        receipt_id: str,
        trial_id: str,
        issued_at: datetime,
        through_beat: int | None = None,
        signer: Signer,
    ) -> HistoricalReceipt:
        prefix = self.prefixes[trial_id]
        limit = through_beat or prefix.through_beat
        if not 1 <= limit <= prefix.through_beat:
            raise ValueError("Historical receipt prefix beat is out of range")
        receipt = HistoricalReceipt(
            receipt_id=receipt_id,
            trial_id=trial_id,
            issued_at=issued_at,
            through_beat=limit,
            scopes=("PREFIX", "TIMING", "FIRST_CROSSING"),
            prefix_tip_hash=prefix.receipts[limit - 1].receipt_hash,
            receipt_hash="",
            signature=None,
        )
        return sign_hash_field(receipt, "receipt_hash", signer)

    def _authorize(self, receipt: HistoricalReceipt, scope: str) -> SignedCapitalPrefix:
        verify_hash_field(receipt, "receipt_hash", self.key_ring)
        if scope not in receipt.scopes:
            raise PermissionError(f"Historical receipt {receipt.receipt_id} lacks scope {scope}")
        prefix = self.prefixes[receipt.trial_id]
        if receipt.prefix_tip_hash != prefix.receipts[receipt.through_beat - 1].receipt_hash:
            raise VerificationError("Historical receipt points to a different prefix tip")
        return prefix

    def query_prefix(self, receipt: HistoricalReceipt, through_beat: int) -> dict:
        prefix = self._authorize(receipt, "PREFIX")
        if through_beat > receipt.through_beat:
            raise ValueError("Requested prefix exceeds the historical receipt's certified range")
        receipts = legal_prefix_receipts(prefix, through_beat)
        return {
            "receipt_id": receipt.receipt_id,
            "trial_id": receipt.trial_id,
            "through_beat": through_beat,
            "capital": receipts[-1].capital_after if receipts else Fraction(1),
            "receipt_hashes": [r.receipt_hash for r in receipts],
            "receipts": receipts,
        }

    def query_beat_timing(self, receipt: HistoricalReceipt, beat: int) -> dict:
        self._authorize(receipt, "TIMING")
        if beat > receipt.through_beat:
            raise ValueError("Requested beat exceeds the historical receipt's certified range")
        classification = self.ledger.get_classification(receipt.trial_id, beat)
        timing = classification.timing
        return {
            "receipt_id": receipt.receipt_id,
            "trial_id": receipt.trial_id,
            "beat": beat,
            "classification": classification.status.value,
            "reason": classification.reason,
            "market_published_at": timing.market_published_at,
            "result_revealed_at": timing.result_revealed_at,
            "prediction_arrived_at": timing.prediction_arrived_at,
            "prediction_sealed_at": timing.prediction_sealed_at,
            "effective_seal_id": classification.effective.seal_id if classification.effective else None,
            "late_seal_ids": [s.seal_id for s in classification.late_seals],
            "ambiguous_seal_ids": [s.seal_id for s in classification.ambiguous_seals],
        }

    def query_first_crossing(self, receipt: HistoricalReceipt, threshold: Fraction | str) -> dict:
        prefix = self._authorize(receipt, "FIRST_CROSSING")
        threshold_value = Fraction(threshold) if isinstance(threshold, str) else threshold
        # Query only the legal prefix certified by this historical receipt.
        receipts = prefix.receipts[: receipt.through_beat]
        beat, receipt_record = first_crossing(receipts, threshold_value)
        return {
            "receipt_id": receipt.receipt_id,
            "trial_id": receipt.trial_id,
            "threshold": threshold_value,
            "first_cross_beat": beat,
            "crossing_receipt_id": receipt_record.receipt_id if receipt_record else None,
            "capital_at_cross": receipt_record.capital_after if receipt_record else None,
            "certified_through_beat": receipt.through_beat,
        }
