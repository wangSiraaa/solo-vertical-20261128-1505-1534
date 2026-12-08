"""Paper-strategy post-market review software.

The package implements exact rational capital accounting, versioned market
data, sealed prediction intake, signed receipt/prefix evidence, complete
evidence-package replay, first-crossing seat allocation and reconciliation.
"""

from .domain import (
    Allocation,
    Direction,
    EvidenceRoute,
    ReviewCase,
    SeatSpec,
    Window,
)
from .system import PaperReviewSystem, RouteRun

__all__ = [
    "Allocation",
    "Direction",
    "EvidenceRoute",
    "PaperReviewSystem",
    "ReviewCase",
    "RouteRun",
    "SeatSpec",
    "Window",
]

__version__ = "1.0.0"
