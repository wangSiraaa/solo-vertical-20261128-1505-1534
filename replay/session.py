"""End-to-end orchestration: issue -> execute -> mark -> restate.

This module wires the pieces together into the flows the task asks for and
returns plain dataclasses so a caller (demo, tests) can assert on them.

Key point-in-time semantics demonstrated here
---------------------------------------------
The store may already contain the late correction while we replay an *earlier*
day: ``as_of`` hides it.  A *naive* replay that ignores ``published_at`` and
just takes the highest version leaks future information ("look-ahead").  The
two are compared explicitly in :func:`compare_asof_vs_lookahead`.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import Dict, Optional, Tuple

from . import mtm
from .dual import DualRollResult, RollSchedule, run_dual_roll
from .execution import ExecutionConstraints, execute
from .model import (
    ConditionalOrder,
    ExecutionReport,
    OrderBook,
    Side,
)
from .mtm import MTMReport, Position, Restatement
from .published import PublishedData
from .scenario import Scenario
from .series import Researcher, RollDecision

D = Decimal


def make_constraints(scenario: Scenario) -> ExecutionConstraints:
    return ExecutionConstraints(
        contract_size=scenario.contract_size,
        min_lot=scenario.min_lot,
        lot_step=scenario.lot_step,
    )


def make_researcher(scenario: Scenario) -> Researcher:
    return Researcher(
        near=scenario.near,
        far=scenario.far,
        roll_start=scenario.roll_start,
        threshold=scenario.threshold,
        window_start=scenario.window_start,
        requested_contracts=scenario.requested_contracts,
    )


@dataclass(frozen=True)
class SessionResult:
    decision: RollDecision
    order: Optional[ConditionalOrder]
    report: Optional[ExecutionReport]
    position: Optional[Position]

    @property
    def hit(self) -> bool:
        return self.decision.hit


def issue(
    data: PublishedData,
    scenario: Scenario,
    as_of: date,
    order_id: str = "ORD-ROLL-001",
) -> SessionResult:
    """Researcher decides as of ``as_of`` and, on a hit, emits a conditional
    order pinned to the triggering observation version."""
    r = make_researcher(scenario)
    dec = r.decide(data, as_of)
    if not dec.hit:
        return SessionResult(decision=dec, order=None, report=None, position=None)
    order = r.make_order(dec, order_id=order_id)
    return SessionResult(decision=dec, order=order, report=None, position=None)


def run_execution(
    data: PublishedData,
    scenario: Scenario,
    order: ConditionalOrder,
    exec_day: date,
    books: Dict[Tuple[str, date], OrderBook],
    price_limit: Optional[Decimal] = None,
    book_override: Optional[OrderBook] = None,
) -> ExecutionReport:
    """Desk executes the conditional order on ``exec_day``'s book."""
    cons = make_constraints(scenario)
    book = book_override if book_override is not None else books[(order.month, exec_day)]
    return execute(
        order,
        cons,
        book,
        data.expiry(order.month),
        exec_day,
        opening=True,
        limit_price=price_limit,
    )


def position_from_report(report: ExecutionReport) -> Optional[Position]:
    if report.filled_contracts == 0 or report.vwap is None:
        return None
    sign = 1 if report.order.side == Side.BUY else -1
    return Position(
        contract=report.order.month,
        signed_contracts=sign * report.filled_contracts,
        avg_price=report.vwap,
    )


@dataclass(frozen=True)
class NextDayResult:
    prior_mark: Optional[Decimal]      # exec-day settlement as known on next_day
    mark: Optional[Decimal]            # next-day settlement
    vm: MTMReport
    restatement: Optional[Restatement]
    corrected: bool                    # was a correction visible for the prior day?


def next_day_mark(
    data: PublishedData,
    scenario: Scenario,
    position: Position,
    exec_day: date,
    next_day: date,
) -> NextDayResult:
    """Variation margin from ``exec_day`` to ``next_day``.

    The prior mark is the exec-day settlement *as visible on next_day* -- so a
    correction published on ``next_day`` restates it.  We also compute the
    explicit restatement line when the store holds more than one version for
    the exec-day settlement.
    """
    prior = mtm.mark_for(data, position.contract, exec_day, next_day)
    mark = mtm.latest_mark(data, position.contract, next_day)
    vm = mtm.mark_to_market(
        data,
        [position],
        next_day,
        scenario.contract_size,
        prior_marks={position.contract: prior} if prior is not None else None,
    )
    rest = None
    corrected = False
    versions = data.all_versions(position.contract, "settlement", exec_day)
    visible_versions = [v for v in versions if v.published_at <= next_day]
    if len(visible_versions) > 1:
        corrected = True
        first = min(visible_versions, key=lambda v: (v.version, v.published_at))
        rest = mtm.restatement(
            data,
            position,
            exec_day,
            next_day,
            old_value=first.value,
            contract_size=scenario.contract_size,
        )
    return NextDayResult(
        prior_mark=prior,
        mark=mark,
        vm=vm,
        restatement=rest,
        corrected=corrected,
    )


@dataclass(frozen=True)
class CorrectionReplay:
    """Result of the reviewer's late correction workflow.

    * ``replayed_order`` -- the order re-issued as of its original publication
      date (before the correction existed); it must be byte-identical to the
      order that was actually sent.  A correction cannot retroactively change
      a decision that was already made.
    * ``stale_next`` / ``corrected_next`` -- the next-day variation margin run
      against the store *without* and *with* the correction visible.
    * ``restatement`` -- the prior-day P&L adjustment the correction forces.
    """

    issue_as_of: date
    original_order: ConditionalOrder
    replayed_order: ConditionalOrder
    replay_identical: bool
    stale_next: NextDayResult
    corrected_next: NextDayResult
    restatement: Optional[Restatement]
    vm_shift_points: Decimal     # corrected VM minus stale VM
    vm_shift_cash: Decimal

    @property
    def next_day_differs(self) -> bool:
        return self.stale_next.vm.total_points != self.corrected_next.vm.total_points


def replay_and_correct(
    scenario: Scenario,
    with_correction: PublishedData,
    without_correction: PublishedData,
    books: Dict[Tuple[str, date], OrderBook],
    issue_as_of: Optional[date] = None,
    exec_day: Optional[date] = None,
    next_day: Optional[date] = None,
) -> CorrectionReplay:
    """Replay the issued order at its original publication date, then run the
    next day under both the stale and the corrected settlement.

    The order is executed once, on ``exec_day``, at the *original* (first
    published) exec-day price -- that is what actually traded.  Only the
    marking of the following day changes.
    """
    issue_as_of = issue_as_of or scenario.trigger_day
    exec_day = exec_day or scenario.exec_day
    next_day = next_day or scenario.next_day

    # Order as actually sent (correction not yet published).
    sent = issue(without_correction, scenario, issue_as_of)
    if sent.order is None:
        raise ValueError("expected a hit at the issue date")
    # Replay the same order against the store that now *contains* the
    # correction.  As of ``issue_as_of`` the correction is still hidden, so the
    # order must come out identical.
    replayed = issue(with_correction, scenario, issue_as_of)
    replay_same = replayed.order is not None and replayed.order == sent.order

    # Execute once at the original price (the no-correction store).
    exec_report = run_execution(
        without_correction, scenario, sent.order, exec_day, books,
        price_limit=scenario.price_limit,
    )
    pos = position_from_report(exec_report)
    if pos is None:
        raise ValueError("execution produced no position")

    stale_next = next_day_mark(without_correction, scenario, pos, exec_day, next_day)
    corrected_next = next_day_mark(with_correction, scenario, pos, exec_day, next_day)

    rest = corrected_next.restatement
    shift_pts = corrected_next.vm.total_points - stale_next.vm.total_points
    return CorrectionReplay(
        issue_as_of=issue_as_of,
        original_order=sent.order,
        replayed_order=replayed.order or sent.order,
        replay_identical=replay_same,
        stale_next=stale_next,
        corrected_next=corrected_next,
        restatement=rest,
        vm_shift_points=shift_pts,
        vm_shift_cash=shift_pts * scenario.contract_size,
    )


@dataclass(frozen=True)
class FullRoll:
    """Complete Path-A flow plus the Path-B control run."""

    issue_as_of: date
    exec_day: date
    next_day: date
    session: SessionResult
    report: ExecutionReport
    position: Position
    next: NextDayResult
    dual: Optional[DualRollResult]


def full_path_a(
    data: PublishedData,
    scenario: Scenario,
    books: Dict[Tuple[str, date], OrderBook],
    issue_as_of: Optional[date] = None,
    exec_day: Optional[date] = None,
    next_day: Optional[date] = None,
    price_limit: Optional[Decimal] = None,
    book_override: Optional[OrderBook] = None,
) -> FullRoll:
    issue_as_of = issue_as_of or scenario.trigger_day
    exec_day = exec_day or scenario.exec_day
    next_day = next_day or scenario.next_day

    session = issue(data, scenario, issue_as_of)
    if session.order is None:
        raise ValueError(f"no hit as of {issue_as_of}; cannot execute")
    report = run_execution(
        data, scenario, session.order, exec_day, books,
        price_limit=price_limit if price_limit is not None else scenario.price_limit,
        book_override=book_override,
    )
    pos = position_from_report(report)
    if pos is None:
        raise ValueError("execution produced no position")
    nxt = next_day_mark(data, scenario, pos, exec_day, next_day)
    return FullRoll(
        issue_as_of=issue_as_of,
        exec_day=exec_day,
        next_day=next_day,
        session=session,
        report=report,
        position=pos,
        next=nxt,
        dual=None,
    )


def path_b(
    data: PublishedData,
    scenario: Scenario,
    books: Dict[Tuple[str, date], OrderBook],
    schedule: RollSchedule,
    base_date: Optional[date] = None,
    as_of: Optional[date] = None,
    price_limit: Optional[Decimal] = None,
) -> DualRollResult:
    cons = make_constraints(scenario)
    expiries = {scenario.near: data.expiry(scenario.near), scenario.far: data.expiry(scenario.far)}
    return run_dual_roll(
        data,
        schedule,
        books,
        cons,
        expiries,
        base_date=base_date or scenario.roll_start,
        as_of=as_of or scenario.exec_day,
        threshold=scenario.threshold,
        price_limit=price_limit if price_limit is not None else scenario.price_limit,
    )
