"""Path B -- dual-contract position with an explicit roll schedule.

Instead of splicing a single continuous price series, hold *both* listed
months and accumulate the price-point P&L of the actual book day by day.  An
explicit schedule states the target holdings (near lots, far lots) on each
roll day; whenever both legs change on the same day the desk must trade **both
legs** at that day's book -- the transition period genuinely needs simultaneous
two-leg trading.

Path A and Path B answer different questions and both are valid:

* Path A measures the *level change of a normalized spliced series* (a +12
  roll reads as +12 points), independent of size.
* Path B measures *realized price-point P&L of the lots actually carried*,
  so it scales with size and is larger for a 25-lot book.

Both complete the same physical roll: near exposure is replaced by far
exposure before the near closes.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import Dict, List, Optional, Tuple

from .execution import ExecutionConstraints, execute
from .model import (
    SETTLEMENT,
    ConditionalOrder,
    ExecutionReport,
    ExpiryNotice,
    Observation,
    OrderBook,
    OrderLeg,
    Side,
)
from .published import PublishedData

D = Decimal


@dataclass(frozen=True)
class ScheduleStep:
    """Target holdings *after* trading on ``trade_date``."""

    trade_date: date
    near_lots: int
    far_lots: int


@dataclass(frozen=True)
class RollSchedule:
    near: str
    far: str
    start_near_lots: int
    start_far_lots: int
    steps: Tuple[ScheduleStep, ...]

    def sorted_steps(self) -> List[ScheduleStep]:
        return sorted(self.steps, key=lambda s: s.trade_date)

    @property
    def start_holdings(self) -> Tuple[int, int]:
        return self.start_near_lots, self.start_far_lots


@dataclass(frozen=True)
class LegTrade:
    trade_date: date
    side: Side
    contract: str
    lots: int
    report: ExecutionReport


@dataclass(frozen=True)
class DailyPoints:
    effective_date: date
    near_lots: int          # held *coming into* this date
    far_lots: int
    near_settle: Optional[Decimal]
    far_settle: Optional[Decimal]
    near_change: Decimal    # points P&L on the near leg
    far_change: Decimal     # points P&L on the far leg
    day_points: Decimal
    cum_points: Decimal
    cum_cash: Decimal       # cum_points * contract_size


@dataclass(frozen=True)
class DualRollResult:
    base_date: date
    schedule: RollSchedule
    daily: List[DailyPoints]
    leg_trades: List[LegTrade]
    total_points: Decimal
    contract_size: int
    threshold: Decimal
    final_near_lots: int = 0   # holdings after the last rebalance
    final_far_lots: int = 0

    @property
    def final_near(self) -> int:
        return self.final_near_lots

    @property
    def final_far(self) -> int:
        return self.final_far_lots

    @property
    def total_cash(self) -> Decimal:
        return self.total_points * self.contract_size

    @property
    def hit(self) -> bool:
        return abs(self.total_points) >= self.threshold

    def both_legs_traded(self) -> bool:
        by_day: Dict[date, set] = {}
        for t in self.leg_trades:
            by_day.setdefault(t.trade_date, set()).add(t.contract)
        return any(len(v) == 2 for v in by_day.values())


def _settle(published: PublishedData, contract: str, d: date, as_of: date) -> Optional[Decimal]:
    return published.value_on(contract, SETTLEMENT, d, as_of)


def _execute_leg(
    published: PublishedData,
    contract: str,
    side: Side,
    lots: int,
    d: date,
    books: Dict[Tuple[str, date], OrderBook],
    constraints: ExecutionConstraints,
    expiry: Optional[ExpiryNotice],
    price_limit: Optional[Decimal],
) -> ExecutionReport:
    book = books.get((contract, d)) or OrderBook(contract=contract, trade_date=d)
    obs = published.observation_on(contract, SETTLEMENT, d, d) or Observation(
        contract, SETTLEMENT, D("0"), d, d, note="leg (no settlement that day)"
    )
    order = ConditionalOrder(
        order_id=f"DUAL-{d.isoformat()}-{contract}-{side.value}",
        side=side,
        leg=OrderLeg(month=contract, observation=obs),
        requested_contracts=lots,
        created_as_of=d,
        threshold=D("0"),
        change_points=D("0"),
        reference_value=D("0"),
        continuous_value=D("0"),
    )
    # SELL of the near leg is a *closing* trade (close-cutoff must not block
    # unwinding); BUY of the far leg is an opening trade (expiry applies).
    # The desk's marketable limit is a *buy-side cap*, so apply it only to the
    # buy leg; sells are worked at market.
    return execute(
        order,
        constraints,
        book,
        expiry if side == Side.BUY else None,
        d,
        opening=(side == Side.BUY),
        limit_price=price_limit if side == Side.BUY else None,
    )


def run_dual_roll(
    published: PublishedData,
    schedule: RollSchedule,
    books: Dict[Tuple[str, date], OrderBook],
    constraints: ExecutionConstraints,
    expiries: Dict[str, Optional[ExpiryNotice]],
    base_date: date,
    as_of: date,
    threshold: Decimal,
    price_limit: Optional[Decimal] = None,
) -> DualRollResult:
    steps = schedule.sorted_steps()
    near_lots, far_lots = schedule.start_holdings

    prev_near = _settle(published, schedule.near, base_date, as_of)
    prev_far = _settle(published, schedule.far, base_date, as_of)

    daily: List[DailyPoints] = []
    leg_trades: List[LegTrade] = []
    cum = D("0")

    for step in steps:
        d = step.trade_date
        n_settle = _settle(published, schedule.near, d, as_of)
        f_settle = _settle(published, schedule.far, d, as_of)

        near_change = D("0")
        far_change = D("0")
        if n_settle is not None and prev_near is not None and near_lots:
            near_change = (n_settle - prev_near) * near_lots
        if f_settle is not None and prev_far is not None and far_lots:
            far_change = (f_settle - prev_far) * far_lots
        day_pts = near_change + far_change
        cum += day_pts
        daily.append(
            DailyPoints(
                effective_date=d,
                near_lots=near_lots,
                far_lots=far_lots,
                near_settle=n_settle,
                far_settle=f_settle,
                near_change=near_change,
                far_change=far_change,
                day_points=day_pts,
                cum_points=cum,
                cum_cash=cum * constraints.contract_size,
            )
        )

        # Rebalance toward this step's targets.  If both holdings change on the
        # same day, both legs trade -- the simultaneous two-leg transition.
        d_near = step.near_lots - near_lots
        d_far = step.far_lots - far_lots
        if d_near != 0:
            side = Side.SELL if d_near < 0 else Side.BUY
            rep = _execute_leg(
                published, schedule.near, side, abs(d_near), d, books,
                constraints, expiries.get(schedule.near), price_limit,
            )
            leg_trades.append(LegTrade(d, side, schedule.near, abs(d_near), rep))
        if d_far != 0:
            side = Side.SELL if d_far < 0 else Side.BUY
            rep = _execute_leg(
                published, schedule.far, side, abs(d_far), d, books,
                constraints, expiries.get(schedule.far), price_limit,
            )
            leg_trades.append(LegTrade(d, side, schedule.far, abs(d_far), rep))

        near_lots, far_lots = step.near_lots, step.far_lots
        if n_settle is not None:
            prev_near = n_settle
        if f_settle is not None:
            prev_far = f_settle

    return DualRollResult(
        base_date=base_date,
        schedule=schedule,
        daily=daily,
        leg_trades=leg_trades,
        total_points=cum,
        contract_size=constraints.contract_size,
        threshold=threshold,
        final_near_lots=near_lots,
        final_far_lots=far_lots,
    )
