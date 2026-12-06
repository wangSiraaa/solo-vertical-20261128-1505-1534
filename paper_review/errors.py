"""Domain errors for the paper-strategy post-review system."""

from __future__ import annotations


class PaperReviewError(RuntimeError):
    """Base class for all review-system failures."""


class VerificationError(PaperReviewError):
    """A signature, hash chain, or evidence check failed."""


class SignatureError(VerificationError):
    """A signature did not verify."""


class ChainError(VerificationError):
    """An ordered receipt/prefix chain was broken."""


class ColdStorageUnavailable(PaperReviewError):
    """Raw market evidence is in cold storage and has not been retrieved."""


class AllocationSealedError(PaperReviewError):
    """An attempt was made to change an allocation after the session opened."""


class BeatFinalizedError(PaperReviewError):
    """A beat's seat allocation was finalized more than once."""


class InvalidPredictionError(PaperReviewError):
    """A prediction direction or rational strength is outside the protocol."""


class InsufficientEvidenceError(PaperReviewError):
    """A review cannot be completed from bare numbers without sealed evidence."""


class ActivityPermissionError(PaperReviewError):
    """A proof-desk activity is not allowed for the acting role."""
