"""Waterfall and capped, weight-proportional assessment allocation."""
from __future__ import annotations

from typing import Any

from .rational import Q


def waterfall(loss: Any, margin_available: Any, house_available: Any,
              prepay_accounts: list[dict[str, Any]]) -> dict[str, Any]:
    """Apply margin, then clearing-house special fund, then prepaid balances.

    Prepaid consumption is proportional to each surviving member's actual
    balance at event time and never exceeds the whole prepaid layer.
    """
    loss_q = Q(loss)
    if loss_q < 0:
        raise ValueError("confirmed loss cannot be negative")

    remaining = loss_q
    margin_available_q = Q(margin_available)
    margin_applied = min(remaining, margin_available_q)
    remaining -= margin_applied

    house_available_q = Q(house_available)
    house_applied = min(remaining, house_available_q)
    remaining -= house_applied

    accounts = [
        {"member_id": a["member_id"], "balance_before": Q(a["balance"])}
        for a in prepay_accounts
    ]
    prepay_total_before = sum((a["balance_before"] for a in accounts), Q(0))
    prepay_consumed_total = (
        min(remaining, prepay_total_before) if prepay_total_before > 0 else Q(0)
    )

    shares = []
    for account in accounts:
        before = account["balance_before"]
        used = (
            prepay_consumed_total * before / prepay_total_before
            if prepay_total_before > 0
            else Q(0)
        )
        shares.append({
            "member_id": account["member_id"],
            "balance_before": before,
            "prepay_share_weight": before,
            "consumed": used,
            "balance_after": before - used,
        })

    gap = remaining - prepay_consumed_total
    return {
        "confirmed_loss": loss_q,
        "layer_order": [
            "defaulter_margin",
            "clearing_house_special_fund",
            "surviving_member_prepaid_balances",
        ],
        "defaulter_margin": {
            "available": margin_available_q,
            "applied": margin_applied,
            "unused": margin_available_q - margin_applied,
            "remaining_loss_after": loss_q - margin_applied,
        },
        "clearing_house_special_fund": {
            "available": house_available_q,
            "applied": house_applied,
            "unused": house_available_q - house_applied,
            "remaining_loss_after": loss_q - margin_applied - house_applied,
        },
        "prepay_layer": {
            "total_balance_before": prepay_total_before,
            "consumed_total": prepay_consumed_total,
            "remaining_total_after": prepay_total_before - prepay_consumed_total,
            "shares": shares,
        },
        "assessment_gap": gap,
    }


def allocate_calls(gap: Any, candidates: list[dict[str, Any]]) -> dict[str, Any]:
    """Allocate a residual gap by fixed weights with per-cycle cap remainders.

    When a member's provisional share reaches the remaining cap, that member
    receives exactly the cap and the excess is reallocated by weight among the
    still-uncapped members.  If every eligible member is capped, the leftover is
    returned as ``unissued_shortfall`` and is never borrowed from next cycle.
    """
    gap_q = Q(gap)
    if gap_q < 0:
        raise ValueError("assessment gap cannot be negative")

    weights = {c["member_id"]: Q(c["weight"]) for c in candidates}
    caps = {c["member_id"]: Q(c["cap_remaining"]) for c in candidates}
    order = [c["member_id"] for c in candidates]
    if any(w <= 0 for w in weights.values()):
        raise ValueError("assessment weights must be positive")

    allocations = {mid: Q(0) for mid in order}
    cap_left = dict(caps)
    active = [mid for mid in order if weights[mid] > 0 and cap_left[mid] > 0]
    rounds: list[dict[str, Any]] = []
    remaining_gap = gap_q
    round_no = 0

    while remaining_gap > 0 and active:
        round_no += 1
        caps_before_round = dict(cap_left)
        weight_sum = sum((weights[mid] for mid in active), Q(0))
        raw = {
            mid: remaining_gap * weights[mid] / weight_sum
            for mid in active
        }
        capped_now = [mid for mid in active if raw[mid] >= cap_left[mid]]
        assigned_now: dict[str, Any] = {}

        if not capped_now:
            for mid in active:
                allocations[mid] += raw[mid]
                assigned_now[mid] = raw[mid]
            rounds.append({
                "round": round_no,
                "active": list(active),
                "remaining_gap_before": remaining_gap,
                "weight_sum": weight_sum,
                "provisional_shares": raw,
                "cap_remaining_before_round": {m: cap_left[m] for m in active},
                "capped": [],
                "assigned_now": assigned_now,
                "remaining_gap_after": Q(0),
                "outcome": "proportional_final",
            })
            remaining_gap = Q(0)
            break

        for mid in capped_now:
            assigned_now[mid] = cap_left[mid]
            allocations[mid] += cap_left[mid]
            remaining_gap -= cap_left[mid]
            cap_left[mid] = Q(0)

        rounds.append({
            "round": round_no,
            "active": list(active),
            "remaining_gap_before": gap_q if round_no == 1 else rounds[-1]["remaining_gap_after"],
            "weight_sum": weight_sum,
            "provisional_shares": raw,
            "cap_remaining_before_round": caps_before_round,
            "capped": capped_now,
            "assigned_now": assigned_now,
            "remaining_gap_after": remaining_gap,
            "outcome": "cap_hit_redistribute",
        })
        active = [mid for mid in active if cap_left[mid] > 0]

    shortfall = remaining_gap
    orders = []
    for mid in order:
        amount = allocations[mid]
        if amount <= 0:
            continue
        orders.append({
            "member_id": mid,
            "weight": weights[mid],
            "cap_remaining_before": caps[mid],
            "allocated_amount": amount,
            "cap_remaining_after": caps[mid] - amount,
            "cap_binding": amount == caps[mid],
        })

    return {
        "gap": gap_q,
        "method": "positive_pre_registered_weights_with_iterative_cap_redistribution",
        "weights": weights,
        "cap_remaining_before": caps,
        "rounds": rounds,
        "orders": orders,
        "unissued_shortfall": shortfall,
        "fully_allocated": shortfall == 0,
    }
