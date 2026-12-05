"""Immutable domain objects for the local paper rebalancing desk.

All monetary and weight calculations use :class:`decimal.Decimal`.  The objects
represent the audit-grade facts: quotes, risk target versions, snapshots,
ledger events, fills and decisions.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone, timedelta
from decimal import Decimal
from enum import Enum
from typing import Any, Mapping

CN_TZ = timezone(timedelta(hours=8))
ZERO = Decimal("0")


def D(value: Any) -> Decimal:
    """Convert scenario input (normally a string) to Decimal."""
    if isinstance(value, Decimal):
        return value
    return Decimal(str(value))


def dt(value: str | datetime) -> datetime:
    if isinstance(value, datetime):
        return value
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=CN_TZ)
    return parsed.astimezone(CN_TZ)


def money(value: Decimal | int | str) -> Decimal:
    return D(value).quantize(Decimal("0.01"))


def pct(value: Decimal, digits: int = 4) -> str:
    """Format a fraction as percentage points with fixed digits."""
    q = Decimal(10) ** (-digits)
    return f"{(D(value) * Decimal(100)).quantize(q)}%"


class Side(str, Enum):
    BUY = "BUY"
    SELL = "SELL"


class AssetClass(str, Enum):
    COMMODITY_INDEX = "COMMODITY_INDEX"
    NOTE = "NOTE"
    CASH = "CASH"


class FillStatus(str, Enum):
    FILLED = "FILLED"
    PARTIAL = "PARTIAL"
    BLOCKED = "BLOCKED"


class DecisionAction(str, Enum):
    NO_BREACH = "NO_BREACH"
    NO_FEASIBLE_TRADE = "NO_FEASIBLE_TRADE"
    EXECUTED = "EXECUTED"
    PARTIALLY_EXECUTED = "PARTIALLY_EXECUTED"
    BLOCKED = "BLOCKED"


class EpisodeState(str, Enum):
    OPEN_BLOCKED = "OPEN_BLOCKED"
    OPEN_PENDING = "OPEN_PENDING"
    SUPERSEDED = "SUPERSEDED"
    EXECUTED_PENDING_CONFIRMATION = "EXECUTED_PENDING_CONFIRMATION"
    CLOSED_IN_BAND = "CLOSED_IN_BAND"
    CLOSED_NO_BREACH = "CLOSED_NO_BREACH"


@dataclass(frozen=True)
class Instrument:
    instrument_id: str
    name: str
    asset_class: AssetClass
    risk_line: str
    lot_size: int
    min_order_lots: int = 1
    fee_rate: Decimal = D("0.0002")
    min_fee: Decimal = D("0.00")

    def __post_init__(self) -> None:
        if self.lot_size <= 0:
            raise ValueError("lot_size must be positive")
        if self.min_order_lots <= 0:
            raise ValueError("min_order_lots must be positive")


@dataclass(frozen=True)
class Quote:
    timestamp: datetime
    instrument_id: str
    ref_price: Decimal
    bid: Decimal
    ask: Decimal
    bid_depth_lots: int
    ask_depth_lots: int

    def __post_init__(self) -> None:
        if self.bid > self.ref_price or self.ref_price > self.ask:
            raise ValueError(
                f"invalid quote for {self.instrument_id}: "
                f"bid={self.bid} ref={self.ref_price} ask={self.ask}"
            )
        if self.bid_depth_lots < 0 or self.ask_depth_lots < 0:
            raise ValueError("depth cannot be negative")

    @property
    def mid(self) -> Decimal:
        return (self.bid + self.ask) / Decimal(2)


@dataclass(frozen=True)
class TargetLine:
    line_id: str
    bucket: str
    instrument_id: str | None
    weight: Decimal


@dataclass(frozen=True)
class RiskTarget:
    version: str
    effective_at: datetime
    note: str
    lines: tuple[TargetLine, ...]
    band: Decimal = D("0.005")
    line_bands: Mapping[str, Decimal] | None = None

    def __post_init__(self) -> None:
        total = sum((line.weight for line in self.lines), Decimal(0))
        if total != Decimal(1):
            raise ValueError(f"target weights must sum to 1, got {total}")
        if not (0 < self.band < 1):
            raise ValueError("band must be a fraction between 0 and 1")
        if self.line_bands is not None:
            line_ids = {line.line_id for line in self.lines}
            for line_id, line_band in self.line_bands.items():
                if line_id not in line_ids or not (0 < line_band < 1):
                    raise ValueError(f"invalid per-line band for {line_id}: {line_band}")

    @property
    def weights(self) -> dict[str, Decimal]:
        return {line.line_id: line.weight for line in self.lines}

    def band_for(self, line_id: str) -> Decimal:
        if self.line_bands and line_id in self.line_bands:
            return self.line_bands[line_id]
        return self.band

    def line(self, line_id: str) -> TargetLine:
        for line in self.lines:
            if line.line_id == line_id:
                return line
        raise KeyError(line_id)


@dataclass(frozen=True)
class Deviation:
    line_id: str
    bucket: str
    instrument_id: str | None
    target_weight: Decimal
    actual_weight: Decimal
    deviation: Decimal
    abs_deviation: Decimal
    breached: bool
    band: Decimal

    def as_dict(self) -> dict[str, Any]:
        return {
            "line_id": self.line_id,
            "bucket": self.bucket,
            "instrument_id": self.instrument_id,
            "target_weight": str(self.target_weight),
            "actual_weight": str(self.actual_weight),
            "deviation": str(self.deviation),
            "abs_deviation": str(self.abs_deviation),
            "breached": self.breached,
            "band": str(self.band),
        }


@dataclass(frozen=True)
class Snapshot:
    snapshot_id: str
    portfolio_id: str
    taken_at: datetime
    data_as_of: datetime
    visible_through: datetime
    target_version: str
    target: RiskTarget
    cash: Decimal
    positions_units: Mapping[str, int]
    quotes: Mapping[str, Quote]
    nav: Decimal
    market_value: Decimal
    weights: Mapping[str, Decimal]
    deviations: tuple[Deviation, ...]
    phase: str = "PRE_TRADE"

    def deviation(self, line_id: str) -> Deviation:
        for item in self.deviations:
            if item.line_id == line_id:
                return item
        raise KeyError(line_id)

    def to_audit_dict(self) -> dict[str, Any]:
        return {
            "snapshot_id": self.snapshot_id,
            "portfolio_id": self.portfolio_id,
            "taken_at": self.taken_at.isoformat(),
            "data_as_of": self.data_as_of.isoformat(),
            "visible_through": self.visible_through.isoformat(),
            "phase": self.phase,
            "target_version": self.target_version,
            "target": {
                "version": self.target.version,
                "effective_at": self.target.effective_at.isoformat(),
                "note": self.target.note,
                "band": str(self.target.band),
                "line_bands": None
                if self.target.line_bands is None
                else {k: str(v) for k, v in self.target.line_bands.items()},
                "lines": [
                    {
                        "line_id": line.line_id,
                        "bucket": line.bucket,
                        "instrument_id": line.instrument_id,
                        "weight": str(line.weight),
                    }
                    for line in self.target.lines
                ],
            },
            "cash": str(self.cash),
            "positions_units": dict(self.positions_units),
            "quotes": {
                iid: {
                    "timestamp": q.timestamp.isoformat(),
                    "ref_price": str(q.ref_price),
                    "bid": str(q.bid),
                    "ask": str(q.ask),
                    "bid_depth_lots": q.bid_depth_lots,
                    "ask_depth_lots": q.ask_depth_lots,
                }
                for iid, q in self.quotes.items()
            },
            "nav": str(self.nav),
            "market_value": str(self.market_value),
            "weights": {k: str(v) for k, v in self.weights.items()},
            "deviations": [d.as_dict() for d in self.deviations],
        }


@dataclass(frozen=True)
class Fill:
    fill_id: str
    session_id: str
    portfolio_id: str
    snapshot_id: str
    plan_id: str
    leg_id: str
    timestamp: datetime
    side: Side
    instrument_id: str
    lots: int
    lot_size: int
    units: int
    ref_price: Decimal
    execution_price: Decimal
    gross: Decimal
    fee: Decimal
    cash_delta: Decimal
    depth_before_lots: int
    depth_remaining_lots: int
    status: FillStatus

    def as_dict(self) -> dict[str, Any]:
        return {
            "fill_id": self.fill_id,
            "session_id": self.session_id,
            "portfolio_id": self.portfolio_id,
            "snapshot_id": self.snapshot_id,
            "plan_id": self.plan_id,
            "leg_id": self.leg_id,
            "timestamp": self.timestamp.isoformat(),
            "side": self.side.value,
            "instrument_id": self.instrument_id,
            "lots": self.lots,
            "lot_size": self.lot_size,
            "units": self.units,
            "ref_price": str(self.ref_price),
            "execution_price": str(self.execution_price),
            "gross": str(self.gross),
            "fee": str(self.fee),
            "cash_delta": str(self.cash_delta),
            "depth_before_lots": self.depth_before_lots,
            "depth_remaining_lots": self.depth_remaining_lots,
            "status": self.status.value,
        }


@dataclass(frozen=True)
class LedgerEvent:
    event_id: str
    timestamp: datetime
    portfolio_id: str
    kind: str
    note: str = ""
    instrument_id: str | None = None
    units_delta: int = 0
    cash_delta: Decimal = ZERO
    price: Decimal | None = None
    fill_id: str | None = None

    def as_dict(self) -> dict[str, Any]:
        return {
            "event_id": self.event_id,
            "timestamp": self.timestamp.isoformat(),
            "portfolio_id": self.portfolio_id,
            "kind": self.kind,
            "note": self.note,
            "instrument_id": self.instrument_id,
            "units_delta": self.units_delta,
            "cash_delta": str(self.cash_delta),
            "price": None if self.price is None else str(self.price),
            "fill_id": self.fill_id,
        }


@dataclass(frozen=True)
class OrderLeg:
    leg_id: str
    line_id: str
    instrument_id: str
    side: Side
    desired_lots: int
    gap_value: Decimal
    reason: str


@dataclass(frozen=True)
class Plan:
    plan_id: str
    snapshot_id: str
    target_version: str
    created_at: datetime
    legs: tuple[OrderLeg, ...]
    current_score: Decimal
    projected_score: Decimal
    current_max_abs_deviation: Decimal
    projected_max_abs_deviation: Decimal
    note: str

    def as_dict(self) -> dict[str, Any]:
        return {
            "plan_id": self.plan_id,
            "snapshot_id": self.snapshot_id,
            "target_version": self.target_version,
            "created_at": self.created_at.isoformat(),
            "note": self.note,
            "current_score": str(self.current_score),
            "projected_score": str(self.projected_score),
            "current_max_abs_deviation": str(self.current_max_abs_deviation),
            "projected_max_abs_deviation": str(self.projected_max_abs_deviation),
            "legs": [
                {
                    "leg_id": leg.leg_id,
                    "line_id": leg.line_id,
                    "instrument_id": leg.instrument_id,
                    "side": leg.side.value,
                    "desired_lots": leg.desired_lots,
                    "gap_value": str(leg.gap_value),
                    "reason": leg.reason,
                }
                for leg in self.legs
            ],
        }


@dataclass(frozen=True)
class LegResult:
    leg: OrderLeg
    requested_lots: int
    filled_lots: int
    status: FillStatus | str
    fill_ids: tuple[str, ...]
    reason: str


@dataclass(frozen=True)
class ExecutionResult:
    plan: Plan
    fills: tuple[Fill, ...]
    leg_results: tuple[LegResult, ...]
    starting_cash: Decimal
    ending_cash: Decimal
    turnover_gross: Decimal
    fees: Decimal
    projected_deviations: tuple[Deviation, ...]
    residual_reasons: tuple[str, ...]

    def as_dict(self) -> dict[str, Any]:
        return {
            "plan": self.plan.as_dict(),
            "fills": [f.as_dict() for f in self.fills],
            "leg_results": [
                {
                    "leg_id": r.leg.leg_id,
                    "instrument_id": r.leg.instrument_id,
                    "side": r.leg.side.value,
                    "requested_lots": r.requested_lots,
                    "filled_lots": r.filled_lots,
                    "status": r.status.value if isinstance(r.status, FillStatus) else str(r.status),
                    "fill_ids": list(r.fill_ids),
                    "reason": r.reason,
                }
                for r in self.leg_results
            ],
            "starting_cash": str(self.starting_cash),
            "ending_cash": str(self.ending_cash),
            "turnover_gross": str(self.turnover_gross),
            "fees": str(self.fees),
            "projected_deviations": [d.as_dict() for d in self.projected_deviations],
            "residual_reasons": list(self.residual_reasons),
        }


@dataclass
class TriggerEpisode:
    episode_id: str
    portfolio_id: str
    started_snapshot_id: str
    line_id: str
    instrument_id: str | None
    first_direction: Side
    state: EpisodeState
    opened_at: datetime
    updated_at: datetime
    history: list[dict[str, Any]] = field(default_factory=list)
    closed_at: datetime | None = None
    close_reason: str = ""
    related_decision_ids: list[str] = field(default_factory=list)

    def add_history(self, at: datetime, event: str, **details: Any) -> None:
        self.updated_at = at
        self.history.append({"at": at.isoformat(), "event": event, **details})

    def as_dict(self) -> dict[str, Any]:
        return {
            "episode_id": self.episode_id,
            "portfolio_id": self.portfolio_id,
            "started_snapshot_id": self.started_snapshot_id,
            "line_id": self.line_id,
            "instrument_id": self.instrument_id,
            "first_direction": self.first_direction.value,
            "state": self.state.value,
            "opened_at": self.opened_at.isoformat(),
            "updated_at": self.updated_at.isoformat(),
            "closed_at": None if self.closed_at is None else self.closed_at.isoformat(),
            "close_reason": self.close_reason,
            "related_decision_ids": list(self.related_decision_ids),
            "history": self.history,
        }
