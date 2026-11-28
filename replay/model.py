"""Immutable data carriers for the rollover replay engine.

Money and prices use :class:`decimal.Decimal` throughout so that point
arithmetic and mark-to-market reconciliation are exact (no binary-float noise
in a task that is *entirely* about a twelve-point discrepancy).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from enum import Enum
from typing import List, Optional

D = Decimal


# --------------------------------------------------------------------------
# Published data taxonomy
# --------------------------------------------------------------------------

SETTLEMENT = "settlement"
OPEN_INTEREST = "open_interest"


@dataclass(frozen=True)
class Observation:
    """A single *published* data point.

    The distinction the whole task hinges on:

    * ``effective_date`` -- the trading day the number describes.
    * ``published_at``   -- the calendar day the number became public.

    A settlement correction carries the *original* ``effective_date`` but a
    later ``published_at`` and a higher ``version``.  A point-in-time query
    keyed on ``published_at`` therefore cannot see it before it was published.
    """

    contract: str
    field: str
    value: Decimal
    effective_date: date
    published_at: date
    version: int = 1
    note: str = ""


@dataclass(frozen=True)
class ExpiryNotice:
    """Last-trading-day notice for a contract.

    ``close_cutoff`` is the first day on which the desk may *not open* a new
    position; an existing position must be flat by ``last_trading_day``.
    """

    contract: str
    last_trading_day: date
    close_cutoff: date
    final_settlement: Optional[Decimal] = None


# --------------------------------------------------------------------------
# Order book
# --------------------------------------------------------------------------

@dataclass(frozen=True)
class BookLevel:
    price: Decimal
    qty: int  # contracts available at this price


@dataclass(frozen=True)
class OrderBook:
    """A day's executable book for one contract.

    ``bids`` are ordered best (highest) first and ``asks`` best (lowest) first.
    Quantities are in whole contracts.
    """

    contract: str
    trade_date: date
    bids: List[BookLevel] = field(default_factory=list)
    asks: List[BookLevel] = field(default_factory=list)

    def best_bid(self) -> Optional[Decimal]:
        return self.bids[0].price if self.bids else None

    def best_ask(self) -> Optional[Decimal]:
        return self.asks[0].price if self.asks else None


# --------------------------------------------------------------------------
# Orders / execution
# --------------------------------------------------------------------------

class Side(str, Enum):
    BUY = "BUY"
    SELL = "SELL"


class ReportStatus(str, Enum):
    FILLED = "FILLED"
    PARTIAL = "PARTIAL"
    REJECTED = "REJECTED"     # refused before touching the book
    UNFILLED = "UNFILLED"     # allowed but nothing available


@dataclass(frozen=True)
class OrderLeg:
    """The month the researcher actually wants, plus provenance.

    ``observation`` is the settlement observation whose publication pushed the
    continuous series over the threshold -- i.e. *the observation version* the
    order is; ``month`` is the concrete contract to trade.
    """

    month: str
    observation: Observation


@dataclass(frozen=True)
class ConditionalOrder:
    """What the researcher hands the desk.

    Note it names a *specific month* and pins the *observation version*, but it
    carries no size logic: the desk owns multiplier, whole lots, expiry rules
    and the book.
    """

    order_id: str
    side: Side
    leg: OrderLeg
    requested_contracts: int
    created_as_of: date
    threshold: Decimal
    change_points: Decimal
    reference_value: Decimal
    continuous_value: Decimal

    @property
    def month(self) -> str:
        return self.leg.month

    @property
    def observation_version(self) -> int:
        return self.leg.observation.version


@dataclass(frozen=True)
class FillDetail:
    price: Decimal
    qty: int


@dataclass(frozen=True)
class Fill:
    """Aggregate execution result for one order."""

    order_id: str
    contract: str
    side: Side
    vwap: Optional[Decimal]
    qty: int
    details: List[FillDetail]


@dataclass(frozen=True)
class ExecutionReport:
    """Outcome of trying to turn a conditional order into a position.

    The residual is broken out so the *reason* exposure remains is explicit:

    * ``lot_residual``       -- contracts dropped by the whole-lot rule.
    * ``liquidity_residual`` -- whole lots the book could not absorb.
    """

    order: ConditionalOrder
    status: ReportStatus
    reason: str
    execution_date: date
    lot_clamped_contracts: int = 0
    lot_residual: int = 0
    liquidity_residual: int = 0
    fills: List[FillDetail] = field(default_factory=list)
    filled_contracts: int = 0
    vwap: Optional[Decimal] = None
    residual_contracts: int = 0
    residual_notional: Decimal = D("0")
    best_price: Optional[Decimal] = None
    limit_price: Optional[Decimal] = None

    @property
    def fill(self) -> Optional[Fill]:
        if self.filled_contracts == 0:
            return None
        return Fill(
            order_id=self.order.order_id,
            contract=self.order.month,
            side=self.order.side,
            vwap=self.vwap,
            qty=self.filled_contracts,
            details=list(self.fills),
        )
