"""Execution desk.

Turns a researcher's :class:`ConditionalOrder` into an actual position using
constraints the *desk* owns (the researcher never sees these):

* contract multiplier (cash per point),
* minimum / whole-lot size (orders are rounded DOWN to whole lots),
* expiry rules (cannot open on/after the close cutoff; must be flat by LTD),
* a marketable price limit, and
* the day's executable order book (a real walk, level by level).

Every drop is reported so the remaining exposure (``residual``) is explained:
whole-lot clamping vs. book liquidity.  The residual is valued in cash at the
best reachable price, so the desk can answer "how much exposure is left".
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import List, Optional, Tuple

from .model import (
    ConditionalOrder,
    ExecutionReport,
    ExpiryNotice,
    FillDetail,
    OrderBook,
    ReportStatus,
    Side,
)

D = Decimal


class ExecutionConstraints:
    def __init__(
        self,
        contract_size: int,
        min_lot: int = 1,
        lot_step: Optional[int] = None,
    ) -> None:
        if contract_size <= 0:
            raise ValueError("contract_size must be positive")
        if min_lot <= 0:
            raise ValueError("min_lot must be positive")
        self.contract_size = contract_size
        self.min_lot = min_lot
        self.lot_step = lot_step if lot_step is not None else min_lot
        if self.lot_step <= 0:
            raise ValueError("lot_step must be positive")

    def clamp_to_lots(self, contracts: int) -> Tuple[int, int]:
        """Return ``(tradable_contracts, dropped_contracts)``.

        Tradable size is the largest multiple of ``lot_step`` that is
        ``<= requested``; anything below one lot trades zero.
        """
        if contracts <= 0:
            return 0, 0
        if contracts < self.min_lot:
            return 0, contracts
        lots = contracts // self.lot_step
        tradable = lots * self.lot_step
        if tradable < self.min_lot:
            return 0, contracts
        return tradable, contracts - tradable


def _price_ok(side: Side, price: Decimal, limit: Optional[Decimal]) -> bool:
    if limit is None:
        return True
    return price <= limit if side == Side.BUY else price >= limit


def walk_book(
    book: OrderBook,
    side: Side,
    contracts: int,
    limit_price: Optional[Decimal] = None,
) -> Tuple[List[FillDetail], int, Optional[Decimal]]:
    """Walk the book for ``contracts`` on ``side``, respecting ``limit_price``.

    A BUY lifts asks whose price is ``<= limit``; a SELL hits bids whose price
    is ``>= limit``.  Returns ``(details, filled_qty, vwap)``.
    """
    levels = book.asks if side == Side.BUY else book.bids
    remaining = contracts
    details: List[FillDetail] = []
    notional = D("0")
    filled = 0
    for lvl in levels:
        if remaining <= 0:
            break
        if not _price_ok(side, lvl.price, limit_price):
            break  # book is price-sorted; nothing further is reachable
        take = min(remaining, lvl.qty)
        if take <= 0:
            continue
        details.append(FillDetail(price=lvl.price, qty=take))
        notional += lvl.price * take
        filled += take
        remaining -= take
    vwap = (notional / filled) if filled else None
    return details, filled, vwap


def execute(
    order: ConditionalOrder,
    constraints: ExecutionConstraints,
    book: OrderBook,
    expiry: Optional[ExpiryNotice],
    execution_date: date,
    opening: bool = True,
    limit_price: Optional[Decimal] = None,
) -> ExecutionReport:
    """Execute a conditional order on ``execution_date``'s book.

    ``opening`` distinguishes a new position from a closing one -- expiry rules
    only block *opening* on/after the cutoff.
    """
    # 0. Month / book sanity: the order names a concrete month; book must match.
    if book.contract != order.month:
        return ExecutionReport(
            order=order,
            status=ReportStatus.REJECTED,
            reason=f"book contract {book.contract} != order month {order.month}",
            execution_date=execution_date,
        )
    if book.trade_date != execution_date:
        return ExecutionReport(
            order=order,
            status=ReportStatus.REJECTED,
            reason=f"book date {book.trade_date} != execution date {execution_date}",
            execution_date=execution_date,
        )

    # 1. Expiry constraint (only blocks opening).
    if expiry is not None and opening and execution_date >= expiry.close_cutoff:
        return ExecutionReport(
            order=order,
            status=ReportStatus.REJECTED,
            reason=(
                f"{order.month} past close cutoff {expiry.close_cutoff} "
                f"(LTD {expiry.last_trading_day}); no new opening allowed"
            ),
            execution_date=execution_date,
        )

    # 2. Whole-lot clamp.
    tradable, dropped = constraints.clamp_to_lots(order.requested_contracts)
    if tradable == 0:
        return ExecutionReport(
            order=order,
            status=ReportStatus.REJECTED,
            reason=(
                f"requested {order.requested_contracts} below minimum lot "
                f"{constraints.min_lot}; nothing tradable"
            ),
            execution_date=execution_date,
            lot_clamped_contracts=0,
            lot_residual=dropped,
            residual_contracts=dropped,
            residual_notional=D("0"),
        )

    # 3. Walk the book within the limit.
    details, filled, vwap = walk_book(book, order.side, tradable, limit_price=limit_price)
    liquidity_residual = tradable - filled
    lot_residual = dropped

    best = book.best_ask() if order.side == Side.BUY else book.best_bid()
    residual_contracts = lot_residual + liquidity_residual
    residual_notional = (
        best * residual_contracts * constraints.contract_size
        if (best is not None and residual_contracts)
        else D("0")
    )

    if filled == 0:
        status = ReportStatus.UNFILLED
        reason = "no executable size at any reachable level within limit"
    elif residual_contracts > 0:
        status = ReportStatus.PARTIAL
        bits = []
        if lot_residual:
            bits.append(f"{lot_residual} dropped by whole-lot rule")
        if liquidity_residual:
            bits.append(f"{liquidity_residual} unfilled within limit (liquidity)")
        reason = "; ".join(bits)
    else:
        status = ReportStatus.FILLED
        reason = "complete"

    return ExecutionReport(
        order=order,
        status=status,
        reason=reason,
        execution_date=execution_date,
        lot_clamped_contracts=tradable,
        lot_residual=lot_residual,
        liquidity_residual=liquidity_residual,
        fills=details,
        filled_contracts=filled,
        vwap=vwap,
        residual_contracts=residual_contracts,
        residual_notional=residual_notional,
        best_price=best,
        limit_price=limit_price,
    )
