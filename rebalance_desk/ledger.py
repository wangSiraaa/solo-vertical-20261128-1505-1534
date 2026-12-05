"""Paper ledger, valuation and cash-flow / price-P&L bridge."""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from typing import Iterable

from .model import (
    CN_TZ,
    D,
    Fill,
    Instrument,
    LedgerEvent,
    Quote,
    RiskTarget,
    Side,
    dt,
)

ZERO = D("0")


class IdFactory:
    def __init__(self, prefix: str, start: int = 1) -> None:
        self.prefix = prefix
        self.next = start

    def next_id(self) -> str:
        value = f"{self.prefix}-{self.next:04d}"
        self.next += 1
        return value


@dataclass(frozen=True)
class Valuation:
    at: object
    cash: Decimal
    market_value: Decimal
    nav: Decimal
    weights: dict[str, Decimal]


class PortfolioLedger:
    """Mutable paper account.

    The ledger is the only place where cash and effective units change.  Every
    mutation is also retained as an immutable :class:`LedgerEvent`; fills are
    retained separately so execution prices and fees can be audited.
    """

    def __init__(
        self,
        portfolio_id: str,
        instruments: Iterable[Instrument],
        cash: Decimal | str,
        positions_units: dict[str, int] | None = None,
    ) -> None:
        self.portfolio_id = portfolio_id
        self.instruments: dict[str, Instrument] = {
            instrument.instrument_id: instrument for instrument in instruments
        }
        self.cash = D(cash)
        self.positions: dict[str, int] = {
            instrument_id: int(units)
            for instrument_id, units in (positions_units or {}).items()
        }
        self.events: list[LedgerEvent] = []
        self.fills: list[Fill] = []
        self._event_ids = IdFactory(f"EVT-{portfolio_id}")

    def position_lots(self, instrument_id: str) -> int:
        instrument = self.instruments[instrument_id]
        return self.positions.get(instrument_id, 0) // instrument.lot_size

    def add_event(self, event: LedgerEvent) -> None:
        if event.event_id not in {existing.event_id for existing in self.events}:
            self.events.append(event)

    def add_external_cash(
        self,
        at: str | object,
        amount: Decimal | str,
        kind: str,
        note: str,
        event_id: str | None = None,
    ) -> LedgerEvent:
        amount = D(amount)
        event = LedgerEvent(
            event_id=event_id or self._event_ids.next_id(),
            timestamp=dt(at) if isinstance(at, str) else at,
            portfolio_id=self.portfolio_id,
            kind="EXTERNAL_CASH",
            note=note,
            cash_delta=amount,
        )
        self.cash += amount
        self.add_event(event)
        return event

    def add_external_position(
        self,
        at: str | object,
        instrument_id: str,
        units_delta: int,
        mark_price: Decimal | str,
        note: str,
        event_id: str | None = None,
    ) -> LedgerEvent:
        if instrument_id not in self.instruments:
            raise KeyError(instrument_id)
        price = D(mark_price)
        event = LedgerEvent(
            event_id=event_id or self._event_ids.next_id(),
            timestamp=dt(at) if isinstance(at, str) else at,
            portfolio_id=self.portfolio_id,
            kind="EXTERNAL_POSITION",
            note=note,
            instrument_id=instrument_id,
            units_delta=int(units_delta),
            price=price,
            cash_delta=ZERO,
        )
        self.positions[instrument_id] = self.positions.get(instrument_id, 0) + int(
            units_delta
        )
        self.add_event(event)
        return event

    def apply_fill(self, fill: Fill) -> LedgerEvent:
        if fill.portfolio_id != self.portfolio_id:
            raise ValueError("fill belongs to another portfolio")
        instrument = self.instruments[fill.instrument_id]
        if fill.units != fill.lots * instrument.lot_size:
            raise ValueError("fill units must equal lots * lot_size")

        self.cash += fill.cash_delta
        self.positions[fill.instrument_id] = (
            self.positions.get(fill.instrument_id, 0)
            + (fill.units if fill.side == Side.BUY else -fill.units)
        )
        if self.positions[fill.instrument_id] < 0:
            raise ValueError("short position is not allowed in this paper desk")
        if self.cash < 0:
            raise ValueError("cash cannot be negative after a paper fill")

        event = LedgerEvent(
            event_id=f"EVT-{fill.fill_id}",
            timestamp=fill.timestamp,
            portfolio_id=self.portfolio_id,
            kind="TRADE_FILL",
            note=f"{fill.side.value} {fill.lots} lot(s) {fill.instrument_id}",
            instrument_id=fill.instrument_id,
            units_delta=fill.units if fill.side == Side.BUY else -fill.units,
            cash_delta=fill.cash_delta,
            price=fill.execution_price,
            fill_id=fill.fill_id,
        )
        self.add_event(event)
        self.fills.append(fill)
        return event

    def market_value(self, quotes: Mapping[str, Quote]) -> Decimal:
        total = ZERO
        for instrument_id, units in self.positions.items():
            if units == 0:
                continue
            quote = quotes[instrument_id]
            total += Decimal(units) * quote.ref_price
        return total

    def valuation(
        self, quotes: Mapping[str, Quote], target: RiskTarget
    ) -> Valuation:
        market_value = self.market_value(quotes)
        nav = self.cash + market_value
        weights: dict[str, Decimal] = {}
        for line in target.lines:
            if line.instrument_id is None:
                weights[line.line_id] = self.cash / nav if nav else ZERO
            else:
                units = self.positions.get(line.instrument_id, 0)
                quote = quotes[line.instrument_id]
                weights[line.line_id] = (
                    Decimal(units) * quote.ref_price / nav if nav else ZERO
                )
        return Valuation(
            at=next(iter(quotes.values())).timestamp if quotes else None,
            cash=self.cash,
            market_value=market_value,
            nav=nav,
            weights=weights,
        )


@dataclass(frozen=True)
class PerformanceBridge:
    start_nav: Decimal
    end_nav: Decimal
    nav_change: Decimal
    external_cash_flow: Decimal
    external_position_value: Decimal
    fees: Decimal
    execution_shortfall: Decimal
    transaction_drag: Decimal
    market_price_pnl: Decimal
    reconciliation_residual: Decimal

    def as_dict(self) -> dict[str, str]:
        return {key: str(value) for key, value in self.__dict__.items()}


def build_performance_bridge(
    start_valuation: Valuation,
    end_valuation: Valuation,
    ledger: PortfolioLedger,
    start_at: object | None = None,
    end_at: object | None = None,
) -> PerformanceBridge:
    """Separate capital flows and execution drag from mark-to-market P&L.

    The identity is::

        end_nav = start_nav + market_price_pnl + external_flows - transaction_drag

    ``external_flows`` contains cash contributions/withdrawals and the mark
    value of in-kind position additions/removals.  Trades are asset exchanges,
    not external cash flows; fees and bid/ask shortfall are transaction drag.
    The market residual is therefore the price-driven change and cannot absorb
    a new budget or an interim position injection.
    """
    start_time = start_at or start_valuation.at
    end_time = end_at or end_valuation.at

    def in_interval(event_time: object) -> bool:
        if start_time is not None and event_time < start_time:
            return False
        if end_time is not None and event_time > end_time:
            return False
        return True

    external_cash = ZERO
    external_position_value = ZERO
    for event in ledger.events:
        if not in_interval(event.timestamp):
            continue
        if event.kind == "EXTERNAL_CASH":
            external_cash += event.cash_delta
        elif event.kind == "EXTERNAL_POSITION" and event.price is not None:
            external_position_value += Decimal(event.units_delta) * event.price

    fees = ZERO
    shortfall = ZERO
    for fill in ledger.fills:
        if not in_interval(fill.timestamp):
            continue
        fees += fill.fee
        if fill.side == Side.BUY:
            shortfall += Decimal(fill.units) * (
                fill.execution_price - fill.ref_price
            )
        else:
            shortfall += Decimal(fill.units) * (
                fill.ref_price - fill.execution_price
            )

    transaction_drag = fees + shortfall
    nav_change = end_valuation.nav - start_valuation.nav
    external_flows = external_cash + external_position_value
    market_pnl = nav_change - external_flows + transaction_drag
    residual = nav_change - (market_pnl + external_flows - transaction_drag)
    return PerformanceBridge(
        start_nav=start_valuation.nav,
        end_nav=end_valuation.nav,
        nav_change=nav_change,
        external_cash_flow=external_cash,
        external_position_value=external_position_value,
        fees=fees,
        execution_shortfall=shortfall,
        transaction_drag=transaction_drag,
        market_price_pnl=market_pnl,
        reconciliation_residual=residual,
    )
