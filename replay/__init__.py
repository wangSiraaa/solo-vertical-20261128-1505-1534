"""Replay engine for a two-month futures rollover.

Modules
-------
model      : immutable data carriers (observations, books, orders, fills).
published  : point-in-time (as-of) store for *published* research data.
series     : researcher / continuous-series logic (Path A: spread splice).
dual       : dual-contract roll schedule with two-leg trading (Path B).
execution  : execution desk (multiplier, whole lots, expiry, order book).
mtm        : mark-to-market, variation margin, settlement restatement.
session    : end-to-end orchestration (issue -> execute -> mark -> restate).
scenario   : the concrete fictional two-contract dataset.
"""

from .model import (
    Observation,
    ExpiryNotice,
    BookLevel,
    OrderBook,
    OrderLeg,
    ConditionalOrder,
    Fill,
    FillDetail,
    ExecutionReport,
    Side,
    ReportStatus,
    SETTLEMENT,
    OPEN_INTEREST,
)
from .published import PublishedData
from .series import Researcher, RollDecision, continuous_series
from .execution import ExecutionConstraints, execute, walk_book
from . import mtm
from . import dual
from . import session
from . import scenario

__all__ = [
    "Observation",
    "ExpiryNotice",
    "BookLevel",
    "OrderBook",
    "OrderLeg",
    "ConditionalOrder",
    "Fill",
    "FillDetail",
    "ExecutionReport",
    "Side",
    "ReportStatus",
    "SETTLEMENT",
    "OPEN_INTEREST",
    "PublishedData",
    "Researcher",
    "RollDecision",
    "continuous_series",
    "ExecutionConstraints",
    "execute",
    "walk_book",
    "mtm",
    "dual",
    "session",
    "scenario",
]
