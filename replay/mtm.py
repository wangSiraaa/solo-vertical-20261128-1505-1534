"""Mark-to-market, variation margin, and settlement restatement.

Marks are the *latest published settlement visible as of* the mark day.  This
is precisely what makes a late correction matter:

* On day ``D`` the first-published settlement for ``D`` is marked.
* A correction to ``D``'s settlement published on ``D+1`` is invisible on
  ``D`` but visible on ``D+1``.  On ``D+1`` it therefore

    1. **restates** the day-``D`` mark (a prior-period P&L adjustment), and
    2. changes the day-``D+1`` **variation margin**, because VM is measured
       from the (now restated) prior mark.

The two effects net to the same cumulative P&L -- a correction only shifts P&L
*between* days, it does not create or destroy it.  We compute both explicitly.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from typing import Dict, List, Optional

from .model import SETTLEMENT, Fill, Side
from .published import PublishedData

D = Decimal


@dataclass(frozen=True)
class Position:
    contract: str
    signed_contracts: int        # +long / -short
    avg_price: Decimal           # average entry (price points)

    @property
    def is_flat(self) -> bool:
        return self.signed_contracts == 0


@dataclass(frozen=True)
class MTMLine:
    contract: str
    signed_contracts: int
    prior_mark: Optional[Decimal]
    mark: Optional[Decimal]
    price_points: Decimal        # P&L in points (mark - prior)
    cash: Decimal                # price_points * contract_size


@dataclass(frozen=True)
class MTMReport:
    as_of: date
    contract_size: int
    lines: List[MTMLine]
    total_points: Decimal
    total_cash: Decimal

    def by_contract(self) -> Dict[str, MTMLine]:
        return {line.contract: line for line in self.lines}


@dataclass(frozen=True)
class Restatement:
    """A correction to an already-marked settlement day."""

    contract: str
    effective_date: date
    old_value: Optional[Decimal]
    new_value: Optional[Decimal]
    signed_contracts: int
    price_points: Decimal        # (new - old) * signed
    cash: Decimal


def position_from_fill(fill: Fill) -> Position:
    sign = 1 if fill.side == Side.BUY else -1
    return Position(contract=fill.contract, signed_contracts=sign * fill.qty, avg_price=fill.vwap or D("0"))


def mark_for(
    published: PublishedData,
    contract: str,
    effective_date: date,
    as_of: date,
    field: str = SETTLEMENT,
) -> Optional[Decimal]:
    """Settlement for a specific effective date, as visible on ``as_of``."""
    return published.value_on(contract, field, effective_date, as_of)


def latest_mark(
    published: PublishedData,
    contract: str,
    as_of: date,
    field: str = SETTLEMENT,
) -> Optional[Decimal]:
    """Latest settlement visible as of ``as_of`` (latest effective date)."""
    dates = published.effective_dates(contract, field, as_of)
    if not dates:
        return None
    return published.value_on(contract, field, dates[-1], as_of)


def mark_to_market(
    published: PublishedData,
    positions: List[Position],
    as_of: date,
    contract_size: int,
    prior_marks: Optional[Dict[str, Decimal]] = None,
    field: str = SETTLEMENT,
) -> MTMReport:
    """Mark positions at the latest visible settlement.

    * ``prior_marks`` None -> P&L vs each position's own ``avg_price`` (since
      inception).
    * ``prior_marks`` given -> variation margin (mark - prior mark) for the day;
      pass the marks that were used coming into ``as_of``.
    """
    lines: List[MTMLine] = []
    total_points = D("0")
    for pos in positions:
        if pos.is_flat:
            continue
        mark = latest_mark(published, pos.contract, as_of, field=field)
        base = prior_marks.get(pos.contract) if prior_marks else pos.avg_price
        if mark is None or base is None:
            lines.append(
                MTMLine(
                    contract=pos.contract,
                    signed_contracts=pos.signed_contracts,
                    prior_mark=base,
                    mark=mark,
                    price_points=D("0"),
                    cash=D("0"),
                )
            )
            continue
        pts = (mark - base) * pos.signed_contracts
        cash = pts * contract_size
        total_points += pts
        lines.append(
            MTMLine(
                contract=pos.contract,
                signed_contracts=pos.signed_contracts,
                prior_mark=base,
                mark=mark,
                price_points=pts,
                cash=cash,
            )
        )
    return MTMReport(
        as_of=as_of,
        contract_size=contract_size,
        lines=lines,
        total_points=total_points,
        total_cash=total_points * contract_size,
    )


def restatement(
    published: PublishedData,
    position: Position,
    effective_date: date,
    as_of: date,
    old_value: Decimal,
    contract_size: int,
    field: str = SETTLEMENT,
) -> Restatement:
    """P&L adjustment from a settlement correction to an already-marked day.

    ``old_value`` is the first-published value that was originally marked;
    ``as_of`` must be on/after the correction's publication date so the new
    value is visible.
    """
    new_value = published.value_on(position.contract, field, effective_date, as_of)
    if new_value is None or position.is_flat:
        return Restatement(
            contract=position.contract,
            effective_date=effective_date,
            old_value=old_value,
            new_value=new_value,
            signed_contracts=position.signed_contracts,
            price_points=D("0"),
            cash=D("0"),
        )
    pts = (new_value - old_value) * position.signed_contracts
    return Restatement(
        contract=position.contract,
        effective_date=effective_date,
        old_value=old_value,
        new_value=new_value,
        signed_contracts=position.signed_contracts,
        price_points=pts,
        cash=pts * contract_size,
    )
