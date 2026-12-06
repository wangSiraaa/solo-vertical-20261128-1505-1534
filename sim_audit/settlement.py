"""Per-match paper settlement and segment-by-segment comparison.

Two settlement views are produced for every registered match:

* ``match_settlement`` — the match's authoritative strategy P&L from its paper
  fills, fees deducted.  Any quantity still open at close is settled ONLY at
  the match's pre-registered contractual terminal price (``end_price``); no
  other market price may be used for that close.
* ``segment_settlement`` — for every designated market fragment shared by both
  sides, each strategy's fragment is settled standalone (its residual quantity
  closed at that fragment's registered end price) so the two net returns are
  comparable on the same fragment and both are already settled.

All money is exact ``Decimal``; comparisons are exact (no float tie noise).
"""
from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal, getcontext
from typing import Any

from .canon import content_hash

getcontext().prec = 40

D = Decimal
CAPITAL_BASE = D("1000000")  # same simulated fund capital base for every strategy

VERDICT_WIN_A = "WIN_A"
VERDICT_WIN_B = "WIN_B"
VERDICT_TIE = "TIE"
VERDICT_MISSING = "MISSING_DOCUMENT"


def dec(value: Any) -> Decimal:
    if isinstance(value, Decimal):
        return value
    return D(str(value))


@dataclass
class Ledger:
    """Average-cost paper ledger supporting long/short and partial closes."""

    initial_cash: Decimal = D(0)
    cash: Decimal = field(default_factory=lambda: D(0))
    qty: Decimal = field(default_factory=lambda: D(0))
    avg_cost: Decimal = field(default_factory=lambda: D(0))
    realized_pnl: Decimal = field(default_factory=lambda: D(0))
    fees: Decimal = field(default_factory=lambda: D(0))
    events: list[dict[str, Any]] = field(default_factory=list)

    def __post_init__(self) -> None:
        self.cash = D(self.initial_cash)

    def apply_fill(
        self,
        *,
        side: str,
        qty: Any,
        price: Any,
        fee: Any = None,
        fee_rate: Any = D("0.0005"),
        fixed_fee: Any = D("0"),
        label: str = "",
    ) -> dict[str, Any]:
        q = dec(qty)
        p = dec(price)
        rate = dec(fee_rate)
        fixed = dec(fixed_fee)
        if q <= 0 or p <= 0:
            raise ValueError(f"fill qty/price must be positive: qty={q} price={p}")
        if side not in ("BUY", "SELL"):
            raise ValueError(f"side must be BUY/SELL, got {side!r}")
        if fee is None:
            fee_amount = rate * q * p + fixed
        else:
            fee_amount = dec(fee)
        delta = q if side == "BUY" else -q

        self.cash -= delta * p
        self.cash -= fee_amount
        self.fees += fee_amount

        realized = D(0)
        if self.qty == 0:
            self.qty = delta
            self.avg_cost = p
        elif (self.qty > 0) == (delta > 0):
            total_abs = abs(self.qty) + abs(delta)
            self.avg_cost = (self.avg_cost * abs(self.qty) + p * abs(delta)) / total_abs
            self.qty += delta
        else:
            close_q = min(abs(delta), abs(self.qty))
            sign = D(1) if self.qty > 0 else D(-1)
            realized = close_q * (p - self.avg_cost) * sign
            self.realized_pnl += realized
            if abs(delta) == abs(self.qty):
                self.qty = D(0)
                self.avg_cost = D(0)
            elif abs(delta) < abs(self.qty):
                self.qty += delta  # partial close keeps the original sign
            else:
                new_leg = abs(delta) - abs(self.qty)
                self.qty = new_leg if delta > 0 else -new_leg
                self.avg_cost = p

        event = {
            "label": label,
            "side": side,
            "qty": format(q, "f"),
            "price": format(p, "f"),
            "fee": format(fee_amount, "f"),
            "realized_on_fill": format(realized, "f"),
            "qty_after": format(self.qty, "f"),
            "avg_cost_after": format(self.avg_cost, "f"),
        }
        self.events.append(event)
        return event

    def settle_open_at(self, price: Any, *, label: str = "terminal_close", fee: Any = D(0)) -> dict[str, Any] | None:
        """Close the residual position at the contractual price (default no fee)."""
        if self.qty == 0:
            return None
        side = "SELL" if self.qty > 0 else "BUY"
        return self.apply_fill(
            side=side,
            qty=abs(self.qty),
            price=price,
            fee=fee,
            label=label,
        )

    def flat_pnl(self) -> Decimal:
        """P&L once flat: realized trading P&L minus all fees."""
        return self.realized_pnl - self.fees


def _fill_key(fill: dict[str, Any]) -> tuple[int, str]:
    return (int(fill.get("seq", 0)), str(fill.get("segment", "")))


def settle_team_match(team_id: str, team_fills: list[dict[str, Any]], spec: dict[str, Any]) -> dict[str, Any]:
    """Authoritative whole-match settlement for one strategy."""
    fee_rate = spec.get("fee_rate", "0.0005")
    fixed_fee = spec.get("fixed_fee", "0")
    end_price = dec(spec["end_price"])

    ledger = Ledger(initial_cash=CAPITAL_BASE)
    paper_fee_total = D(0)
    ordered = sorted(team_fills, key=_fill_key)
    for fill in ordered:
        ev = ledger.apply_fill(
            side=fill["side"],
            qty=fill["qty"],
            price=fill["price"],
            fee=fill.get("fee"),
            fee_rate=fee_rate,
            fixed_fee=fixed_fee,
            label=f"match:{fill.get('segment', '?')}#{fill.get('seq', '?')}",
        )
        paper_fee_total += dec(ev["fee"])

    open_qty = ledger.qty
    open_avg = ledger.avg_cost
    terminal_event = ledger.settle_open_at(end_price, label="match_terminal_close_at_agreed_end_price")
    net_pnl = ledger.cash - CAPITAL_BASE
    return {
        "team": team_id,
        "fills": ordered,
        "fill_count": len(ordered),
        "paper_fees": format(paper_fee_total, "f"),
        "open_qty_before_terminal_close": format(open_qty, "f"),
        "open_avg_cost": format(open_avg, "f"),
        "terminal_price": format(end_price, "f"),
        "terminal_close_event": terminal_event,
        "realized_trading_pnl": format(ledger.realized_pnl, "f"),
        "total_fees": format(ledger.fees, "f"),
        "net_pnl_after_fees": format(net_pnl, "f"),
        "net_return_on_capital": format(net_pnl / CAPITAL_BASE, "f"),
        "final_qty": format(ledger.qty, "f"),
    }


def settle_team_segment(
    team_id: str, segment_id: str, seg: dict[str, Any], team_fills: list[dict[str, Any]], spec: dict[str, Any]
) -> dict[str, Any]:
    """Standalone settled net return of one team on one shared fragment."""
    fee_rate = spec.get("fee_rate", "0.0005")
    fixed_fee = spec.get("fixed_fee", "0")
    seg_end = dec(seg["end_price"])
    ledger = Ledger(initial_cash=D(0))
    seg_fills = sorted(
        [f for f in team_fills if str(f.get("segment")) == segment_id],
        key=lambda f: int(f.get("seq", 0)),
    )
    for fill in seg_fills:
        ledger.apply_fill(
            side=fill["side"],
            qty=fill["qty"],
            price=fill["price"],
            fee=fill.get("fee"),
            fee_rate=fee_rate,
            fixed_fee=fixed_fee,
            label=f"segment:{segment_id}#{fill.get('seq', '?')}",
        )
    open_qty = ledger.qty
    close_event = ledger.settle_open_at(seg_end, label=f"segment_{segment_id}_settlement_close")
    net_pnl = ledger.flat_pnl()
    return {
        "team": team_id,
        "segment": segment_id,
        "segment_end_price": format(seg_end, "f"),
        "fill_count": len(seg_fills),
        "fills": seg_fills,
        "fees": format(ledger.fees, "f"),
        "open_qty_before_segment_close": format(open_qty, "f"),
        "segment_close_event": close_event,
        "net_pnl": format(net_pnl, "f"),
        "net_return": format(net_pnl / CAPITAL_BASE, "f"),
        "settled": True,
    }


def settle_match(spec: dict[str, Any]) -> dict[str, Any]:
    """Settle one registered match and derive the segment verdict.

    Returns a full settlement record.  ``verdict`` is one of WIN_A/WIN_B/TIE/
    MISSING_DOCUMENT.  A missing designated fragment (or unreadable fragment
    data) makes the match inconclusive and produces no ordering constraint.
    """
    match_id = str(spec["match_id"])
    team_a, team_b = spec["pair"]
    segments_data: dict[str, Any] = spec.get("segments", {})
    required = list(spec.get("required_segments") or sorted(segments_data.keys()))

    fills_by_team: dict[str, list[dict[str, Any]]] = {team_a: [], team_b: []}
    data_errors: list[str] = []
    for fill in spec.get("fills", []):
        team = fill.get("team")
        if team not in fills_by_team:
            data_errors.append(f"fill {fill.get('seq')} references unknown team {team!r}")
            continue
        sid = str(fill.get("segment", ""))
        if sid not in segments_data:
            data_errors.append(f"fill {fill.get('seq')} references unknown segment {sid!r}")
        fills_by_team[team].append(fill)

    missing_segments: list[dict[str, str]] = []
    for sid in required:
        seg = segments_data.get(sid)
        if seg is None or seg.get("end_price") in (None, ""):
            missing_segments.append({"segment": sid, "reason": "指定行情片段缺失或无末价，无法结算"})

    missing = bool(missing_segments) or bool(data_errors)
    match_settlement = {
        team_a: settle_team_match(team_a, fills_by_team[team_a], spec),
        team_b: settle_team_match(team_b, fills_by_team[team_b], spec),
    }

    segment_rows: list[dict[str, Any]] = []
    segment_results: dict[str, dict[str, Any]] = {}
    for sid in required:
        seg = segments_data.get(sid)
        if seg is None or seg.get("end_price") in (None, ""):
            continue
        ra = settle_team_segment(team_a, sid, seg, fills_by_team[team_a], spec)
        rb = settle_team_segment(team_b, sid, seg, fills_by_team[team_b], spec)
        ret_a = dec(ra["net_return"])
        ret_b = dec(rb["net_return"])
        if ret_a > ret_b:
            winner = team_a
            segment_winner = VERDICT_WIN_A
        elif ret_b > ret_a:
            winner = team_b
            segment_winner = VERDICT_WIN_B
        else:
            winner = None
            segment_winner = VERDICT_TIE
        row = {
            "segment": sid,
            "team_a": team_a,
            "team_b": team_b,
            "team_a_net_return": ra["net_return"],
            "team_b_net_return": rb["net_return"],
            "team_a_net_pnl": ra["net_pnl"],
            "team_b_net_pnl": rb["net_pnl"],
            "segment_winner": segment_winner,
            "winner_team": winner,
            "detail_a": ra,
            "detail_b": rb,
        }
        segment_rows.append(row)
        segment_results[sid] = {"a": ra, "b": rb, "row": {k: v for k, v in row.items() if k not in ("detail_a", "detail_b")}}

    wins_a = sum(1 for r in segment_rows if r["segment_winner"] == VERDICT_WIN_A)
    wins_b = sum(1 for r in segment_rows if r["segment_winner"] == VERDICT_WIN_B)
    tie_segments = sum(1 for r in segment_rows if r["segment_winner"] == VERDICT_TIE)

    if missing:
        verdict = VERDICT_MISSING
        winner = None
        loser = None
    elif wins_a > wins_b:
        verdict = VERDICT_WIN_A
        winner, loser = team_a, team_b
    elif wins_b > wins_a:
        verdict = VERDICT_WIN_B
        winner, loser = team_b, team_a
    else:
        verdict = VERDICT_TIE
        winner = loser = None

    record = {
        "match_id": match_id,
        "fixture_id": spec.get("fixture_id", match_id),
        "season_id": spec.get("season_id"),
        "pair": [team_a, team_b],
        "registered_at": spec.get("registered_at"),
        "settled_at": spec.get("settled_at"),
        "fee_rate": str(spec.get("fee_rate", "0.0005")),
        "end_price": format(dec(spec["end_price"]), "f"),
        "required_segments": required,
        "missing_segments": missing_segments,
        "data_errors": data_errors,
        "match_settlement": match_settlement,
        "segment_comparison": segment_rows,
        "segment_tally": {
            "wins_a": wins_a,
            "wins_b": wins_b,
            "tie_segments": tie_segments,
            "compared_segments": len(segment_rows),
        },
        "verdict": verdict,
        "winner": winner,
        "loser": loser,
        "conclusive": verdict in (VERDICT_WIN_A, VERDICT_WIN_B, VERDICT_TIE),
    }
    record["settlement_hash"] = content_hash({k: v for k, v in record.items() if k != "settlement_hash"})
    return record
