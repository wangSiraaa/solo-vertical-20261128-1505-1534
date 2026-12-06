"""Deterministic local scenarios for the two teaching portfolios.

Run with::

    python -m rebalance_desk.cli run --out reports

The numbers are intentionally synthetic and deterministic.  The primary Alpha
timeline contains the tiny boundary overshoot that cannot be improved by one
round lot, followed by a feasible sell-one-lot / buy-one-lot pair.  The
Boundary portfolio exercises the chosen band-cross trigger state machine,
including an unfulfilled first trigger, an opposite signal and re-entry closure.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

from .artifacts import write_json, write_jsonl
from .engine import BandTriggerController, DeskEngine
from .ledger import IdFactory, PortfolioLedger, build_performance_bridge
from .model import (
    CN_TZ,
    D,
    AssetClass,
    Instrument,
    Quote,
    RiskTarget,
    TargetLine,
    dt,
)
from .rebalance import SessionConstraints, TurnoverMeter
from .snapshots import SnapshotStore, build_snapshot

ALPHA_PORTFOLIO = "P-TEACH-ALPHA"
BOUNDARY_PORTFOLIO = "P-BOUNDARY-JITTER"
DAY = "2026-12-04"


def at(hhmm: str) -> str:
    return f"{DAY}T{hhmm}:00+08:00"


def Q(
    timestamp: str,
    instrument_id: str,
    ref: str,
    bid: str,
    ask: str,
    bid_depth_lots: int = 10,
    ask_depth_lots: int = 10,
) -> Quote:
    return Quote(
        timestamp=dt(timestamp),
        instrument_id=instrument_id,
        ref_price=D(ref),
        bid=D(bid),
        ask=D(ask),
        bid_depth_lots=bid_depth_lots,
        ask_depth_lots=ask_depth_lots,
    )


def make_target(
    version: str,
    effective_at: str,
    note: str,
    rows: list[tuple[str, str, str | None, str]],
    band: str = "0.0025",
    line_bands: dict[str, str] | None = None,
) -> RiskTarget:
    lines = tuple(
        TargetLine(
            line_id=line_id,
            bucket=bucket,
            instrument_id=instrument_id,
            weight=D(weight),
        )
        for line_id, bucket, instrument_id, weight in rows
    )
    return RiskTarget(
        version=version,
        effective_at=dt(effective_at),
        note=note,
        lines=lines,
        band=D(band),
        line_bands=None if line_bands is None else {k: D(v) for k, v in line_bands.items()},
    )


ALPHA_INSTRUMENTS: list[Instrument] = [
    Instrument(
        instrument_id="CI_ENERGY",
        name="虚构·曜石能源商品指数",
        asset_class=AssetClass.COMMODITY_INDEX,
        risk_line="RISK_HIGH",
        lot_size=100,
        fee_rate=D("0.0002"),
    ),
    Instrument(
        instrument_id="CI_GRAIN",
        name="虚构·穹谷谷物商品指数",
        asset_class=AssetClass.COMMODITY_INDEX,
        risk_line="RISK_MEDIUM",
        lot_size=100,
        fee_rate=D("0.0002"),
    ),
    Instrument(
        instrument_id="NT_SHORT",
        name="虚构·北辰短期票券",
        asset_class=AssetClass.NOTE,
        risk_line="RISK_LOW",
        lot_size=100,
        fee_rate=D("0.0002"),
    ),
    Instrument(
        instrument_id="NT_LONG",
        name="虚构·北辰两年票券",
        asset_class=AssetClass.NOTE,
        risk_line="RISK_LOW",
        lot_size=100,
        fee_rate=D("0.0002"),
    ),
]

ALPHA_ROWS_V1 = [
    ("LINE_CI_ENERGY", "RISK_HIGH", "CI_ENERGY", "0.30"),
    ("LINE_CI_GRAIN", "RISK_MEDIUM", "CI_GRAIN", "0.20"),
    ("LINE_NT_SHORT", "RISK_LOW", "NT_SHORT", "0.20"),
    ("LINE_NT_LONG", "RISK_LOW", "NT_LONG", "0.20"),
    ("LINE_CASH", "CASH", None, "0.10"),
]

ALPHA_TARGET_V1 = make_target(
    "RT-ALPHA-V1",
    at("09:00"),
    "教学组合正式风险分档 v1：四条可交易风险线各按指数/票券目标，现金为残差预算。",
    ALPHA_ROWS_V1,
    band="0.0025",
    line_bands={"LINE_CASH": "0.05"},
)

ALPHA_TARGET_V1_RESTORED = make_target(
    "RT-ALPHA-V1-RESTORED",
    at("09:40"),
    "实验后恢复 v1 目标内容，以新版本号留痕；权重与风险带与 RT-ALPHA-V1 相同。",
    ALPHA_ROWS_V1,
    band="0.0025",
    line_bands={"LINE_CASH": "0.05"},
)

ALPHA_TARGET_V2 = make_target(
    "RT-ALPHA-V2-ONE-LINE-EDIT",
    at("09:39"),
    "正式目标改一项：LINE_NT_LONG 20%→25%；为保持权重和为 1，现金残差 10%→5%。",
    [
        ("LINE_CI_ENERGY", "RISK_HIGH", "CI_ENERGY", "0.30"),
        ("LINE_CI_GRAIN", "RISK_MEDIUM", "CI_GRAIN", "0.20"),
        ("LINE_NT_SHORT", "RISK_LOW", "NT_SHORT", "0.20"),
        ("LINE_NT_LONG", "RISK_LOW", "NT_LONG", "0.25"),
        ("LINE_CASH", "CASH", None, "0.05"),
    ],
    band="0.0025",
    line_bands={"LINE_CASH": "0.05"},
)


def fresh_alpha_ledger() -> PortfolioLedger:
    return PortfolioLedger(
        ALPHA_PORTFOLIO,
        ALPHA_INSTRUMENTS,
        cash="100000.00",
        positions_units={
            "CI_ENERGY": 3000,  # 30 lots
            "CI_GRAIN": 2500,  # 25 lots
            "NT_SHORT": 2000,  # 20 lots
            "NT_LONG": 2000,  # 20 lots
        },
    )


def alpha_quotes_t0(timestamp: str = at("09:30")) -> dict[str, Quote]:
    return {
        "CI_ENERGY": Q(timestamp, "CI_ENERGY", "100.00", "99.90", "100.10", 20, 20),
        "CI_GRAIN": Q(timestamp, "CI_GRAIN", "80.00", "79.94", "80.06", 20, 20),
        "NT_SHORT": Q(timestamp, "NT_SHORT", "99.00", "98.95", "99.05", 20, 20),
        "NT_LONG": Q(timestamp, "NT_LONG", "101.00", "100.92", "101.08", 20, 20),
    }


def alpha_quotes_t1(timestamp: str = at("09:35")) -> dict[str, Quote]:
    quotes = alpha_quotes_t0(timestamp)
    quotes["NT_LONG"] = Q(timestamp, "NT_LONG", "101.50", "101.47", "101.53", 20, 20)
    return quotes


def alpha_quotes_t2(timestamp: str = at("09:40")) -> dict[str, Quote]:
    return {
        "CI_ENERGY": Q(timestamp, "CI_ENERGY", "100.00", "99.90", "100.10", 20, 20),
        "CI_GRAIN": Q(timestamp, "CI_GRAIN", "80.00", "79.94", "80.06", 20, 20),
        "NT_SHORT": Q(timestamp, "NT_SHORT", "96.00", "95.97", "96.03", 10, 10),
        "NT_LONG": Q(timestamp, "NT_LONG", "104.00", "103.97", "104.03", 10, 10),
    }


def alpha_quotes_t3(timestamp: str = at("09:45")) -> dict[str, Quote]:
    return alpha_quotes_t2(timestamp)


BOUNDARY_INSTRUMENTS: list[Instrument] = [
    Instrument(
        instrument_id="CI_BOUND",
        name="虚构·界河谷物商品指数",
        asset_class=AssetClass.COMMODITY_INDEX,
        risk_line="RISK_HIGH",
        lot_size=100,
        fee_rate=D("0.0002"),
    ),
    Instrument(
        instrument_id="CI_ANCHOR",
        name="虚构·灯塔工业金属商品指数",
        asset_class=AssetClass.COMMODITY_INDEX,
        risk_line="RISK_MEDIUM",
        lot_size=100,
        fee_rate=D("0.0002"),
    ),
    Instrument(
        instrument_id="NT_BOUND",
        name="虚构·岸线票券",
        asset_class=AssetClass.NOTE,
        risk_line="RISK_LOW",
        lot_size=100,
        fee_rate=D("0.0002"),
    ),
    Instrument(
        instrument_id="NT_ANCHOR",
        name="虚构·礁湾票券",
        asset_class=AssetClass.NOTE,
        risk_line="RISK_LOW",
        lot_size=100,
        fee_rate=D("0.0002"),
    ),
]

BOUNDARY_TARGET = make_target(
    "RT-BOUND-V1",
    at("09:55"),
    "边界抖动组合目标：界河谷物指数 50%、灯塔金属指数 15%、岸线票券 25%、礁湾票券 5%、现金 5%；"
    "触发线为界河指数，风险线带 ±0.70pp，现金残差带 ±2.00pp。",
    [
        ("LINE_CI_BOUND", "RISK_HIGH", "CI_BOUND", "0.50"),
        ("LINE_CI_ANCHOR", "RISK_MEDIUM", "CI_ANCHOR", "0.15"),
        ("LINE_NT_BOUND", "RISK_LOW", "NT_BOUND", "0.25"),
        ("LINE_NT_ANCHOR", "RISK_LOW", "NT_ANCHOR", "0.05"),
        ("LINE_CASH", "CASH", None, "0.05"),
    ],
    band="0.007",
    line_bands={"LINE_CASH": "0.02"},
)

BOUNDARY_CONSTRAINTS = SessionConstraints(
    session_id="SESS-BOUND-20261204",
    turnover_cap=D("10000.00"),
)


def fresh_boundary_ledger() -> PortfolioLedger:
    return PortfolioLedger(
        BOUNDARY_PORTFOLIO,
        BOUNDARY_INSTRUMENTS,
        cash="50000.00",
        positions_units={
            "CI_BOUND": 5000,  # 50 lots
            "CI_ANCHOR": 1500,  # 15 lots
            "NT_BOUND": 2500,  # 25 lots
            "NT_ANCHOR": 500,  # 5 lots
        },
    )


def boundary_other_quotes(timestamp: str) -> dict[str, Quote]:
    return {
        "CI_ANCHOR": Q(timestamp, "CI_ANCHOR", "100.00", "99.96", "100.04", 20, 20),
        "NT_BOUND": Q(timestamp, "NT_BOUND", "100.00", "99.95", "100.05", 20, 20),
        "NT_ANCHOR": Q(timestamp, "NT_ANCHOR", "100.00", "99.94", "100.06", 20, 20),
    }


def boundary_quotes_t0() -> dict[str, Quote]:
    t = at("10:00")
    return {
        "CI_BOUND": Q(t, "CI_BOUND", "100.00", "99.96", "100.04", 20, 20),
        **boundary_other_quotes(t),
    }


def boundary_quotes_t1() -> dict[str, Quote]:
    t = at("10:05")
    return {
        # Valid price quote, but zero executable bid depth: no whole lot can be sold.
        "CI_BOUND": Q(t, "CI_BOUND", "103.00", "102.96", "103.04", 0, 5),
        **boundary_other_quotes(t),
    }


def boundary_quotes_t2() -> dict[str, Quote]:
    t = at("10:10")
    return {
        # Opposite-side deviation; ask depth is enough for exactly one capped lot.
        "CI_BOUND": Q(t, "CI_BOUND", "97.00", "96.96", "97.04", 5, 5),
        **boundary_other_quotes(t),
    }


def boundary_quotes_t3() -> dict[str, Quote]:
    t = at("10:15")
    return {
        "CI_BOUND": Q(t, "CI_BOUND", "98.00", "97.96", "98.04", 20, 20),
        **boundary_other_quotes(t),
    }


def _snapshot_summary(snapshot) -> dict[str, Any]:
    return {
        "snapshot_id": snapshot.snapshot_id,
        "taken_at": snapshot.taken_at.isoformat(),
        "data_as_of": snapshot.data_as_of.isoformat(),
        "target_version": snapshot.target_version,
        "target_note": snapshot.target.note,
        "nav": str(snapshot.nav),
        "cash": str(snapshot.cash),
        "positions_units": dict(snapshot.positions_units),
        "weights": {k: str(v) for k, v in snapshot.weights.items()},
        "deviations": [d.as_dict() for d in snapshot.deviations],
    }


def run_alpha_main() -> tuple[dict[str, Any], dict[str, Any]]:
    ledger = fresh_alpha_ledger()
    store = SnapshotStore()
    engine = DeskEngine(snapshot_store=store)
    controller = BandTriggerController(ALPHA_PORTFOLIO, IdFactory("EP-ALPHA-MAIN"))
    constraints = SessionConstraints("SESS-ALPHA-20261204", D("25000.00"))
    meter = TurnoverMeter(constraints.turnover_cap)

    tick_specs = [
        ("T0", at("09:30"), ALPHA_TARGET_V1, alpha_quotes_t0),
        ("T1", at("09:35"), ALPHA_TARGET_V1, alpha_quotes_t1),
        ("T2", at("09:40"), ALPHA_TARGET_V1, alpha_quotes_t2),
        ("T3", at("09:45"), ALPHA_TARGET_V1, alpha_quotes_t3),
        ("T4", at("09:50"), ALPHA_TARGET_V2, lambda ts: alpha_quotes_t3(at("09:50"))),
    ]
    ticks: list[dict[str, Any]] = []
    for tick_id, timestamp, target, quote_builder in tick_specs:
        quotes = quote_builder(timestamp) if quote_builder.__code__.co_argcount else quote_builder()
        snapshot = build_snapshot(
            snapshot_id=f"S-ALPHA-{tick_id}",
            portfolio_id=ALPHA_PORTFOLIO,
            taken_at=dt(timestamp),
            target=target,
            ledger=ledger,
            quotes=quotes,
        )
        store.append(snapshot)
        decision = engine.run_tick(
            ledger=ledger,
            snapshot=snapshot,
            constraints=constraints,
            meter=meter,
            controller=controller,
        )
        ticks.append(
            {
                "tick": tick_id,
                "timestamp": timestamp,
                "snapshot": _snapshot_summary(snapshot),
                "decision": decision,
            }
        )

    old_t1 = store.get("S-ALPHA-T1")
    old_t2 = store.get("S-ALPHA-T2")
    t4 = store.get("S-ALPHA-T4")
    target_version_audit = {
        "rule": "Snapshot is append-only and stores the exact target version, target payload, quote data_as_of and knowledge/taken time.",
        "old_snapshot_t1": {
            "snapshot_id": old_t1.snapshot_id,
            "taken_at": old_t1.taken_at.isoformat(),
            "data_as_of": old_t1.data_as_of.isoformat(),
            "target_version_used": old_t1.target_version,
            "nt_long_target_weight": str(old_t1.target.line("LINE_NT_LONG").weight),
            "nt_long_deviation": str(old_t1.deviation("LINE_NT_LONG").deviation),
        },
        "old_snapshot_t2": {
            "snapshot_id": old_t2.snapshot_id,
            "taken_at": old_t2.taken_at.isoformat(),
            "data_as_of": old_t2.data_as_of.isoformat(),
            "target_version_used": old_t2.target_version,
            "nt_long_target_weight": str(old_t2.target.line("LINE_NT_LONG").weight),
        },
        "later_snapshot_t4": {
            "snapshot_id": t4.snapshot_id,
            "taken_at": t4.taken_at.isoformat(),
            "data_as_of": t4.data_as_of.isoformat(),
            "target_version_used": t4.target_version,
            "nt_long_target_weight": str(t4.target.line("LINE_NT_LONG").weight),
        },
        "all_snapshot_ids": [s.snapshot_id for s in store.all()],
    }

    alpha_v1_snapshots = [
        snapshot
        for snapshot in store.for_portfolio(ALPHA_PORTFOLIO)
        if snapshot.target_version == ALPHA_TARGET_V1.version
    ]
    alpha_outside = [
        snapshot
        for snapshot in alpha_v1_snapshots
        if any(deviation.breached for deviation in snapshot.deviations)
    ]
    alpha_first_outside = alpha_outside[0] if alpha_outside else None
    alpha_reentry = next(
        (
            snapshot
            for snapshot in alpha_v1_snapshots
            if alpha_first_outside is not None
            and snapshot.taken_at > alpha_first_outside.taken_at
            and not any(deviation.breached for deviation in snapshot.deviations)
        ),
        None,
    )
    alpha_duration_minutes = (
        (alpha_reentry.taken_at - alpha_first_outside.taken_at).total_seconds() / 60
        if alpha_first_outside and alpha_reentry
        else None
    )
    alpha_first_fill = ledger.fills[0] if ledger.fills else None
    alpha_duration_after_fill_minutes = (
        (alpha_reentry.taken_at - alpha_first_fill.timestamp).total_seconds() / 60
        if alpha_first_fill and alpha_reentry
        else None
    )
    alpha_breach_timeline = {
        "target_version_scope": ALPHA_TARGET_V1.version,
        "first_breach_snapshot": alpha_first_outside.snapshot_id if alpha_first_outside else None,
        "first_breach_at": alpha_first_outside.taken_at.isoformat() if alpha_first_outside else None,
        "outside_snapshot_ids": [s.snapshot_id for s in alpha_outside],
        "reentry_snapshot": alpha_reentry.snapshot_id if alpha_reentry else None,
        "reentry_at": alpha_reentry.taken_at.isoformat() if alpha_reentry else None,
        "market_deviation_duration_minutes": alpha_duration_minutes,
        "duration_after_first_real_fill_minutes": alpha_duration_after_fill_minutes,
        "note": "T4 uses a later target version and is audited separately; it is not part of the v1 episode duration.",
    }

    summary = {
        "portfolio_id": ALPHA_PORTFOLIO,
        "description": "两项教学组合之一：两个虚构商品指数 + 两张虚构票券 + 现金残差。",
        "constraints": {
            "round_lot_size_units": 100,
            "minimum_order_lots": 1,
            "fee_rate": "0.0002 of gross notional",
            "turnover_cap_gross": str(constraints.turnover_cap),
            "execution_sequence": "SELL leg first, then BUY leg",
        },
        "ticks": ticks,
        "fills": [fill.as_dict() for fill in ledger.fills],
        "ledger_events": [event.as_dict() for event in ledger.events],
        "episodes": [episode.as_dict() for episode in controller.all_episodes],
        "breach_timeline": alpha_breach_timeline,
        "session_turnover_used": str(meter.used),
        "session_turnover_cap": str(meter.cap),
        "session_turnover_remaining": str(meter.remaining),
        "closing_cash": str(ledger.cash),
        "closing_positions_units": dict(ledger.positions),
        "target_version_audit": target_version_audit,
        "answer_to_title_question": (
            "T1 deviation is only +0.2797pp over the 0.25pp band, but one NT_LONG "
            "round lot is about 10,147 CNY and would overshoot the exact target; "
            "the search finds no improving feasible lot combination, so the desk "
            "does not trade merely because the band was touched. At T2 the move is "
            "large enough for a sell-one-NT_LONG / buy-one-NT_SHORT pair that brings "
            "both risk lines back inside the band."
        ),
    }
    context = {"store": store, "ledger": ledger, "engine": engine, "controller": controller}
    return summary, context


def run_cashflow_separation_demo() -> dict[str, Any]:
    ledger = fresh_alpha_ledger()
    start_time = at("08:55")
    start_quotes = alpha_quotes_t0(start_time)
    start_target = ALPHA_TARGET_V1
    start_valuation = ledger.valuation(start_quotes, start_target)

    ledger.add_external_cash(
        at("09:00"),
        "80000.00",
        "BUDGET_CONTRIBUTION",
        "新预算 80,000 到账；这是外部现金流，不是持仓涨跌。",
        event_id="EVT-FLOW-CASH-001",
    )
    ledger.add_external_position(
        at("09:02"),
        "NT_SHORT",
        1000,
        "99.00",
        "中间追加 10 手北辰短期票券（1,000 份）；按到账时有效报价计外部投入，不是收益。",
        event_id="EVT-FLOW-POS-001",
    )

    end_time = at("09:05")
    end_quotes = {
        "CI_ENERGY": Q(end_time, "CI_ENERGY", "101.00", "100.90", "101.10", 20, 20),
        "CI_GRAIN": Q(end_time, "CI_GRAIN", "81.60", "81.54", "81.66", 20, 20),
        "NT_SHORT": Q(end_time, "NT_SHORT", "99.50", "99.45", "99.55", 20, 20),
        "NT_LONG": Q(end_time, "NT_LONG", "102.00", "101.92", "102.08", 20, 20),
    }
    end_valuation = ledger.valuation(end_quotes, start_target)
    bridge = build_performance_bridge(
        start_valuation,
        end_valuation,
        ledger,
        start_at=dt(start_time),
        end_at=dt(end_time),
    )
    return {
        "portfolio_id": "P-FLOW-SEPARATION",
        "purpose": "证明新预算和中间追加仓不会被计入价格涨跌。",
        "start_nav": str(start_valuation.nav),
        "end_nav": str(end_valuation.nav),
        "nav_change": str(end_valuation.nav - start_valuation.nav),
        "external_cash_flow": str(bridge.external_cash_flow),
        "external_position_value": str(bridge.external_position_value),
        "external_flows_total": str(bridge.external_cash_flow + bridge.external_position_value),
        "fees": str(bridge.fees),
        "execution_shortfall": str(bridge.execution_shortfall),
        "transaction_drag": str(bridge.transaction_drag),
        "market_price_pnl": str(bridge.market_price_pnl),
        "reconciliation_residual": str(bridge.reconciliation_residual),
        "identity": "end_nav = start_nav + market_price_pnl + external_flows - transaction_drag",
        "naive_return_if_flows_mistaken_as_pnl": str(end_valuation.nav - start_valuation.nav),
        "correct_price_return_fraction_on_start_nav": str(
            bridge.market_price_pnl / start_valuation.nav
        ),
        "events": [event.as_dict() for event in ledger.events],
    }


def _run_alpha_branch(
    branch_id: str,
    target: RiskTarget,
    quotes: dict[str, Quote],
    *,
    depth_override: dict[str, dict[str, int]] | None = None,
) -> dict[str, Any]:
    if depth_override:
        adjusted: dict[str, Quote] = {}
        for instrument_id, quote in quotes.items():
            override = depth_override.get(instrument_id)
            if override:
                adjusted[instrument_id] = replace(quote, **override)
            else:
                adjusted[instrument_id] = quote
        quotes = adjusted

    ledger = fresh_alpha_ledger()
    store = SnapshotStore()
    engine = DeskEngine(snapshot_store=store)
    controller = BandTriggerController(ALPHA_PORTFOLIO, IdFactory(f"EP-{branch_id}"))
    constraints = SessionConstraints(f"SESS-EXP-{branch_id}", D("25000.00"))
    meter = TurnoverMeter(constraints.turnover_cap)
    snapshot = build_snapshot(
        snapshot_id=f"S-EXP-{branch_id}-T2",
        portfolio_id=ALPHA_PORTFOLIO,
        taken_at=dt(at("09:40")),
        target=target,
        ledger=ledger,
        quotes=quotes,
    )
    store.append(snapshot)
    decision = engine.run_tick(
        ledger=ledger,
        snapshot=snapshot,
        constraints=constraints,
        meter=meter,
        controller=controller,
    )
    closing_valuation = ledger.valuation(quotes, target)
    return {
        "branch_id": branch_id,
        "target_version": target.version,
        "target_note": target.note,
        "depth_override": depth_override or {},
        "snapshot": _snapshot_summary(snapshot),
        "decision": decision,
        "fills": [fill.as_dict() for fill in ledger.fills],
        "closing_cash": str(ledger.cash),
        "closing_positions_units": dict(ledger.positions),
        "closing_nav": str(closing_valuation.nav),
        "closing_weights": {k: str(v) for k, v in closing_valuation.weights.items()},
        "closing_deviations": [
            d.as_dict()
            for d in build_snapshot(
                f"S-EXP-{branch_id}-POST",
                ALPHA_PORTFOLIO,
                dt(at("09:40")),
                target,
                ledger,
                quotes,
                phase="POST_TRADE_VALUATION",
            ).deviations
        ],
        "turnover_used": str(meter.used),
        "turnover_cap": str(meter.cap),
        "turnover_remaining": str(meter.remaining),
        "episodes": [episode.as_dict() for episode in controller.all_episodes],
    }


def run_target_depth_experiments() -> tuple[dict[str, Any], list[dict[str, Any]]]:
    quotes_t2 = alpha_quotes_t2(at("09:40"))
    branches = {
        "A_base_v1_full_depth": _run_alpha_branch(
            "A-BASE", ALPHA_TARGET_V1, quotes_t2
        ),
        "B_target_v2_one_line_changed": _run_alpha_branch(
            "B-TARGET", ALPHA_TARGET_V2, quotes_t2
        ),
        "C_restore_v1_reduce_nt_long_bid_depth_to_zero": _run_alpha_branch(
            "C-DEPTH",
            ALPHA_TARGET_V1_RESTORED,
            quotes_t2,
            depth_override={"NT_LONG": {"bid_depth_lots": 0}},
        ),
    }

    comparison = {
        "question": "改一项正式风险目标是否改变应换哪一腿？恢复目标并降低该方向报价数量后，收盘仓和未调偏离是什么？",
        "A_recommended_legs": [
            {
                "instrument_id": leg["instrument_id"],
                "side": leg["side"],
                "lots": leg["desired_lots"],
            }
            for leg in branches["A_base_v1_full_depth"]["decision"]["plan"]["legs"]
        ],
        "B_recommended_legs": [
            {
                "instrument_id": leg["instrument_id"],
                "side": leg["side"],
                "lots": leg["desired_lots"],
            }
            for leg in branches["B_target_v2_one_line_changed"]["decision"]["plan"]["legs"]
        ],
        "C_recommended_legs": [
            {
                "instrument_id": leg["instrument_id"],
                "side": leg["side"],
                "lots": leg["desired_lots"],
            }
            for leg in branches["C_restore_v1_reduce_nt_long_bid_depth_to_zero"]["decision"]["plan"]["legs"]
        ],
        "interpretation": (
            "A 与恢复后的 C 都要求先卖 NT_LONG、再买 NT_SHORT。把 NT_LONG 正式目标从 20% "
            "提高到 25% 后，同一 T2 可见数据下 NT_LONG 由超配变为低配，B 的首选腿反转为买入 "
            "NT_LONG（在 25,000 元班额度内选择 2 手以最大降低该线压力）；这证明决策绑定不可回写"
            "快照中的目标版本。C 恢复 v1 后，独立把恢复后卖出方向 NT_LONG 的 bid 报价数量降到 0，"
            "卖出腿无法成交，规划器只执行可成交的 NT_SHORT 买入 1 手；期末 NT_LONG 仍为 +0.80pp，"
            "作为未调偏离和阻断原因保留。"
        ),
    }
    fill_records: list[dict[str, Any]] = []
    for branch_name, branch in branches.items():
        for fill in branch["fills"]:
            fill_records.append({"scenario": f"counterfactual:{branch_name}", **fill})
    return {"branches": branches, "comparison": comparison}, fill_records


def run_boundary_jitter() -> tuple[dict[str, Any], dict[str, Any]]:
    ledger = fresh_boundary_ledger()
    store = SnapshotStore()
    engine = DeskEngine(snapshot_store=store)
    controller = BandTriggerController(BOUNDARY_PORTFOLIO, IdFactory("EP-BOUNDARY"))
    meter = TurnoverMeter(BOUNDARY_CONSTRAINTS.turnover_cap)

    tick_specs = [
        ("T0", at("10:00"), boundary_quotes_t0),
        ("T1", at("10:05"), boundary_quotes_t1),
        ("T2", at("10:10"), boundary_quotes_t2),
        ("T3", at("10:15"), boundary_quotes_t3),
    ]
    ticks: list[dict[str, Any]] = []
    for tick_id, timestamp, quote_builder in tick_specs:
        quotes = quote_builder()
        snapshot = build_snapshot(
            snapshot_id=f"S-BOUND-{tick_id}",
            portfolio_id=BOUNDARY_PORTFOLIO,
            taken_at=dt(timestamp),
            target=BOUNDARY_TARGET,
            ledger=ledger,
            quotes=quotes,
        )
        store.append(snapshot)
        decision = engine.run_tick(
            ledger=ledger,
            snapshot=snapshot,
            constraints=BOUNDARY_CONSTRAINTS,
            meter=meter,
            controller=controller,
        )
        ticks.append(
            {
                "tick": tick_id,
                "timestamp": timestamp,
                "snapshot": _snapshot_summary(snapshot),
                "decision": decision,
            }
        )

    snapshots = store.for_portfolio(BOUNDARY_PORTFOLIO)
    outside = [s for s in snapshots if any(d.breached for d in s.deviations)]
    first_outside = outside[0] if outside else None
    reentry = next(
        (
            s
            for s in snapshots
            if s.taken_at > (first_outside.taken_at if first_outside else datetime.min.replace(tzinfo=CN_TZ))
            and not any(d.breached for d in s.deviations)
        ),
        None,
    )
    duration_minutes = (
        (reentry.taken_at - first_outside.taken_at).total_seconds() / 60
        if first_outside and reentry
        else None
    )

    # Duration after the real T2 fill is measured from fill time to the next
    # confirming in-band snapshot.
    real_fill = ledger.fills[0] if ledger.fills else None
    duration_after_fill_minutes = (
        (reentry.taken_at - real_fill.timestamp).total_seconds() / 60
        if real_fill and reentry
        else None
    )

    summary = {
        "portfolio_id": BOUNDARY_PORTFOLIO,
        "selected_route": "BAND_CROSS_TRIGGER",
        "route_decision": (
            "选择越过风险带触发，不使用固定再平衡时点。首次 T1 真突破但 CI_BOUND 卖出方向 "
            "bid depth=0，创建 OPEN_BLOCKED episode，不生成陈旧卖出；T2 同线反向突破时旧 episode "
            "标记 SUPERSEDED，按新快照执行可成交的一笔买入；T3 所有风险线回到带内，episode "
            "CLOSED_IN_BAND，残余意向取消。"
        ),
        "constraints": {
            "band_fraction": str(BOUNDARY_TARGET.band),
            "cash_line_band": str(BOUNDARY_TARGET.line_bands["LINE_CASH"]),
            "turnover_cap_gross": str(BOUNDARY_CONSTRAINTS.turnover_cap),
            "counting_convention": "gross two-sided executed notional (buy gross + sell gross)",
            "lot_size_units": 100,
            "minimum_order_lots": 1,
        },
        "ticks": ticks,
        "real_fills": [fill.as_dict() for fill in ledger.fills],
        "ledger_events": [event.as_dict() for event in ledger.events],
        "episodes": [episode.as_dict() for episode in controller.all_episodes],
        "breach_timeline": {
            "first_breach_snapshot": first_outside.snapshot_id if first_outside else None,
            "first_breach_at": first_outside.taken_at.isoformat() if first_outside else None,
            "outside_snapshot_ids": [s.snapshot_id for s in outside],
            "reentry_snapshot": reentry.snapshot_id if reentry else None,
            "reentry_at": reentry.taken_at.isoformat() if reentry else None,
            "market_deviation_duration_minutes": duration_minutes,
            "duration_after_real_fill_minutes": duration_after_fill_minutes,
        },
        "session_turnover_used": str(meter.used),
        "session_turnover_cap": str(meter.cap),
        "session_turnover_remaining": str(meter.remaining),
        "closing_cash": str(ledger.cash),
        "closing_positions_units": dict(ledger.positions),
    }
    context = {"store": store, "ledger": ledger, "engine": engine, "controller": controller}
    return summary, context


def build_report(out_dir: str | Path = "reports") -> dict[str, Any]:
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)

    alpha, alpha_ctx = run_alpha_main()
    flow = run_cashflow_separation_demo()
    experiments, experiment_fill_records = run_target_depth_experiments()
    boundary, boundary_ctx = run_boundary_jitter()

    report = {
        "title": "纸面组合偏离与换仓研究台——本地可复现实验报告",
        "generated_for_date": DAY,
        "operating_mode": "fully_local_synthetic_data",
        "selected_rebalance_route": "BAND_CROSS_TRIGGER",
        "core_answer": (
            "比例只越过一点不等于必须换仓：先过不可回写快照，再检查整手、最低委托、深度、费用、"
            "现金和单班换手额度；若唯一整手会过度修正或无足量报价，就保留偏离原因。只有当可行"
            "整手组合确实降低风险分档偏离时才产生真实成交，并在纸面台账中体现每一腿。"
        ),
        "alpha_main": alpha,
        "cashflow_separation_demo": flow,
        "target_depth_experiments": experiments,
        "boundary_jitter": boundary,
        "artifact_index": {
            "report_json": "desk_report.json",
            "markdown_report": "REPORT.md",
            "snapshots_jsonl": "snapshots.jsonl",
            "fills_jsonl": "fills.jsonl",
            "decisions_jsonl": "decisions.jsonl",
            "ledger_events_jsonl": "ledger_events.jsonl",
        },
    }

    write_json(out / "desk_report.json", report)

    all_snapshots = list(alpha_ctx["store"].all()) + list(boundary_ctx["store"].all())
    # Experiment snapshots are embedded in the report; also persist their audit objects.
    for branch in experiments["branches"].values():
        all_snapshots.append(
            # Reconstruct a lightweight audit record from embedded snapshot summary.
            branch["snapshot"]
        )
    write_jsonl(out / "snapshots.jsonl", [s.to_audit_dict() if hasattr(s, "to_audit_dict") else s for s in all_snapshots])

    primary_fill_records = [
        {"scenario": "alpha_main_real_paper", **fill}
        for fill in alpha["fills"]
    ]
    primary_fill_records.extend(
        {"scenario": "boundary_jitter_real_paper", **fill}
        for fill in boundary["real_fills"]
    )
    write_jsonl(out / "fills.jsonl", primary_fill_records + experiment_fill_records)

    decision_records = []
    for decision in alpha_ctx["engine"].decisions:
        decision_records.append({"scenario": "alpha_main", **decision})
    for decision in boundary_ctx["engine"].decisions:
        decision_records.append({"scenario": "boundary_jitter", **decision})
    for branch_name, branch in experiments["branches"].items():
        decision_records.append(
            {"scenario": f"counterfactual:{branch_name}", **branch["decision"]}
        )
    write_jsonl(out / "decisions.jsonl", decision_records)

    event_records = [
        {"scenario": "alpha_main", **event} for event in alpha["ledger_events"]
    ]
    event_records.extend(
        {"scenario": "boundary_jitter", **event} for event in boundary["ledger_events"]
    )
    event_records.extend({"scenario": "flow_separation", **event} for event in flow["events"])
    write_jsonl(out / "ledger_events.jsonl", event_records)

    from .reporting import render_markdown

    (out / "REPORT.md").write_text(render_markdown(report), encoding="utf-8")
    return report
