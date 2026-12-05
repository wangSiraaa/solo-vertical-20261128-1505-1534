"""Lot-aware planning and execution against synthetic executable quotes."""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal, ROUND_FLOOR, ROUND_HALF_UP
from typing import Mapping

from .ledger import IdFactory, PortfolioLedger
from .model import (
    D,
    Deviation,
    ExecutionResult,
    Fill,
    FillStatus,
    Instrument,
    LegResult,
    OrderLeg,
    Plan,
    Quote,
    RiskTarget,
    Side,
    Snapshot,
)
from .snapshots import compute_deviations

ZERO = D("0")
ONE = D("1")


@dataclass(frozen=True)
class SessionConstraints:
    session_id: str
    turnover_cap: Decimal | None = None
    fee_rounding: int = 2

    def cap_remaining(self, used_turnover: Decimal) -> Decimal | None:
        if self.turnover_cap is None:
            return None
        return self.turnover_cap - used_turnover


class TurnoverMeter:
    """Gross two-sided traded notional consumed by one trading session."""

    def __init__(self, cap: Decimal | None = None, used: Decimal = ZERO) -> None:
        self.cap = cap
        self.used = D(used)

    @property
    def remaining(self) -> Decimal | None:
        if self.cap is None:
            return None
        return self.cap - self.used

    def can_add(self, gross: Decimal) -> bool:
        return self.cap is None or self.used + gross <= self.cap + D("0.000001")

    def add(self, gross: Decimal) -> None:
        if not self.can_add(gross):
            raise ValueError("turnover cap exceeded")
        self.used += gross


@dataclass(frozen=True)
class CandidateLeg:
    line_id: str
    instrument_id: str
    side: Side
    gap_value: Decimal
    raw_lots: Decimal
    max_lots: int
    reason: str


def _floor_lots(value: Decimal) -> int:
    return int(value.to_integral_value(rounding=ROUND_FLOOR))


def _fee_for(instrument: Instrument, gross: Decimal, rounding: int) -> Decimal:
    fee = gross * instrument.fee_rate
    quant = Decimal(10) ** (-rounding)
    fee = fee.quantize(quant, rounding=ROUND_HALF_UP)
    return max(instrument.min_fee, fee)


def make_fill(
    *,
    fill_id: str,
    session_id: str,
    portfolio_id: str,
    snapshot_id: str,
    plan_id: str,
    leg_id: str,
    timestamp: object,
    side: Side,
    instrument: Instrument,
    lots: int,
    quote: Quote,
    depth_before_lots: int,
) -> Fill:
    if lots <= 0:
        raise ValueError("fill lots must be positive")
    execution_price = quote.ask if side == Side.BUY else quote.bid
    gross = Decimal(lots * instrument.lot_size) * execution_price
    fee = _fee_for(instrument, gross, 2)
    if side == Side.BUY:
        cash_delta = -(gross + fee)
    else:
        cash_delta = gross - fee
    depth_remaining = max(0, depth_before_lots - lots)
    status = FillStatus.FILLED if lots <= depth_before_lots else FillStatus.PARTIAL
    return Fill(
        fill_id=fill_id,
        session_id=session_id,
        portfolio_id=portfolio_id,
        snapshot_id=snapshot_id,
        plan_id=plan_id,
        leg_id=leg_id,
        timestamp=timestamp,
        side=side,
        instrument_id=instrument.instrument_id,
        lots=lots,
        lot_size=instrument.lot_size,
        units=lots * instrument.lot_size,
        ref_price=quote.ref_price,
        execution_price=execution_price,
        gross=gross,
        fee=fee,
        cash_delta=cash_delta,
        depth_before_lots=depth_before_lots,
        depth_remaining_lots=depth_remaining,
        status=status,
    )


def risk_score(deviations: Mapping[str, Deviation]) -> Decimal:
    return sum((item.abs_deviation for item in deviations.values()), ZERO)


def risk_pressure(deviations: Mapping[str, Deviation]) -> Decimal:
    """Sum of deviations beyond each line's own band.

    Deviations inside the risk band are not treated as rebalance pressure, so a
    residual cash line does not dominate the choice of a risk-instrument leg.
    """
    return sum(
        (max(item.abs_deviation - item.band, ZERO) for item in deviations.values()),
        ZERO,
    )


def _build_candidates(
    snapshot: Snapshot,
    instruments: Mapping[str, Instrument],
    constraints: SessionConstraints,
    turnover_used: Decimal,
) -> list[CandidateLeg]:
    candidates: list[CandidateLeg] = []
    remaining_cap = constraints.cap_remaining(turnover_used)
    for deviation in snapshot.deviations:
        if not deviation.breached or deviation.instrument_id is None:
            continue
        instrument = instruments[deviation.instrument_id]
        quote = snapshot.quotes[instrument.instrument_id]
        target_value = deviation.target_weight * snapshot.nav
        current_value = deviation.actual_weight * snapshot.nav
        gap = target_value - current_value

        if gap > ZERO:
            side = Side.BUY
            executable_price = quote.ask
            depth = quote.ask_depth_lots
            raw_lots = gap / (Decimal(instrument.lot_size) * executable_price)
            max_by_depth = depth
            max_by_cash = _floor_lots(
                snapshot.cash / (Decimal(instrument.lot_size) * executable_price)
            )
            max_lots = min(max_by_depth, max_by_cash)
            if remaining_cap is not None:
                max_by_cap = _floor_lots(
                    remaining_cap / (Decimal(instrument.lot_size) * executable_price)
                )
                max_lots = min(max_lots, max_by_cap)
            reason = (
                f"{deviation.line_id} actual {deviation.actual_weight} < target "
                f"{deviation.target_weight}; buy toward target"
            )
        elif gap < ZERO:
            side = Side.SELL
            executable_price = quote.bid
            depth = quote.bid_depth_lots
            raw_lots = -gap / (Decimal(instrument.lot_size) * executable_price)
            sellable_lots = snapshot.positions_units.get(instrument.instrument_id, 0) // (
                instrument.lot_size
            )
            max_lots = min(depth, sellable_lots)
            if remaining_cap is not None:
                max_by_cap = _floor_lots(
                    remaining_cap / (Decimal(instrument.lot_size) * executable_price)
                )
                max_lots = min(max_lots, max_by_cap)
            reason = (
                f"{deviation.line_id} actual {deviation.actual_weight} > target "
                f"{deviation.target_weight}; sell toward target"
            )
        else:
            continue

        if max_lots < instrument.min_order_lots:
            # Keep a candidate with max_lots=0 so the caller can report why no
            # round-lot action is possible.
            candidates.append(
                CandidateLeg(
                    line_id=deviation.line_id,
                    instrument_id=instrument.instrument_id,
                    side=side,
                    gap_value=gap,
                    raw_lots=raw_lots,
                    max_lots=max_lots,
                    reason=reason + f"; only {max_lots} round lot(s) executable",
                )
            )
            continue

        search_upper = min(
            max_lots,
            max(instrument.min_order_lots, _floor_lots(raw_lots) + 2),
        )
        candidates.append(
            CandidateLeg(
                line_id=deviation.line_id,
                instrument_id=instrument.instrument_id,
                side=side,
                gap_value=gap,
                raw_lots=raw_lots,
                max_lots=search_upper,
                reason=reason,
            )
        )
    return candidates


def _sort_requests(requests: list[tuple[CandidateLeg, int]]) -> list[tuple[CandidateLeg, int]]:
    # Risk reduction / sells settle first so the second leg can be a genuine
    # market buy in the same paper session.
    return sorted(
        requests,
        key=lambda item: (
            0 if item[0].side == Side.SELL else 1,
            item[0].line_id,
            item[0].instrument_id,
        ),
    )


def _score_combo(
    snapshot: Snapshot,
    instruments: Mapping[str, Instrument],
    requests: list[tuple[CandidateLeg, int]],
    *,
    turnover_cap: Decimal | None = None,
    turnover_used: Decimal = ZERO,
) -> tuple[Decimal, Decimal, dict[str, Decimal]] | None:
    """Shadow-execute a lot combination and return post-trade risk pressure."""
    cash = snapshot.cash
    positions = dict(snapshot.positions_units)
    gross_total = ZERO
    fee_total = ZERO

    for candidate, lots in _sort_requests(requests):
        if lots == 0:
            continue
        instrument = instruments[candidate.instrument_id]
        quote = snapshot.quotes[candidate.instrument_id]
        price = quote.ask if candidate.side == Side.BUY else quote.bid
        gross = Decimal(lots * instrument.lot_size) * price
        fee = _fee_for(instrument, gross, 2)
        gross_total += gross
        fee_total += fee
        if candidate.side == Side.BUY:
            cash -= gross + fee
            positions[candidate.instrument_id] = (
                positions.get(candidate.instrument_id, 0) + lots * instrument.lot_size
            )
        else:
            cash += gross - fee
            positions[candidate.instrument_id] = (
                positions.get(candidate.instrument_id, 0) - lots * instrument.lot_size
            )
        if cash < 0 or positions[candidate.instrument_id] < 0:
            return None

    if turnover_cap is not None and (
        turnover_used + gross_total > turnover_cap + D("0.000001")
    ):
        return None

    nav = cash
    line_values: dict[str, Decimal] = {}
    for line in snapshot.target.lines:
        if line.instrument_id is None:
            line_values[line.line_id] = cash
        else:
            quote = snapshot.quotes[line.instrument_id]
            line_values[line.line_id] = (
                Decimal(positions.get(line.instrument_id, 0)) * quote.ref_price
            )
            nav += line_values[line.line_id]

    if nav <= 0:
        return None
    weights = {line_id: value / nav for line_id, value in line_values.items()}
    deviations = compute_deviations(snapshot.target, weights)
    deviation_map = {item.line_id: item for item in deviations}
    pressure = risk_pressure(deviation_map)
    max_abs = max((item.abs_deviation for item in deviations), default=ZERO)
    return pressure, max_abs, weights


def choose_plan(
    snapshot: Snapshot,
    instruments: Mapping[str, Instrument],
    constraints: SessionConstraints,
    turnover_used: Decimal = ZERO,
    plan_id: str = "PLAN-SEARCH",
) -> Plan:
    """Choose the feasible round-lot combination that most reduces risk score.

    A tiny breach is not automatically an order: if every executable lot
    combination overshoots or cannot improve the weighted deviation, the plan
    contains no legs and the caller records the unresolved reason.
    """
    current_deviations = {item.line_id: item for item in snapshot.deviations}
    current_score = risk_pressure(current_deviations)
    current_max = max((item.abs_deviation for item in snapshot.deviations), default=ZERO)
    candidates = _build_candidates(snapshot, instruments, constraints, turnover_used)
    actionable = [candidate for candidate in candidates if candidate.max_lots >= 1]
    blocked_candidates = [candidate for candidate in candidates if candidate.max_lots < 1]

    # Enumerate the small lot grid around each exact value-gap.  The grid is
    # intentionally exhaustive for these teaching accounts; selection uses the
    # shadow-executed residual band pressure and deterministic tie-breakers.
    best_combo = _search_best_combo(
        snapshot,
        instruments,
        actionable,
        current_score,
        turnover_cap=constraints.turnover_cap,
        turnover_used=turnover_used,
    )

    legs: list[OrderLeg] = []
    if best_combo is not None:
        for candidate, lots in _sort_requests(best_combo):
            if lots == 0:
                continue
            legs.append(
                OrderLeg(
                    leg_id=f"{plan_id}-LEG-{len(legs) + 1:02d}",
                    line_id=candidate.line_id,
                    instrument_id=candidate.instrument_id,
                    side=candidate.side,
                    desired_lots=lots,
                    gap_value=candidate.gap_value,
                    reason=candidate.reason,
                )
            )

    projected_score = current_score
    projected_max = current_max
    note_parts: list[str] = []
    if legs:
        combo = [(candidate_for_leg(snapshot, instruments, leg), leg.desired_lots) for leg in legs]
        result = _score_combo(
            snapshot,
            instruments,
            combo,
            turnover_cap=constraints.turnover_cap,
            turnover_used=turnover_used,
        )
        if result is not None:
            projected_score, projected_max, _ = result
        note_parts.append(
            f"selected {len(legs)} round-lot leg(s); "
            f"band pressure {current_score:.6f} -> {projected_score:.6f}"
        )
    else:
        breached_lines = [d for d in snapshot.deviations if d.breached]
        if not breached_lines:
            note_parts.append("No risk line is outside its band; no rebalance candidate")
        elif blocked_candidates:
            reasons = "; ".join(
                f"{c.instrument_id} {c.side.value} has no executable round lot"
                for c in blocked_candidates
            )
            note_parts.append("No improving feasible lot combination: " + reasons)
        else:
            note_parts.append(
                "Breach exists but no integer round-lot combination improves the "
                "band pressure after execution prices and fees"
            )

    return Plan(
        plan_id=plan_id,
        snapshot_id=snapshot.snapshot_id,
        target_version=snapshot.target_version,
        created_at=snapshot.taken_at,
        legs=tuple(legs),
        current_score=current_score,
        projected_score=projected_score,
        current_max_abs_deviation=current_max,
        projected_max_abs_deviation=projected_max,
        note=" | ".join(note_parts),
    )


def candidate_for_leg(
    snapshot: Snapshot, instruments: Mapping[str, Instrument], leg: OrderLeg
) -> CandidateLeg:
    quote = snapshot.quotes[leg.instrument_id]
    deviation = snapshot.deviation(leg.line_id)
    gap = deviation.target_weight * snapshot.nav - deviation.actual_weight * snapshot.nav
    price = quote.ask if leg.side == Side.BUY else quote.bid
    raw = abs(gap) / (Decimal(instruments[leg.instrument_id].lot_size) * price)
    return CandidateLeg(
        line_id=leg.line_id,
        instrument_id=leg.instrument_id,
        side=leg.side,
        gap_value=gap,
        raw_lots=raw,
        max_lots=leg.desired_lots,
        reason=leg.reason,
    )


def _search_best_combo(
    snapshot: Snapshot,
    instruments: Mapping[str, Instrument],
    candidates: list[CandidateLeg],
    current_score: Decimal,
    *,
    turnover_cap: Decimal | None = None,
    turnover_used: Decimal = ZERO,
) -> list[tuple[CandidateLeg, int]] | None:
    best_key: tuple[Decimal, Decimal, Decimal, int] | None = None
    best_combo: list[tuple[CandidateLeg, int]] | None = None

    def visit(index: int, chosen: list[tuple[CandidateLeg, int]]) -> None:
        nonlocal best_key, best_combo
        if index == len(candidates):
            result = _score_combo(
                snapshot,
                instruments,
                chosen,
                turnover_cap=turnover_cap,
                turnover_used=turnover_used,
            )
            if result is None:
                return
            score, max_abs, _ = result
            if score >= current_score - D("0.00000001"):
                return
            turnover = ZERO
            lot_count = 0
            for candidate, lots in chosen:
                if lots == 0:
                    continue
                quote = snapshot.quotes[candidate.instrument_id]
                price = quote.ask if candidate.side == Side.BUY else quote.bid
                turnover += Decimal(lots * instruments[candidate.instrument_id].lot_size) * price
                lot_count += lots
            key = (score, max_abs, turnover, lot_count)
            if best_key is None or key < best_key:
                best_key = key
                best_combo = list(chosen)
            return

        candidate = candidates[index]
        for lots in range(0, candidate.max_lots + 1):
            chosen.append((candidate, lots))
            visit(index + 1, chosen)
            chosen.pop()

    visit(0, [])
    return best_combo


def execute_plan(
    *,
    ledger: PortfolioLedger,
    snapshot: Snapshot,
    plan: Plan,
    constraints: SessionConstraints,
    meter: TurnoverMeter,
    fill_ids: IdFactory,
    timestamp: object | None = None,
) -> ExecutionResult:
    at = timestamp or snapshot.taken_at
    fills: list[Fill] = []
    leg_results: list[LegResult] = []
    starting_cash = ledger.cash
    residual_reasons: list[str] = []

    for leg in plan.legs:
        instrument = ledger.instruments[leg.instrument_id]
        quote = snapshot.quotes[leg.instrument_id]
        depth = quote.ask_depth_lots if leg.side == Side.BUY else quote.bid_depth_lots
        if leg.side == Side.SELL:
            sellable = ledger.position_lots(leg.instrument_id)
        else:
            sellable = leg.desired_lots

        price = quote.ask if leg.side == Side.BUY else quote.bid
        lot_value = Decimal(instrument.lot_size) * price
        cap_lots = leg.desired_lots
        if meter.remaining is not None:
            cap_lots = min(
                cap_lots,
                _floor_lots(meter.remaining / lot_value),
            )
        executable = min(leg.desired_lots, depth, sellable, cap_lots)

        if executable < instrument.min_order_lots:
            reason = (
                f"{leg.instrument_id} {leg.side.value}: requested {leg.desired_lots} lot(s), "
                f"depth={depth}, sellable={sellable}, cap_lots={cap_lots}; "
                "no order meets minimum round lot"
            )
            leg_results.append(
                LegResult(
                    leg=leg,
                    requested_lots=leg.desired_lots,
                    filled_lots=0,
                    status=FillStatus.BLOCKED,
                    fill_ids=(),
                    reason=reason,
                )
            )
            residual_reasons.append(reason)
            continue

        fill = make_fill(
            fill_id=fill_ids.next_id(),
            session_id=constraints.session_id,
            portfolio_id=ledger.portfolio_id,
            snapshot_id=snapshot.snapshot_id,
            plan_id=plan.plan_id,
            leg_id=leg.leg_id,
            timestamp=at,
            side=leg.side,
            instrument=instrument,
            lots=executable,
            quote=quote,
            depth_before_lots=depth,
        )
        ledger.apply_fill(fill)
        meter.add(fill.gross)
        fills.append(fill)

        if executable < leg.desired_lots:
            status = FillStatus.PARTIAL
            reason = (
                f"{leg.instrument_id}: filled {executable}/{leg.desired_lots} lots; "
                "remaining deviation is left explicit"
            )
            residual_reasons.append(reason)
        else:
            status = FillStatus.FILLED
            reason = f"{leg.instrument_id}: {executable} lot(s) filled at {fill.execution_price}"

        leg_results.append(
            LegResult(
                leg=leg,
                requested_lots=leg.desired_lots,
                filled_lots=executable,
                status=status,
                fill_ids=(fill.fill_id,),
                reason=reason,
            )
        )

    post_valuation = ledger.valuation(snapshot.quotes, snapshot.target)
    projected_deviations = compute_deviations(snapshot.target, post_valuation.weights)
    for deviation in projected_deviations:
        if deviation.breached:
            residual_reasons.append(
                f"POST {deviation.line_id}: deviation {deviation.deviation} "
                f"outside band ±{deviation.band}"
            )

    return ExecutionResult(
        plan=plan,
        fills=tuple(fills),
        leg_results=tuple(leg_results),
        starting_cash=starting_cash,
        ending_cash=ledger.cash,
        turnover_gross=sum((f.gross for f in fills), ZERO),
        fees=sum((f.fee for f in fills), ZERO),
        projected_deviations=projected_deviations,
        residual_reasons=tuple(residual_reasons),
    )
