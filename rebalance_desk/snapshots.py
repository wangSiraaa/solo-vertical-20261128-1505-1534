"""Append-only snapshot creation and storage."""

from __future__ import annotations

from collections import OrderedDict
from datetime import datetime
from decimal import Decimal

from .ledger import PortfolioLedger
from .model import (
    Deviation,
    Quote,
    RiskTarget,
    Snapshot,
)


def compute_deviations(
    target: RiskTarget, weights: dict[str, Decimal]
) -> tuple[Deviation, ...]:
    deviations: list[Deviation] = []
    for line in target.lines:
        actual = weights[line.line_id]
        difference = actual - line.weight
        line_band = target.band_for(line.line_id)
        deviations.append(
            Deviation(
                line_id=line.line_id,
                bucket=line.bucket,
                instrument_id=line.instrument_id,
                target_weight=line.weight,
                actual_weight=actual,
                deviation=difference,
                abs_deviation=abs(difference),
                breached=abs(difference) > line_band,
                band=line_band,
            )
        )
    return tuple(deviations)


def build_snapshot(
    snapshot_id: str,
    portfolio_id: str,
    taken_at: datetime,
    target: RiskTarget,
    ledger: PortfolioLedger,
    quotes: dict[str, Quote],
    data_as_of: datetime | None = None,
    phase: str = "PRE_TRADE",
) -> Snapshot:
    valuation = ledger.valuation(quotes, target)
    deviations = compute_deviations(target, valuation.weights)
    as_of = data_as_of or next(iter(quotes.values())).timestamp
    if target.effective_at > taken_at:
        raise ValueError(
            f"target {target.version} is not effective until {target.effective_at} "
            f"but snapshot is taken at {taken_at}"
        )
    return Snapshot(
        snapshot_id=snapshot_id,
        portfolio_id=portfolio_id,
        taken_at=taken_at,
        data_as_of=as_of,
        visible_through=as_of,
        target_version=target.version,
        target=target,
        cash=ledger.cash,
        positions_units=dict(ledger.positions),
        quotes=dict(quotes),
        nav=valuation.nav,
        market_value=valuation.market_value,
        weights=dict(valuation.weights),
        deviations=deviations,
        phase=phase,
    )


class SnapshotStore:
    """Only append is supported; a snapshot's target and knowledge time never change."""

    def __init__(self) -> None:
        self._snapshots: OrderedDict[str, Snapshot] = OrderedDict()

    def append(self, snapshot: Snapshot) -> Snapshot:
        if snapshot.snapshot_id in self._snapshots:
            raise ValueError(f"snapshot {snapshot.snapshot_id} already exists")
        self._snapshots[snapshot.snapshot_id] = snapshot
        return snapshot

    def get(self, snapshot_id: str) -> Snapshot:
        return self._snapshots[snapshot_id]

    def all(self) -> tuple[Snapshot, ...]:
        return tuple(self._snapshots.values())

    def for_portfolio(self, portfolio_id: str) -> tuple[Snapshot, ...]:
        return tuple(
            snapshot
            for snapshot in self._snapshots.values()
            if snapshot.portfolio_id == portfolio_id
        )

    def latest_for_portfolio(self, portfolio_id: str) -> Snapshot:
        for snapshot in reversed(self._snapshots.values()):
            if snapshot.portfolio_id == portfolio_id:
                return snapshot
        raise KeyError(portfolio_id)
